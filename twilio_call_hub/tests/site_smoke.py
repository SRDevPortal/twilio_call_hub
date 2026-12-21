"""Rollback-only integration check. Run via bench execute on a disabled test site."""

from unittest.mock import patch
from uuid import uuid4

import frappe
from twilio.request_validator import RequestValidator
from vobiz_click_to_call.api import call as native
from werkzeug.test import EnvironBuilder
from werkzeug.wrappers import Request

from twilio_call_hub.api import call, capability, twiml
from twilio_call_hub.services import authorization, features, provider


def run():
    frappe.only_for("System Manager")
    assert not features.is_twilio_enabled()
    assert not frappe.db.count(features.LOG), "Use a clean test site"
    assert not frappe.db.exists(features.MAPPING, {"user": frappe.session.user})
    assert not capability.get_capability("ignored", "ignored")["twilio_enabled"]
    temp = "HUB-" + uuid4().hex
    phone = "+14155552671"
    old = getattr(frappe.local, "request", None)
    dummy = frappe._dict(
        webhook_base_url="https://example.org",
        auth_token=temp,
        account_sid="AC" + "1" * 32,
        api_key_sid="SK" + "2" * 32,
        api_key_secret=temp,
        twiml_application_sid="AP" + "3" * 32,
        default_caller_id="+14155552672",
        caller_ids="+14155552672",
        routes={"US"},
        max_call_duration=300,
        agent_ring_timeout=30,
        max_call_attempts_per_reference_per_day=1,
    )

    def post(method, params, invalid=None):
        url = provider.endpoint(dummy, method)
        if method != "outbound":
            url += "?log=" + start["twilio_call_log"]
        params["AccountSid"] = dummy.account_sid
        sig = invalid or RequestValidator(temp).compute_signature(url, params)
        frappe.local.request = Request(
            EnvironBuilder(
                path=url,
                method="POST",
                data=params,
                headers={"X-Twilio-Signature": sig},
            ).get_environ()
        )
        original_user = frappe.session.user
        try:
            frappe.session.user = "Guest"
            return getattr(twiml, method)()
        finally:
            frappe.session.user = original_user

    try:
        with (
            patch.object(frappe.db, "commit", return_value=None),
            patch.object(frappe, "publish_realtime") as events,
            patch.object(provider, "config", return_value=dummy),
            patch.object(authorization, "config", return_value=dummy),
        ):
            # Synthetic rows bypass business notifications and never leave this transaction.
            for dt, values in [
                (
                    features.MAPPING,
                    dict(
                        user=frappe.session.user,
                        enabled=1,
                        accept_calls=1,
                        availability_status="Available",
                        custom_allow_twilio=1,
                        auto_available_after_call=1,
                    ),
                ),
                ("CRM Lead", dict(mobile_no=phone)),
            ]:
                doc = frappe.get_doc(dict(doctype=dt, name=temp, **values))
                doc.db_insert()
            from unittest import TestCase

            from twilio_call_hub import jobs
            from twilio_call_hub.api import device

            case = TestCase()
            # Confirm server gates against uncommitted SQL values, invisible to other sessions.
            frappe.db.savepoint("switch_matrix")

            def flags(provider_on, console_on):
                frappe.db.set_single_value(
                    features.SETTINGS,
                    dict(enabled=provider_on, enable_vobiz_console=console_on),
                    update_modified=False,
                )

            with (
                patch.object(jobs, "client", side_effect=AssertionError),
                patch.object(device, "config", return_value=dummy),
            ):
                jobs.reconcile()
                jobs.repair()
                for provider_on in (0, 1):
                    for console_on in (0, 1):
                        flags(provider_on, console_on)
                        for opted in (0, 1):
                            frappe.db.set_value(
                                features.MAPPING, temp, "custom_allow_twilio", opted
                            )
                            allowed = bool(provider_on and console_on and opted)
                            response = capability.get_capability("CRM Lead", temp)
                            assert response["twilio_enabled"] == allowed, response
                            if not allowed:
                                with case.assertRaises(frappe.PermissionError):
                                    device.get_token()
                                with case.assertRaises(frappe.PermissionError):
                                    call.start_call(
                                        "CRM Lead", temp, "privacy:v1:invalid", temp
                                    )
                                assert not frappe.db.count(features.LOG)
                            else:
                                assert device.get_token()["ttl"] == 300
                for switches in ((0, 1), (1, 0)):
                    frappe.db.savepoint("before_intent")
                    attempt = call.start_call(
                        "CRM Lead", temp, response["selection"], uuid4().hex
                    )
                    request = dict(
                        HubLog=attempt["twilio_call_log"],
                        Intent=attempt["call_intent"],
                        CallSid="CA" + "7" * 32,
                        From="client:" + authorization.identity(frappe.session.user),
                    )
                    flags(*switches)
                    frappe.get_single(features.SETTINGS).on_update()
                    assert "Hangup" in post("outbound", request).get_data(as_text=True)
                    flags(1, 1)
                    assert "Hangup" in post("outbound", request).get_data(as_text=True)
                    jobs.reconcile_one(attempt["twilio_call_log"])
                    assert call.get_status(attempt["call_log"])["status"] == "Cancelled"
                    assert not frappe.db.get_value(
                        features.MAPPING, temp, "current_call_log"
                    )
                    frappe.db.rollback(save_point="before_intent")
            frappe.db.rollback(save_point="switch_matrix")
            assert not features.is_twilio_enabled()
            events.reset_mock()
            with (
                patch.object(features, "is_twilio_enabled", return_value=True),
                patch.object(capability, "is_twilio_enabled", return_value=True),
                patch.object(twiml, "is_twilio_enabled", return_value=True),
            ):
                cap = capability.get_capability("CRM Lead", temp)
                assert cap["twilio_enabled"], cap
                args = ("CRM Lead", temp, cap["selection"], temp)

                with case.assertRaises(frappe.PermissionError):
                    call.start_call("CRM Lead", temp, cap["selection"] + "x", temp)
                with patch.object(
                    authorization.safety, "get_blocked_reason", return_value="DND"
                ):
                    with case.assertRaises(frappe.ValidationError):
                        call.start_call(*args)
                # Simulate request rollback after a failed mirror insert and detect any premature commit.
                frappe.db.savepoint("mirror_failure")
                frappe.db.commit.reset_mock()
                with patch.object(
                    call.mirror,
                    "create",
                    side_effect=RuntimeError("mirror insert failed"),
                ):
                    with case.assertRaises(RuntimeError):
                        call.start_call(*args)
                frappe.db.commit.assert_not_called()
                frappe.db.rollback(save_point="mirror_failure")
                assert not frappe.db.count(features.LOG)
                assert not frappe.db.get_value(
                    features.MAPPING, temp, "current_call_log"
                )
                start = call.start_call(*args)
                with case.assertRaises(frappe.ValidationError):
                    call.start_call(*args[:3], uuid4().hex)
                assert (
                    frappe.db.get_value(features.MAPPING, temp, "current_call_log")
                    == start["call_log"]
                )
                assert call.start_call(*args)["call_log"] == start["call_log"]
                assert frappe.db.count(features.LOG, {"reference_name": temp}) == 1
                assert frappe.db.count(features.MIRROR, {"reference_name": temp}) == 1
                assert native.get_call_status(start["call_log"])["provider"] == "twilio"
                params = dict(
                    HubLog=start["twilio_call_log"],
                    Intent=start["call_intent"],
                    CallSid="CA" + "4" * 32,
                    From="client:" + authorization.identity(frappe.session.user),
                )
                with case.assertRaises(frappe.PermissionError):
                    post("outbound", params, "invalid")
                frappe.db.set_value(features.MAPPING, temp, "custom_allow_twilio", 0)
                with case.assertRaises(frappe.PermissionError):
                    post("outbound", params)
                frappe.db.set_value(features.MAPPING, temp, "custom_allow_twilio", 1)
                original = dummy.default_caller_id
                dummy.caller_ids = original + ",+14155552673"
                dummy.default_caller_id = "+14155552673"
                assert "Hangup" in post("outbound", params).get_data(as_text=True)
                dummy.default_caller_id = original
                xml = post("outbound", params).get_data(as_text=True)
                assert phone in xml and "record=" not in xml
                assert "Hangup" in post("outbound", params).get_data(as_text=True)
            # Existing calls finish even when the site switches are off.
            with case.assertRaises(frappe.PermissionError):
                call.retry_call(start["call_log"], uuid4().hex)
            with case.assertRaises(frappe.PermissionError):
                post(
                    "status",
                    dict(
                        CallSid="CA" + "5" * 32,
                        ParentCallSid="CA" + "6" * 32,
                        CallStatus="ringing",
                    ),
                )
            # Exercise the real End and Complete dispatch with simulated REST legs.
            frappe.db.savepoint("end_recovery")
            dummy.enable_cdr_sync = 0
            browser = frappe._dict(sid=params["CallSid"], status="in-progress")
            customer = frappe._dict(
                sid="CA" + "5" * 32,
                parent_call_sid=browser.sid,
                status="ringing",
                duration=0,
            )
            with (
                patch.object(jobs, "config", return_value=dummy),
                patch.object(jobs, "client") as factory,
            ):
                rest = factory.return_value
                rest.calls.return_value.fetch.return_value = browser
                rest.calls.list.return_value = [customer]
                end = call.end_call(start["call_log"])
                assert not end["terminal"] and not end["answer_time"]
                assert rest.calls.return_value.update.call_count == 2
                assert (
                    frappe.db.get_value(features.MAPPING, temp, "current_call_log")
                    == start["call_log"]
                )
                browser.status = "completed"
                customer.status = "no-answer"
                customer.duration = 45
                result = call.complete_call(start["call_log"])
                assert (
                    result["terminal"]
                    and result["status"] == "No Answer"
                    and not result["answer_time"]
                )
                assert result["duration"] == 0
                assert not frappe.db.get_value(
                    features.MAPPING, temp, "current_call_log"
                )
            frappe.db.rollback(save_point="end_recovery")
            events.reset_mock()
            for i, status in enumerate(
                ("ringing", "in-progress", "completed", "ringing")
            ):
                post(
                    "status",
                    dict(
                        CallSid="CA" + "5" * 32,
                        ParentCallSid=params["CallSid"],
                        CallStatus=status,
                        SequenceNumber=str(i),
                        CallDuration="12",
                    ),
                )
            final = call.get_status(start["call_log"])
            assert final["status"] == "Completed" and final["duration"] == 12
            assert not frappe.db.get_value(features.MAPPING, temp, "current_call_log")
            from twilio_call_hub.services import mirror

            checked = mirror.locked(start["twilio_call_log"])
            checked.sync_status = "Verify"
            mirror.persist(checked)
            assert (
                sum(
                    item.args[0] == "vobiz_call_disconnected"
                    for item in events.call_args_list
                )
                == 1
            )
            with patch.object(features, "is_twilio_enabled", return_value=True):
                with case.assertRaises(frappe.ValidationError):
                    call.retry_call(
                        start["call_log"], uuid4().hex, cap["selection"] + "x"
                    )
            from vobiz_click_to_call.services import disposition

            from twilio_call_hub.services.mirror import copy_outcome

            # A pending provider check and an after-commit outcome copy must coexist.
            checked.db_set("sync_status", "Verify")

            with (
                patch.object(
                    disposition,
                    "sync_call_disposition_safely",
                    return_value={"synced": True},
                ),
                patch.object(
                    disposition,
                    "get_manual_disposition_options",
                    return_value=["Follow Up Required"],
                ),
                patch.object(disposition, "add_disposition_comment") as comment,
                patch.object(
                    disposition, "upsert_follow_up_todo", return_value=None
                ) as todo,
            ):
                for _ in range(2):
                    disposition.save_call_disposition(
                        call_log=start["call_log"],
                        disposition="Follow Up Required",
                        notes="Synthetic",
                        follow_up_datetime="2030-12-31 09:00:00",
                    )
                assert comment.call_count == 1 and todo.call_count == 1
                copy_outcome(start["twilio_call_log"])
                assert mirror.locked(checked.name).sync_status == "Verify"
                frappe.db.set_value(features.MIRROR, start["call_log"], "duration", 1)
                with patch.object(jobs, "client", side_effect=AssertionError):
                    jobs.repair_mirrors()
                    jobs.repair_mirrors()
                assert (
                    frappe.db.get_value(features.MIRROR, start["call_log"], "duration")
                    == 12
                )
                assert frappe.db.count(features.MIRROR, {"reference_name": temp}) == 1
                assert (
                    call.get_status(start["call_log"])["disposition"]
                    == "Follow Up Required"
                )
            assert (
                frappe.db.get_value(features.MIRROR, start["call_log"], "status")
                == "Completed"
            )
    finally:
        frappe.local.request = old
        frappe.db.rollback()
    assert not frappe.db.exists(features.LOG, {"reference_name": temp})
    return "Signed call, replay, linked logs, disabled callbacks and rollback passed"
