import hmac

import frappe
from frappe.utils import get_datetime, now_datetime
from twilio.request_validator import RequestValidator
from twilio.twiml.voice_response import VoiceResponse
from vobiz_click_to_call.services.safety import (
    get_blocked_reason,
    get_working_hours_block_reason,
)
from werkzeug.wrappers import Response

from twilio_call_hub.services import mirror, provider
from twilio_call_hub.services.authorization import (
    agent,
    destination_allowed,
    digest,
    effective_caller_id,
    identity,
    reference,
)
from twilio_call_hub.services.features import is_twilio_enabled
from twilio_call_hub.services.lifecycle import FINAL, advance
from twilio_call_hub.services.numbers import classify


def signed(method):
    s = provider.config()
    req = frappe.request
    url = provider.endpoint(s, method)
    if req.query_string:
        url += "?" + req.query_string.decode("ascii")
    signature = req.headers.get("X-Twilio-Signature", "")
    if (
        not s.auth_token
        or not signature
        or req.form.get("AccountSid") != s.account_sid
        or not RequestValidator(s.auth_token).validate(url, req.form, signature)
    ):
        raise frappe.PermissionError
    return s, req.form


def xml(response):
    return Response(str(response), content_type="application/xml")


@frappe.whitelist(allow_guest=True, methods=["POST"])
def outbound():
    response = VoiceResponse()
    if not is_twilio_enabled(lock=True):
        response.hangup()
        return xml(response)
    s, p = signed("outbound")
    provider.validate(s)
    if not p.get("HubLog") or not p.get("Intent"):
        response.hangup()
        return xml(response)
    row = mirror.locked(p["HubLog"])
    if (
        not hmac.compare_digest(row.intent_digest, digest(p.get("Intent")))
        or row.consumed_at
        or row.status in FINAL
        or get_datetime(row.expires_at) <= now_datetime()
        or p.get("From") != "client:" + identity(row.user)
        or not p.get("CallSid")
    ):
        response.hangup()
        return xml(response)
    m = agent(row.user, lock=True, available=False)
    doc = reference(row.reference_doctype, row.reference_name, row.user)
    selected = classify(doc.get(row.phone_field))
    caller_id = effective_caller_id(s, m)
    if (
        get_working_hours_block_reason(m.as_dict())
        or m.current_call_log != row.mirror
        or not caller_id
        or not destination_allowed(s, selected, row.user, caller_id)
        or row.country != selected["country_code"]
        or row.caller_id != caller_id
        or selected["e164"] != row.destination
        or get_blocked_reason(row.destination, doc.doctype, doc.name)
    ):
        response.hangup()
        return xml(response)
    from twilio_call_hub.services.media import dial_options
    options = dial_options(s, row)
    row.browser_sid = p["CallSid"]
    row.consumed_at = now_datetime()
    mirror.persist(row)
    action = provider.endpoint(s, "dial_complete") + "?log=" + row.name
    dial = response.dial(
        **options,
        caller_id=row.caller_id,
        timeout=int(s.agent_ring_timeout),
        time_limit=int(s.max_call_duration),
        action=action,
        method="POST",
    )
    dial.number(
        row.destination,
        status_callback=provider.endpoint(s, "status") + "?log=" + row.name,
        status_callback_method="POST",
        status_callback_event="initiated ringing answered completed",
    )
    frappe.db.commit()
    return xml(response)


def receive(complete):
    s, p = signed("dial_complete" if complete else "status")
    row = mirror.locked(frappe.request.args["log"])
    parent = p.get("CallSid" if complete else "ParentCallSid")
    child = p.get("DialCallSid" if complete else "CallSid")
    if (
        not row.browser_sid
        or row.browser_sid != parent
        or not child
        or (row.customer_sid and child != row.customer_sid)
    ):
        raise frappe.PermissionError
    row.customer_sid = child
    status = p.get("DialCallStatus" if complete else "CallStatus")
    duration = p.get("DialCallDuration" if complete else "CallDuration")
    if advance(row, status, duration, p.get("SequenceNumber")):
        if s.store_raw_payloads:
            # Keep only bounded operational fields, never request headers, intent, numbers or tokens.
            row.callback_diagnostics = frappe.as_json(
                {
                    "event": "dial_complete" if complete else "status",
                    "status": status,
                    "sequence": frappe.utils.cint(p.get("SequenceNumber")),
                    "duration": frappe.utils.cint(duration),
                }
            )
        row.error_code = str(p.get("ErrorCode") or "")[:24]
        row.error_message = (
            ("Twilio error " + row.error_code) if row.error_code.isdigit() else ""
        )
        mirror.persist(row)
    elif (
        row.status in FINAL
        and status in ("completed", "failed", "busy", "no-answer", "canceled")
        and row.provider_status != status
    ):
        row.db_set("sync_status", "Verify")
    return xml(VoiceResponse()) if complete else Response("OK")


@frappe.whitelist(allow_guest=True, methods=["POST"])
def status():
    return receive(False)


@frappe.whitelist(allow_guest=True, methods=["POST"])
def dial_complete():
    return receive(True)


@frappe.whitelist(allow_guest=True, methods=["POST"])
def recording():
    from twilio_call_hub.services.media import receive_recording

    settings, form = signed("recording")
    receive_recording(settings, mirror.locked(frappe.request.args["log"]), form)
    return Response("OK")
