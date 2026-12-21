import secrets

import frappe
from frappe.rate_limiter import rate_limit
from frappe.utils import add_to_date, get_datetime, now_datetime
from vobiz_click_to_call.api.call import mark_mapping_busy
from vobiz_click_to_call.number_privacy import phone_choice

from twilio_call_hub.services import mirror
from twilio_call_hub.services.authorization import (
    agent,
    check_limits,
    digest,
    policy,
    reference,
    resolve,
)
from twilio_call_hub.services.features import LOG, require_enabled
from twilio_call_hub.services.lifecycle import FINAL, advance
from twilio_call_hub.services.numbers import classify


def result(row):
    return dict(
        provider="twilio",
        manual_disposition=True,
        disposition=row.disposition,
        name=row.mirror,
        call_log=row.mirror,
        twilio_call_log=row.name,
        vobiz_call_log=row.mirror,
        reference_doctype=row.reference_doctype,
        reference_name=row.reference_name,
        status=row.status,
        call_status=row.provider_status,
        duration=row.duration or 0,
        recording_status=row.get("recording_status"),
        recording_error=row.get("recording_error"),
        connected_seconds=(
            max(0, int((now_datetime() - get_datetime(row.answer_time)).total_seconds()))
            if row.status == "Connected" and row.answer_time else 0
        ),
        terminal=row.status in FINAL,
        direction="Outgoing",
        call_flow="Agent First",
        customer_leg_attempted=bool(row.customer_sid),
        customer_number_display=row.masked_number,
        start_time=row.start_time,
        answer_time=row.answer_time,
        end_time=row.end_time,
    )


def owned(call_log):
    if not isinstance(call_log, str):
        raise frappe.PermissionError
    name = frappe.db.get_value(LOG, {"mirror": call_log, "user": frappe.session.user})
    if not name:
        raise frappe.PermissionError
    return frappe.get_doc(LOG, name)


@frappe.whitelist(methods=["POST"])
def start_call(reference_doctype, reference_name, selection, request_id, retry_of=None):
    require_enabled()
    if retry_of is not None and not isinstance(retry_of, str):
        raise frappe.PermissionError
    if (
        not isinstance(request_id, str)
        or not 16 <= len(request_id) <= 128
        or not str(selection).startswith("privacy:v1:")
    ):
        frappe.throw("Invalid request or contact selection")
    m = agent(lock=True, available=False)
    key = digest(m.user, request_id)
    fingerprint = digest(reference_doctype, reference_name, selection, retry_of)
    existing = frappe.db.get_value(LOG, {"request_key": key}, "name", for_update=True)
    if existing:
        row = frappe.get_doc(LOG, existing, for_update=True)
        if row.fingerprint != fingerprint:
            frappe.throw("Request identifier already used")
        return result(row)
    from vobiz_system_call.api.lifecycle import assert_available

    assert_available(m)
    doc = reference(reference_doctype, reference_name)
    field, raw = resolve(doc, selection)
    data = classify(raw)
    s = policy(data, doc, m)
    if retry_of:
        prior = owned(retry_of)
        if (
            prior.status not in FINAL
            or prior.destination != data["e164"]
            or (prior.reference_doctype, prior.reference_name)
            != (doc.doctype, doc.name)
        ):
            frappe.throw("Previous call cannot be retried")
    check_limits(s, doc, m.user)
    now, intent = now_datetime(), secrets.token_urlsafe(32)
    row = frappe.get_doc(
        dict(
            doctype=LOG,
            request_key=key,
            fingerprint=fingerprint,
            user=m.user,
            reference_doctype=doc.doctype,
            reference_name=doc.name,
            phone_field=field,
            destination=data["e164"],
            country=data["country_code"],
            masked_number="********" + data["e164"][-4:],
            caller_id=s.effective_caller_id,
            intent_digest=digest(intent),
            expires_at=add_to_date(now, seconds=90),
            start_time=now,
            status="Initiated",
            sync_status="Active",
            sequence=-1,
            retry_of=prior.name if retry_of else None,
        )
    )
    row.insert(ignore_permissions=True)
    mirror.create(row)
    mark_mapping_busy(m.name, row.mirror)
    frappe.db.commit()
    return dict(result(row), call_intent=intent)


@frappe.whitelist()
def get_status(call_log):
    return result(owned(call_log))


@frappe.whitelist(methods=["POST"])
@rate_limit(limit=6, seconds=60)
def check_audio(call_log):
    from twilio_call_hub.services.media import PENDING, check_recording

    row = owned(call_log)
    if row.status == "Completed" and row.recording_status in PENDING:
        check_recording(row.name)
    return get_status(call_log)


@frappe.whitelist(methods=["POST"])
def end_call(call_log):
    row = mirror.locked(owned(call_log).name)
    if row.status not in FINAL:
        row.end_requested = 1
        if not row.consumed_at:
            advance(row, "canceled")
            mirror.persist(row)
        else:
            row.db_set("end_requested", 1)
            frappe.db.commit()
            from twilio_call_hub.jobs import run

            run([row.name], scheduled=False)
    return get_status(call_log)


@frappe.whitelist(methods=["POST"])
def complete_call(call_log):
    row = owned(call_log)
    if row.status not in FINAL:
        from twilio_call_hub.jobs import run

        run([row.name], scheduled=False)
    return get_status(call_log)


@frappe.whitelist(methods=["POST"])
def retry_call(call_log, request_id, selection=None):
    require_enabled()
    row = owned(call_log)
    doc = reference(row.reference_doctype, row.reference_name)
    raw = doc.get(row.phone_field)
    if (classify(raw) or {}).get(
        "e164"
    ) != row.destination or selection != phone_choice(doc.doctype, doc.name, raw):
        frappe.throw("Saved destination changed")
    return start_call(
        doc.doctype,
        doc.name,
        phone_choice(doc.doctype, doc.name, raw),
        request_id,
        call_log,
    )


def dispatch(action, call_log, **kwargs):
    if action == "stream":
        from twilio_call_hub.services.media import playback
        return playback(call_log)
    if action == "disposition":
        from twilio_call_hub.services.mirror import disposition_guard

        return disposition_guard(call_log, **kwargs)
    if action == "retry":
        frappe.throw("Retry from the Twilio browser controls")
    return {"status": get_status, "cancel": end_call, "complete": complete_call}[
        action
    ](call_log)
