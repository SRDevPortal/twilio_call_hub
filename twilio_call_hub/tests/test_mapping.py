from datetime import datetime, timedelta
from unittest import TestCase
from unittest.mock import Mock, patch

import frappe

from twilio_call_hub import install
from twilio_call_hub.api import twiml
from twilio_call_hub.services import authorization as auth

DEFAULT = "+14155552672"
SECOND = "+14155552673"


class MappingTests(TestCase):
    def setUp(self):
        self.settings = frappe._dict(
            default_caller_id=DEFAULT,
            caller_ids=DEFAULT + "," + SECOND,
            routes={"US"},
            time_limit=300,
            max_call_duration=300,
            agent_ring_timeout=30,
            webhook_base_url="https://example.org",
        )
        self.mapping = frappe._dict(user="pilot", current_call_log="mirror")
        self.mapping.as_dict = lambda: self.mapping

    def test_default_explicit_and_revoked(self):
        s, m = self.settings, self.mapping
        m.caller_id = "+919876543210"
        self.assertEqual(auth.effective_caller_id(s, m), DEFAULT)
        m.custom_twilio_caller_id = SECOND
        self.assertEqual(auth.effective_caller_id(s, m), SECOND)
        s.caller_ids = DEFAULT
        self.assertIsNone(auth.effective_caller_id(s, m))

    def test_only_manager_can_assign_or_clear(self):
        doc = self.mapping
        doc.has_value_changed = lambda field: field == "custom_twilio_caller_id"
        previous = frappe._dict()
        doc.get_doc_before_save = lambda: previous
        with (
            patch.object(frappe, "only_for", side_effect=frappe.PermissionError) as check,
            patch.object(frappe, "db", Mock()) as db,
            patch.object(frappe, "throw", side_effect=frappe.ValidationError),
        ):
            db.get_single_value.return_value = self.settings.caller_ids
            doc.custom_twilio_caller_id = SECOND
            self.assertRaises(frappe.PermissionError, install.guard_mapping, doc)
            check.assert_called_once_with("System Manager")
            previous.custom_twilio_caller_id = SECOND
            doc.custom_twilio_caller_id = ""
            self.assertRaises(frappe.PermissionError, install.guard_mapping, doc)
            check.side_effect = None
            doc.custom_twilio_caller_id = "+14155552674"
            self.assertRaises(frappe.ValidationError, install.guard_mapping, doc)
            doc.custom_twilio_caller_id = DEFAULT
            install.guard_mapping(doc)

    def test_india_test_uses_actual_number(self):
        s = self.settings
        s.update(enable_test_mode=1, test_agent="pilot", test_destination_number="+919876543210")
        number = {"country_code": "IN", "e164": s.test_destination_number}
        self.assertFalse(auth.destination_allowed(s, number, "pilot", "+919876543211"))
        self.assertTrue(auth.destination_allowed(s, number, "pilot", SECOND))

    def test_twiml_rechecks_assignment_and_approved_list(self):
        s, m = self.settings, self.mapping
        params = dict(HubLog="log", Intent="test", From="client:pilot", CallSid="CA1")
        row = frappe._dict(
            name="log", user=m.user, mirror=m.current_call_log,
            expires_at=datetime.now() + timedelta(minutes=2),
            intent_digest=auth.digest("test"), caller_id=SECOND, country="US",
            destination="+14155552671", phone_field="mobile_no",
        )
        now = datetime.now()
        with (
            patch.object(twiml, "signed", return_value=(s, params)),
            patch.object(twiml, "is_twilio_enabled", return_value=True),
            patch.object(twiml.provider, "validate"),
            patch.object(twiml, "identity", return_value="pilot"),
            patch.object(twiml, "now_datetime", return_value=now),
            patch.object(twiml, "agent", return_value=m),
            patch.object(twiml, "reference", return_value=frappe._dict(mobile_no=row.destination)),
            patch.object(twiml, "get_working_hours_block_reason", return_value=None),
            patch.object(twiml, "get_blocked_reason", return_value=None),
            patch.object(twiml.mirror, "locked", return_value=row),
            patch.object(twiml.mirror, "persist") as persist,
            patch("twilio_call_hub.services.media.dial_options", return_value={}),
            patch.object(frappe, "db", Mock()),
            patch.object(frappe, "local", frappe._dict(flags=frappe._dict(in_test=False))),
        ):
            self.assertIn("Hangup", twiml.outbound().get_data(as_text=True))
            m.custom_twilio_caller_id = SECOND
            s.caller_ids = DEFAULT
            self.assertIn("Hangup", twiml.outbound().get_data(as_text=True))
            persist.assert_not_called()
            s.caller_ids = DEFAULT + "," + SECOND
            self.assertIn('callerId="' + SECOND + '"', twiml.outbound().get_data(as_text=True))
            persist.assert_called_once()
