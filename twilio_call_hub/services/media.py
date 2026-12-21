"""Twilio media is opt-in per dial. Never fetch a URL from a callback or mirror."""
import re

import frappe
import requests
from frappe.utils import cint
from werkzeug.wrappers import Response

from . import provider
from .lifecycle import FINAL
from .features import LOG, MIRROR, is_twilio_enabled


def dial_options(settings, row):
    if not cint(settings.get("enable_call_recording")):
        return {}
    row.recording_status = "Starting"
    row.ai_requested = cint(settings.get("enable_ai_processing"))
    return dict(
        record="record-from-answer",
        recording_status_callback=provider.endpoint(settings, "recording") + "?log=" + row.name,
        recording_status_callback_method="POST",
        recording_status_callback_event="in-progress completed absent",
    )


def sync_recording(row):
    from vobiz_click_to_call.api.recording import recording_proxy_url

    ready = row.recording_status == "Completed" and row.recording_sid
    frappe.db.set_value(MIRROR, row.mirror, dict(
        recording_status="Starting" if row.recording_status == "Processing" else row.recording_status,
        recording_error=row.get("recording_error") or "",
        recording_id=row.recording_sid,
        recording_duration=row.recording_duration or 0,
        recording_url=recording_proxy_url(row.mirror) if ready else "",
    ), update_modified=False)


PENDING = ("Starting", "Started", "Processing")


def unanswered(row):
    return row.status in FINAL and row.status != "Completed" and not row.answer_time


def finish_recording(row):
    if row.recording_status not in PENDING + ("Failed",):
        return
    if unanswered(row):
        row.recording_status = "Not Started"
        row.recording_duration = 0
        row.recording_sid = None
        row.recording_error = ""
    elif row.status in FINAL and row.recording_status in PENDING:
        row.recording_status = "Processing"


def save_media(row):
    row.save(ignore_permissions=True)
    sync_recording(row)
    frappe.publish_realtime(
        "twilio_hub_status", {"call_log": row.mirror, "status": row.status},
        user=row.user, after_commit=True,
    )


def receive_recording(settings, row, form):
    sid = form.get("RecordingSid") or ""
    status = form.get("RecordingStatus")
    if not row.browser_sid or form.get("CallSid") != row.browser_sid:
        raise frappe.PermissionError
    if unanswered(row) and row.recording_status == "Not Started":
        return
    if (
        row.recording_status not in PENDING + ("Completed", "Failed")
        or status not in ("in-progress", "completed", "absent", "failed")
        or ((sid or status in ("in-progress", "completed")) and not re.fullmatch(r"RE[0-9a-fA-F]{32}", sid))
        or (row.recording_sid and sid and row.recording_sid != sid)
    ):
        raise frappe.PermissionError
    if row.recording_status == "Completed":
        return
    if status == "in-progress" and row.recording_status != "Starting":
        return
    row.recording_sid = sid or row.recording_sid
    row.recording_error = ""
    if status == "in-progress":
        row.recording_status = "Started"
    elif status == "completed":
        row.recording_status = "Completed"
        row.recording_duration = max(0, cint(form.get("RecordingDuration")))
    else:
        row.recording_status = "Failed"
        code = str(form.get("ErrorCode") or "")
        row.recording_error = "Twilio recording unavailable"
        if re.fullmatch(r"[0-9]{1,8}", code):
            row.recording_error += " (code " + code + ")"
    finish_recording(row)
    save_media(row)
    if row.recording_status == "Completed" and allowed(settings, row, ai=True):
        frappe.db.set_value(MIRROR, row.mirror, {"ai_status": "Queued", "transcript_status": "Requested"})
        frappe.enqueue("twilio_call_hub.services.media.process", name=row.name,
                       enqueue_after_commit=True, timeout=600)


def queue_check(name):
    def schedule():
        try:
            frappe.enqueue("twilio_call_hub.services.media.check_recording", name=name,
                           job_id="twilio_media_" + name, deduplicate=True)
        except Exception:
            frappe.logger().warning("Twilio recording check deferred for %s", name)
    frappe.db.after_commit.add(schedule)


def check_recording(name):
    """Read only this browser leg. Recheck state under lock after remote I/O."""
    from .mirror import locked
    from frappe.utils import get_datetime, now_datetime

    row = frappe.get_doc(LOG, name)
    if row.status not in FINAL or row.recording_status not in PENDING:
        return
    if unanswered(row):
        current = locked(name)
        if unanswered(current) and current.recording_status in PENDING:
            finish_recording(current)
            save_media(current)
        return
    if not row.browser_sid or not is_twilio_enabled():
        return
    settings = provider.config()
    if not cint(settings.enable_call_recording):
        return
    try:
        records = provider.client(settings).recordings.list(call_sid=row.browser_sid, limit=3)
    except Exception:
        frappe.logger().warning("Twilio recording lookup unavailable for %s", name)
        records = []
        error = "Recording lookup failed. Check Twilio connectivity and credentials."
    else:
        error = "Recording unavailable after 15 minutes. Check Twilio."
    matches = [rec for rec in records if rec.call_sid == row.browser_sid
               and rec.account_sid == settings.account_sid
               and (rec.sid == row.recording_sid if row.recording_sid else rec.source == "DialVerb")]
    current = locked(name)
    if (current.browser_sid != row.browser_sid or current.recording_status not in PENDING
            or current.status != "Completed" or current.recording_sid != row.recording_sid):
        return
    if len(matches) == 1 and matches[0].status in ("completed", "absent", "failed"):
        rec = matches[0]
        receive_recording(settings, current, dict(CallSid=rec.call_sid, RecordingSid=rec.sid,
                          RecordingStatus=rec.status, RecordingDuration=rec.duration))
    elif current.end_time and (now_datetime() - get_datetime(current.end_time)).total_seconds() >= 900:
        current.recording_status = "Failed"
        current.recording_error = error
        save_media(current)


