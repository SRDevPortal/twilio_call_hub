from unittest import TestCase
from unittest.mock import Mock, patch

import frappe
from new_assignement_system.engine import international as route
from new_assignement_system.engine.international_numbers import (
    classify as classify_lead,
)

from twilio_call_hub.api import call, capability, device, provisioning
from twilio_call_hub.services import features, lifecycle, numbers, provider


class HubTests(TestCase):
    def test_console_access_requires_one_opted_in_mapping(self):
        with (
            patch.object(frappe, "local", frappe._dict(flags=frappe._dict(in_test=False))),
            patch.object(frappe, "session", frappe._dict(user="agent")),
            patch.object(frappe, "db", Mock()) as db,
            patch.object(features, "is_twilio_enabled", return_value=True),
            patch.object(capability, "is_twilio_enabled", return_value=True),
            patch.object(capability, "reference") as reference,
        ):
            for rows in ([], [(0,)], [(1,), (0,)], [(1,)]):
                db.sql.return_value = rows
                boot = frappe._dict()
                features.boot(boot)
                self.assertEqual(boot.twilio_call_hub, features.state())
                self.assertEqual(features.state()["enabled"], rows == [(1,)])
                if rows != [(1,)]:
                    self.assertFalse(capability.get_capability("CRM Lead", "x")["enabled"])
                    self.assertEqual(capability.get_queue_classifications([{}]), [])
                    reference.assert_not_called()

    def test_dedicated_provisioning(self):
        s = frappe._dict(
            webhook_base_url="https://example.org", account_sid="AC" + "1" * 32
        )
        url = provider.endpoint(s, "outbound")
        app = frappe._dict(sid="AP" + "2" * 32, friendly_name="Hub", voice_url=url)
        api = Mock()
        api.applications.list.return_value = []
        api.applications.create.return_value = app
        api.applications.return_value.fetch.return_value = app
        api.applications.return_value.update.return_value = app
        doc = Mock()
        with (
            patch.object(
                frappe, "local", frappe._dict(flags=frappe._dict(in_test=False))
            ),
            patch.object(frappe, "only_for"),
            patch.object(frappe, "cache") as cache,
            patch.object(frappe, "get_single", return_value=doc),
            patch.object(frappe, "db", Mock()),
            patch.object(frappe, "throw", side_effect=frappe.ValidationError),
            patch.object(provisioning, "label", return_value="Hub"),
            patch.object(provisioning, "client", return_value=api),
            patch.object(provisioning, "config", return_value=s),
            patch.object(provisioning, "validate"),
        ):
            sync = provisioning.sync_twilio_configuration
            preview = (url, s.account_sid, "Create dedicated application")
            self.assertEqual(sync(*preview), app.sid)
            s.twiml_application_sid = doc.twiml_application_sid
            self.assertRaises(frappe.ValidationError, sync, *preview)
            self.assertRaises(
                frappe.ValidationError, sync, url, "other-account", app.sid
            )
            self.assertEqual(sync(url, s.account_sid, app.sid), app.sid)
            app.voice_url = "https://other.example.org/inbound"
            self.assertRaises(frappe.ValidationError, sync, url, s.account_sid, app.sid)
            api.applications.create.assert_called_once()
            api.applications.return_value.update.assert_called_once()
            api.incoming_phone_numbers.assert_not_called()
            self.assertEqual(cache.return_value.lock.call_count, 5)

    def test_switches(self):
        with patch.object(frappe, "db", Mock()) as db:
            for enabled in (0, 1):
                for console in (0, 1):
                    db.sql.return_value = [
                        ("enabled", str(enabled)),
                        ("enable_vobiz_console", str(console)),
                    ]
                    self.assertEqual(
                        features.is_twilio_enabled(), bool(enabled and console)
                    )
            db.sql.side_effect = RuntimeError()
            self.assertFalse(features.is_twilio_enabled())

    @patch.object(frappe, "local", frappe._dict(flags=frappe._dict(in_test=False)))
    def test_initial_workdesk_selection(self):
        from vobiz_click_to_call.api import console

        def context(*args, **kwargs):
            return {"phone_choices": [{"fieldname": "first"}, {"fieldname": "second"}]}

        with patch.object(console, "get_reference_context", side_effect=context), patch.object(
            capability, "get_capability", return_value={"enabled": True, "twilio_enabled": False}
        ) as check:
            result = capability.workdesk_context("CRM Lead", "lead", "1")
            check.assert_called_once_with("CRM Lead", "lead", "first")
            self.assertFalse(result["phone_choices"][0]["hub_initial"]["data"]["twilio_enabled"])
            self.assertNotIn("hub_initial", result["phone_choices"][1])
            capability.workdesk_context("Patient", "patient", 1)
            capability.workdesk_context("CRM Lead", "lead", 0)
            self.assertEqual(check.call_count, 1)
            check.return_value = {"enabled": False}
            self.assertEqual(capability.workdesk_context("CRM Lead", "lead", 1), context())

    def test_disabled(self):
        with (
            patch.object(features, "is_twilio_enabled", return_value=False),
            patch.object(capability, "is_twilio_enabled", return_value=False),
            patch.object(frappe, "throw", side_effect=frappe.PermissionError),
            patch.object(frappe, "get_doc", side_effect=AssertionError),
            patch.object(
                frappe, "local", frappe._dict(flags=frappe._dict(in_test=False))
            ),
        ):
            self.assertFalse(capability.get_capability("Patient", "x")["enabled"])
            self.assertEqual(capability.get_queue_classifications([]), [])
            self.assertRaises(
                frappe.PermissionError, call.start_call, "Patient", "x", "bad", "bad"
            )
            self.assertRaises(frappe.PermissionError, call.retry_call, "old", "new")
            self.assertRaises(frappe.PermissionError, device.get_token)

    def test_number_parity(self):
        for raw, expected in [
            ("+919876543210", "IN"),
            ("00919876543210", "IN"),
            ("09876543210", "IN"),
            ("9876543210", "IN"),
            ("00442079460018", "GB"),
            ("+14155552671", "US"),
            ("442079460018", None),
            ("123", None),
            ("1234 ext. 56", None),
            ("", None),
        ]:
            data = numbers.classify(raw)
            self.assertEqual((data or {}).get("country_code"), expected, raw)
            self.assertEqual(data, classify_lead(raw))

    def test_india_exception_scoped_to_pair(self):
        from twilio_call_hub.services.authorization import destination_allowed

        s = frappe._dict(
            routes={"US"},
            test_agent="pilot",
            test_destination_number="+919876543210",
            default_caller_id="+14155552671",
        )
        number = numbers.classify("9876543210")
        self.assertFalse(destination_allowed(s, number, "pilot"))
        s.enable_test_mode = 1
        self.assertTrue(destination_allowed(s, number, "pilot"))
        self.assertFalse(destination_allowed(s, number, "other"))
        self.assertFalse(
            destination_allowed(s, numbers.classify("+919876543211"), "pilot")
        )
        self.assertTrue(
            destination_allowed(s, numbers.classify("+14155552671"), "other")
        )
        self.assertFalse(
            destination_allowed(s, numbers.classify("+442079460018"), "pilot")
        )
        s.default_caller_id = "+919876543211"
        self.assertFalse(destination_allowed(s, number, "pilot"))
        s.enable_test_mode = 0
        s.routes.add("IN")
        self.assertFalse(destination_allowed(s, number, "pilot"))

    def test_approved_list(self):
        self.assertEqual(
            provider.callers("+14155552671,0014155552671"), ["+14155552671"]
        )

    def test_activation_policy(self):
        settings = frappe._dict(
            webhook_base_url="https://example.org",
            account_sid="AC" + "1" * 32,
            api_key_sid="SK" + "2" * 32,
            twiml_application_sid="AP" + "3" * 32,
            api_key_secret="test",
            auth_token="test",
            routes={"US"},
            caller_ids="+14155552671,+14155552672",
            default_caller_id="+14155552672",
        )
        with (
            patch.object(frappe, "db", Mock()) as db,
            patch.object(frappe, "throw", side_effect=frappe.ValidationError),
        ):
            db.exists.return_value = True
            db.get_single_value.return_value = 0
            provider.validate(settings)
            self.assertEqual(settings.default_caller_id, "+14155552672")
            for change in (
                {"api_key_secret": ""},
                {"default_caller_id": "+14155552673"},
                {"routes": set()},
                {"routes": {"IN"}},
                {"webhook_base_url": "https://127.0.0.1"},
            ):
                self.assertRaises(
                    frappe.ValidationError,
                    provider.validate,
                    frappe._dict({**settings, **change}),
                )
            db.get_single_value.return_value = 1
            self.assertRaises(frappe.ValidationError, provider.validate, settings)

    def test_late_events(self):
        with patch.object(lifecycle, "now_datetime", return_value="2026-12-18"):
            for status in ("busy", "failed", "no-answer", "completed", "canceled"):
                row = frappe._dict(status="Initiated", sequence=-1)
                self.assertTrue(lifecycle.advance(row, "in-progress", sequence=2))
                self.assertFalse(lifecycle.advance(row, "ringing", sequence=1))
                self.assertTrue(lifecycle.advance(row, status, duration=22))
                self.assertFalse(lifecycle.advance(row, "ringing", sequence=4))
                self.assertFalse(lifecycle.advance(row, status, duration=22))
                self.assertEqual(row.duration, 22 if status == "completed" else 0)

    def test_rotation(self):
        rule = frappe._dict(
            target_type="Agent Group",
            last_assigned_user="a",
            members=[frappe._dict(user=x, enabled=x != "b") for x in "abcd"],
        )
        self.assertEqual(route.rotation(rule), ["c", "d", "a"])
        rule.last_assigned_user = "missing"
        self.assertEqual(route.rotation(rule), ["a", "c", "d"])

    def test_routing_fallback(self):
        row = frappe._dict(name="lead", mobile_no="", phone="+14155552671")
        with (
            patch.object(route, "enabled", return_value=True),
            patch.object(route, "select", return_value=(None, None, "missing")),
            patch.object(route, "log_assignment") as log,
            patch.object(frappe, "as_json", return_value="{}"),
        ):
            assign = Mock()
            self.assertIsNone(route.route(row, "Insert", None, assign))
            log.assert_called_once()
            assign.assert_not_called()

    def test_owner_and_disabled(self):
        with (
            patch.object(route, "enabled", return_value=False),
            patch.object(route, "foreign", side_effect=AssertionError),
        ):
            for owner in ("agent", None):
                self.assertIsNone(
                    route.route(frappe._dict(lead_owner=owner), "Insert", None, Mock())
                )
