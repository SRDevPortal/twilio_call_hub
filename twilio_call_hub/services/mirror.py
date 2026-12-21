import frappe
from frappe.utils import now_datetime
from vobiz_ai.api.call_log import sync_reference_links
from vobiz_click_to_call.services.availability_recovery import (
    after_call_state,
    record_transition,
)
from vobiz_click_to_call.services.reference_sync import request_reference_sync

from .features import LOG, MAPPING, MIRROR
from .lifecycle import FINAL


def create(row):
    doc = frappe.get_doc(
        dict(
            doctype=MIRROR,
            call_key="twilio_hub:" + row.name,
            source_app="twilio_call_hub",
            request_json=frappe.as_json({"external_provider": "twilio_call_hub"}),
            custom_twilio_hub_call_log=row.name,
            reference_doctype=row.reference_doctype,
            reference_name=row.reference_name,
            phone_field=row.phone_field,
            user=row.user,
            customer_number=row.destination,
            normalized_customer_number=row.destination,
            caller_id=row.caller_id,
            did_number=row.caller_id,
            call_flow="Agent First",
            direction="Outgoing",
            status=row.status,
            start_time=row.start_time,
            disposition=row.disposition,
            disposition_notes=row.notes,
            disposition_at=row.disposition_at,
            follow_up_datetime=row.follow_up_datetime,
            ai_status="Skipped",
            cdr_sync_status="Synced",
        )
    )
    doc.flags.hub_insert = True
    if row.reference_doctype in ("Patient", "CRM Lead"):
        sync_reference_links(doc)
    doc.insert(ignore_permissions=True, set_name=row.mirror or None)
    row.mirror = doc.name
    row.db_set("mirror", doc.name)
    request_reference_sync(doc.name)


def locked(name):
    # All lifecycle writers acquire mapping, provider log, then mirror in that order.
    user = frappe.db.get_value(LOG, name, "user")
    if not user:
        raise frappe.DoesNotExistError
    frappe.db.sql(
        "select name from `tabVobiz User Mapping` where user=%s order by name for update",
        user,
    )
    return frappe.get_doc(LOG, name, for_update=True)


def sync_lifecycle(row):
    """Recover the original mirror by its unique key before creating a replacement."""
    key = "twilio_hub:" + row.name
    linked = frappe.db.get_value(
        MIRROR,
        {"call_key": key},
        ["name", "source_app", "custom_twilio_hub_call_log", "user"],
        as_dict=True,
        for_update=True,
    )
    if linked:
        if (
            linked.source_app != "twilio_call_hub"
            or linked.custom_twilio_hub_call_log != row.name
            or linked.user != row.user
            or (row.mirror and row.mirror != linked.name)
        ):
            raise ValueError("Inconsistent Twilio mirror")
        if not row.mirror:
            row.db_set("mirror", linked.name)
    else:
        create(row)
    frappe.db.set_value(
        MIRROR,
        row.mirror,
        dict(
            status=row.status,
            call_status=row.provider_status,
            duration=row.duration or 0,
            billsec=row.duration or 0,
            answer_time=row.answer_time,
            end_time=row.end_time,
            error_message=row.error_message,
        ),
    )
    if row.get("recording_status"):
        from .media import sync_recording
        sync_recording(row)
    if row.status in FINAL:
        request_reference_sync(row.mirror)


def persist(row):
    terminal = row.status in FINAL
    first_completion = (
        terminal
        and frappe.db.get_value(LOG, row.name, "status", for_update=True) not in FINAL
    )
    now = now_datetime()
    row.last_sync = now
    row.sync_status = (
        "Outcome"
        if row.sync_status == "Outcome"
        else ("Done" if terminal else "Active")
    )
    row.attempts = 0
    row.next_retry = None
    from .media import finish_recording, queue_check

    finish_recording(row)
    row.save(ignore_permissions=True)
    sync_lifecycle(row)
    if first_completion and row.recording_status == "Processing":
        queue_check(row.name)
    if terminal and not first_completion:
        copy_outcome(row.name)
    if first_completion:
        from vobiz_click_to_call.services.realtime import call_completion_payload

        event = call_completion_payload(
            frappe.get_doc(MIRROR, row.mirror, for_update=True), row.user
        )
        event.update(manual_disposition=True, provider="twilio", terminal=True)
        frappe.publish_realtime(
            "vobiz_call_disconnected", event, user=row.user, after_commit=True
        )
        mapping = frappe.db.get_value(
            MAPPING,
            {"user": row.user, "current_call_log": row.mirror},
            [
                "name",
                "user",
                "enabled",
                "availability_status",
                "auto_available_after_call",
            ],
            as_dict=True,
            for_update=True,
        )
        if mapping:
            from vobiz_click_to_call.api.console import is_agent_console_online

            status, reason = after_call_state(
                mapping, browser=True, present=is_agent_console_online(row.user)
            )
            frappe.db.set_value(
                MAPPING,
                mapping.name,
                dict(
                    availability_status=status,
                    accept_calls=int(status == "Available"),
                    current_call_log="",
                    last_status_at=now,
                ),
            )
            record_transition(mapping, status, now, reason, row.mirror)
    frappe.publish_realtime(
        "twilio_hub_status",
        {"call_log": row.mirror, "status": row.status},
        user=row.user,
        after_commit=True,
    )


def on_update(doc, method=None):
    if (
        doc.flags.hub_insert
        or doc.get("source_app") != "twilio_call_hub"
        or not doc.disposition_at
        or not doc.has_value_changed("disposition_at")
    ):
        return
    # Commit the retry marker alongside the business update. Copy only after commit.
    name = doc.custom_twilio_hub_call_log
    # A pending verification also copies any outstanding outcome on success.
    frappe.db.sql(
        """update `tabTwilio Hub Call Log` set sync_status='Outcome'
        where name=%s and sync_status='Done'""",
        name,
    )

    def schedule():
        try:
            frappe.enqueue("twilio_call_hub.services.mirror.copy_outcome", name=name)
        except Exception:
            # A durable Outcome marker lets repair() retry without rerunning disposition.
            frappe.logger().warning("Deferred Twilio outcome copy for %s", name)

    frappe.db.after_commit.add(schedule)


def copy_outcome(name):
    row = locked(name)
    doc = frappe.get_doc(MIRROR, row.mirror, for_update=True)
    if doc.disposition_at and (
        row.sync_status == "Outcome" or row.disposition_at != doc.disposition_at
    ):
        frappe.db.set_value(
            LOG,
            name,
            dict(
                disposition=doc.disposition,
                notes=doc.disposition_notes,
                disposition_at=doc.disposition_at,
                follow_up_datetime=doc.follow_up_datetime,
                sync_status="Done" if row.sync_status == "Outcome" else row.sync_status,
            ),
        )


def disposition_guard(call_log, payload):
    from .authorization import digest

    name = frappe.db.get_value(LOG, {"mirror": call_log})
    row = locked(name)
    if row.status not in FINAL:
        frappe.throw("Confirm call termination before disposition.")
    fingerprint = digest(*payload)
    if row.outcome_digest == fingerprint:
        doc = frappe.get_doc(MIRROR, call_log, for_update=True)
        return dict(
            call_log=call_log,
            disposition=doc.disposition,
            follow_up_todo=doc.follow_up_todo,
            sr_followup_status=payload[3],
            dnd_marked=bool(doc.dnd_marked),
            lead_sync={"synced": True},
        )
    row.db_set("outcome_digest", fingerprint)