def allowed(settings, row, ai=False):
    return bool(
        row.recording_status == "Completed" and row.recording_sid
        and cint(settings.get("enable_call_recording"))
        and (not ai or (cint(row.ai_requested) and cint(settings.get("enable_ai_processing"))))
        and is_twilio_enabled()
    )


def fetch(settings, sid, limit, byte_range=None):
    if not re.fullmatch(r"RE[0-9a-fA-F]{32}", sid) or not re.fullmatch(
        r"AC[0-9a-fA-F]{32}", settings.account_sid
    ):
        raise frappe.PermissionError
    url = f"https://api.twilio.com/2010-04-01/Accounts/{settings.account_sid}/Recordings/{sid}.mp3"
    headers = {}
    if byte_range and re.fullmatch(r"bytes=(?:[0-9]+-[0-9]*|-[0-9]+)", byte_range):
        headers["Range"] = byte_range
    with requests.get(url, auth=(settings.api_key_sid, settings.api_key_secret),
                      headers=headers, stream=True, timeout=30) as response:
        if response.status_code not in (200, 206):
            raise ValueError("Media unavailable")
        data = bytearray()
        for chunk in response.iter_content(65536):
            if len(data) + len(chunk) > limit:
                raise ValueError("Recording too large")
            data.extend(chunk)
        if not data:
            raise ValueError("Empty recording")
        return bytes(data), response.headers.get("Content-Range")


def playback(call_log):
    # The Vobiz stream endpoint already checked the authenticated user's access.
    name = frappe.db.get_value(LOG, {"mirror": call_log})
    if not name:
        raise frappe.PermissionError
    row = frappe.get_doc(LOG, name)
    s = provider.config()
    if not allowed(s, row):
        raise frappe.PermissionError
    try:
        data, part = fetch(s, row.recording_sid, 100 * 1024**2, frappe.request.headers.get("Range"))
    except (ValueError, requests.RequestException):
        return Response("Recording unavailable", status=502)
    headers = {"Cache-Control": "private, no-store", "Accept-Ranges": "bytes"}
    if part:
        headers["Content-Range"] = part
    return Response(data, status=206 if part else 200, headers=headers, content_type="audio/mpeg")


def ai_key():
    from vobiz_ai.api.utils import get_password, get_settings

    settings = get_settings()
    return cint(settings.score_transcripts) and get_password(settings, "openai_api_key")


def process(name):
    from vobiz_ai.api import ai

    row = frappe.get_doc(LOG, name)
    log = row.mirror
    if frappe.db.get_value(MIRROR, log, "ai_status") != "Queued":
        return
    skipped = {"ai_status": "Skipped", "transcript_status": "Not Requested"}
    try:
        settings = provider.config()
        if not allowed(settings, row, ai=True) or not ai_key():
            frappe.db.set_value(MIRROR, log, skipped)
            return
        audio, _ = fetch(settings, row.recording_sid, 24 * 1024**2)
        # Refresh switches before each external AI request, even in a queued worker.
        frappe.db.commit()
        key = ai_key()
        if not key or not allowed(provider.config(), row, ai=True):
            frappe.db.set_value(MIRROR, log, skipped)
            return
        response = requests.post(
            "https://api.openai.com/v1/audio/transcriptions",
            headers={"Authorization": "Bearer " + key},
            files={"file": ("call.mp3", audio, "audio/mpeg")},
            data={"model": "whisper-1"}, timeout=240,
        )
        response.raise_for_status()
        text = response.json()["text"].strip()
        if not text:
            raise ValueError("Empty transcript")
        frappe.db.commit()
        if not allowed(provider.config(), row, ai=True) or not ai_key():
            frappe.db.set_value(MIRROR, log, skipped)
            return
        values = dict(transcript_text=text, transcription_text=text, transcript_status="Completed",
                      transcript_hash=ai.hash_text(text))
        frappe.db.set_value(MIRROR, log, values)
        frappe.db.commit()
        result = ai._call_openai(text)
        frappe.db.set_value(MIRROR, log, dict(
            ai_status="Scored", ai_summary=ai._as_text(result.get("call_summary")),
            ai_intent=ai._as_text(result.get("intent")), ai_concerns=ai._as_text(result.get("concerns")),
            lead_score=max(0, min(100, cint(result.get("lead_score")))),
            lead_temperature=result.get("lead_temperature") if result.get("lead_temperature") in ("Hot", "Warm", "Cold") else "",
        ))
    except Exception:
        frappe.db.rollback()
        values = {"ai_status": "Failed", "ai_error_message": "Twilio transcription or scoring failed. Check AI and media settings."}
        if frappe.db.get_value(MIRROR, log, "transcript_status") != "Completed":
            values["transcript_status"] = "Failed"
        frappe.db.set_value(MIRROR, log, values)
