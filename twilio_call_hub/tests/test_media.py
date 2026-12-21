from unittest import TestCase
from unittest.mock import Mock, patch

import frappe
from twilio.twiml.voice_response import VoiceResponse

from twilio_call_hub.services import media


class TestMedia(TestCase):
    def setUp(self):
        self.settings = frappe._dict(webhook_base_url="https://example.org")
        self.row = frappe._dict(name="test", mirror="mirror", browser_sid="parent", save=Mock())
        self.event = dict(RecordingSid="RE" + "a"*32, RecordingDuration="62",
                          RecordingStatus="completed", CallSid="parent")

    def start(self, ai=0):
        self.settings.update(enable_call_recording=1, enable_ai_processing=ai)
        return media.dial_options(self.settings, self.row)

    def test_default_off(self):
        self.settings.enable_ai_processing = 1
        self.assertEqual(media.dial_options(self.settings, self.row), {})
        with self.assertRaises(frappe.PermissionError):
            media.receive_recording(self.settings, self.row, self.event)

    def test_recording_only(self):
        response = VoiceResponse()
        response.dial(**self.start())
        self.assertIn('record="record-from-answer"', str(response))
        self.assertIn("twiml.recording?log=test", str(response))
        with patch.object(media, "save_media"), patch.object(frappe, "enqueue") as job:
            media.receive_recording(self.settings, self.row, self.event)
            self.assertEqual(self.row.recording_duration, 62)
            job.assert_not_called()

    def test_wrong_parent_and_bad_sid(self):
        self.start(1)
        for change in [dict(CallSid="wrong"), dict(RecordingSid="../file")]:
            with self.assertRaises(frappe.PermissionError):
                media.receive_recording(self.settings, self.row, {**self.event, **change})

    def test_queue_once_and_gate_playback(self):
        self.start(1)
        with patch.object(media, "is_twilio_enabled", return_value=True), patch.object(
            media, "frappe"
        ) as db, patch.object(media, "sync_recording"):
            for _ in range(2):
                media.receive_recording(self.settings, self.row, self.event)
            db.enqueue.assert_called_once()
            self.assertTrue(media.allowed(self.settings, self.row))
            self.settings.enable_ai_processing = 0
            self.assertFalse(media.allowed(self.settings, self.row, ai=True))
            self.settings.enable_call_recording = 0
            self.assertFalse(media.allowed(self.settings, self.row))

    def test_playback(self):
        self.start()
        self.row.update(recording_status="Completed", recording_sid=self.event["RecordingSid"])
        with patch.object(media, "is_twilio_enabled", return_value=True), patch.object(
            media, "frappe"
        ) as db, patch.object(media.provider, "config", return_value=self.settings), patch.object(
            media, "fetch", return_value=(b"mp3", "bytes 0-2/10")
        ) as fetch:
            db.get_doc.return_value = self.row
            response = media.playback("mirror")
            self.assertEqual((response.status_code, response.data), (206, b"mp3"))
            self.settings.enable_call_recording = 0
            db.PermissionError = frappe.PermissionError
            with self.assertRaises(frappe.PermissionError):
                media.playback("mirror")
            fetch.assert_called_once()

    def test_ai_worker(self):
        self.start(1)
        self.row.update(recording_status="Completed", recording_sid=self.event["RecordingSid"])
        with patch.object(media, "is_twilio_enabled", return_value=True), patch.object(
            media, "frappe"
        ) as db, patch.object(media.provider, "config", return_value=self.settings), patch.object(
            media, "fetch", return_value=(b"mp3", None)
        ), patch.object(media, "ai_key", return_value="mock"), patch.object(
            media.requests, "post"
        ) as transcribe, patch("vobiz_ai.api.ai._call_openai", return_value={"lead_score": 70}) as score:
            db.get_doc.return_value = self.row
            db.db.get_value.return_value = "Queued"
            transcribe.return_value.json.return_value = {"text": "synthetic"}
            media.process("test")
            score.assert_called_once_with("synthetic")
            self.assertEqual(db.db.set_value.call_args.args[2]["ai_status"], "Scored")
            self.settings.enable_ai_processing = 0
            media.process("test")
            transcribe.assert_called_once()
            self.assertEqual(db.db.set_value.call_args.args[2]["ai_status"], "Skipped")

    def test_terminal_unanswered(self):
        for status in ("No Answer", "Busy", "Cancelled", "Failed"):
            self.start()
            self.row.status = status
            media.finish_recording(self.row)
            self.assertEqual(self.row.recording_status, "Not Started")
            media.receive_recording(self.settings, self.row, dict(self.event, RecordingStatus="absent"))
            self.assertEqual(self.row.recording_status, "Not Started")

    def test_confirm_and_finish(self):
        options = self.start()
        self.assertIn("in-progress", options["recording_status_callback_event"])
        with patch.object(media, "save_media") as save:
            started = dict(self.event, RecordingStatus="in-progress")
            self.row.status = "Connected"
            media.receive_recording(self.settings, self.row, started)
            self.assertEqual(self.row.recording_status, "Started")
            self.row.status = "Completed"
            media.finish_recording(self.row)
            self.assertEqual(self.row.recording_status, "Processing")
            media.receive_recording(self.settings, self.row, started)
            self.assertEqual(self.row.recording_status, "Processing")
            media.receive_recording(self.settings, self.row, self.event)
            media.receive_recording(self.settings, self.row, started)
            self.assertEqual(self.row.recording_status, "Completed")
            self.assertEqual(save.call_count, 2)

    def test_absent_and_late_success(self):
        self.start()
        self.row.status = "Completed"
        with patch.object(media, "save_media"):
            media.receive_recording(self.settings, self.row, dict(
                self.event, RecordingStatus="absent", ErrorCode="secret"))
            self.assertEqual(self.row.recording_status, "Failed")
            self.assertNotIn("secret", self.row.recording_error)
            media.receive_recording(self.settings, self.row, self.event)
            self.assertEqual(self.row.recording_status, "Completed")
            self.assertEqual(self.row.recording_error, "")

    def test_recovery_matches_parent_and_source(self):
        self.start()
        self.row.status = "Completed"
        media.finish_recording(self.row)
        self.settings.account_sid = "account"
        rec = frappe._dict(sid=self.event["RecordingSid"], call_sid="other", account_sid="account",
                           source="DialVerb", status="completed", duration=62)
        with patch.object(media, "is_twilio_enabled", return_value=True), patch.object(
            media, "frappe"
        ) as db, patch.object(media.provider, "config", return_value=self.settings), patch.object(
            media.provider, "client"
        ) as client, patch("twilio_call_hub.services.mirror.locked",return_value=self.row), patch.object(
            media, "save_media"
        ) as save:
            db.get_doc.return_value = self.row
            client.return_value.recordings.list.return_value = [rec]
            media.check_recording("test")
            save.assert_not_called()
            rec.call_sid = "parent"
            media.check_recording("test")
            self.assertEqual(self.row.recording_status, "Completed")
            self.assertEqual(self.row.recording_duration, 62)
            save.assert_called_once()
