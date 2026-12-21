"""Claim due work briefly. Never hold a call or agent lock across Twilio I/O."""

import frappe
from frappe.utils import add_to_date, cint, get_datetime, now_datetime

from .services import mirror
from .services.features import LOG, is_twilio_enabled
from .services.lifecycle import FINAL, advance
from .services.provider import client, config


def defer(name, failed=False):
    row = mirror.locked(name)
    if row.sync_status == "Done":
        return
    attempts = cint(row.attempts) + 1 if failed else 0
    fields = dict(
        attempts=attempts,
        next_retry=add_to_date(
            now_datetime(), seconds=min(1800, 60 * 2 ** min(attempts, 5))
        ),
    )
    if attempts >= 6:
        fields.update(
            sync_status="Review", error_message="Reconciliation requires review"
        )
    frappe.db.set_value(LOG, name, fields)


def reconcile_one(name, scheduled=False):
    row = mirror.locked(name)
    if scheduled and (
        row.sync_status in ("Done", "Review")
        or (row.next_retry and get_datetime(row.next_retry) > now_datetime())
    ):
        return
    if row.sync_status == "Outcome":
        mirror.copy_outcome(name)
        return
    if not row.browser_sid:
        if (
            not row.consumed_at
            and not row.end_time
            and (
                get_datetime(row.expires_at) <= now_datetime()
                or not is_twilio_enabled()
            )
        ):
            advance(row, "canceled")
            mirror.persist(row)
        return
    if row.status in FINAL and row.sync_status != "Verify":
        return
    frappe.db.set_value(
        LOG,
        name,
        "next_retry",
        add_to_date(now_datetime(), minutes=2),
        update_modified=False,
    )
    frappe.db.commit()
    api = client(config())
    parent = api.calls(row.browser_sid).fetch()
    children = api.calls.list(parent_call_sid=row.browser_sid, limit=2)
    if len(children) > 1:
        raise ValueError("Multiple customer legs")
    child = children[0] if children else None
    if child and (
        child.parent_call_sid != row.browser_sid
        or (row.customer_sid and row.customer_sid != child.sid)
    ):
        raise ValueError("Provider identity mismatch")
    terminal = {"completed", "failed", "busy", "canceled", "no-answer"}
    if row.end_requested:
        for leg in (child, parent):
            if leg and leg.status not in terminal:
                api.calls(leg.sid).update(status="completed")
    if not child:
        if (
            parent.status not in terminal
            or row.customer_sid
            or parent.status == "completed"
        ):
            defer(name, failed=parent.status in terminal)
            return
        status, duration = parent.status, 0
    else:
        status, duration = child.status, child.duration
    current = mirror.locked(name)
    if child:
        if current.customer_sid and current.customer_sid != child.sid:
            raise ValueError("Customer leg changed")
        current.customer_sid = child.sid
    if advance(current, status, duration, authoritative=True):
        mirror.persist(current)
    elif (
        current.status in FINAL
        and current.sync_status == "Verify"
        and status == current.provider_status
    ):
        mirror.persist(current)
    elif current.status not in FINAL:
        defer(name)


def run(names, scheduled=True):
    for name in names:
        try:
            reconcile_one(name, scheduled=scheduled)
            frappe.db.commit()
        except Exception:
            frappe.db.rollback()
            defer(name, failed=True)
            frappe.db.commit()


def repair_mirrors(after="", limit=100):
    """Compare one bounded page locally, even with historical CDR imports off."""
    rows = frappe.db.sql(
        """
        select h.name, (m.name is null or not (m.status <=> h.status)
            or not (m.call_status <=> h.provider_status)
            or coalesce(m.duration,0) != coalesce(h.duration,0)
            or coalesce(m.billsec,0) != coalesce(h.duration,0)
            or not (m.answer_time <=> h.answer_time)
            or not (m.end_time <=> h.end_time)) as stale
        from `tabTwilio Hub Call Log` h
        left join `tabVobiz Call Log` m on m.name=h.mirror
        where h.name > %s order by h.name limit %s""",
        (after, limit),
    )
    for name, stale in rows:
        if not stale:
            continue
        try:
            row = mirror.locked(name)
            mirror.sync_lifecycle(row)
            frappe.db.commit()
        except Exception:
            frappe.db.rollback()
            frappe.logger().warning("Twilio lifecycle repair failed for %s", name)
    return rows[-1][0] if len(rows) == limit else ""


def reconcile():
    names = frappe.db.sql(
        """select name from `tabTwilio Hub Call Log`
        where sync_status in ('Active','Pending','Verify') and (next_retry is null or next_retry<=%s)
        order by next_retry, creation limit 25""",
        now_datetime(),
        pluck=True,
    )
    run(names)
    cursor = "twilio_hub:mirror_cursor"
    cache = frappe.cache()
    with cache.lock("twilio_hub:mirror_audit", timeout=120, blocking_timeout=2):
        after = cache.get_value(cursor) or ""
        cache.set_value(cursor, repair_mirrors(after))


def repair():
    run(
        frappe.db.sql(
            """select name from `tabTwilio Hub Call Log` where sync_status='Outcome'
        and (next_retry is null or next_retry<=%s) order by creation limit 25""",
            now_datetime(),
            pluck=True,
        )
    )
    if not is_twilio_enabled():
        return
    s = config()
    if cint(s.enable_call_recording):
        from .services.media import PENDING, queue_check

        for name in frappe.get_all(LOG, filters={
            "status": ["in", list(FINAL)], "recording_status": ["in", list(PENDING)],
            "end_time": ["<", add_to_date(now_datetime(), minutes=-1)],
        }, pluck="name", order_by="end_time", limit_page_length=20):
            queue_check(name)
    if not cint(s.enable_cdr_sync):
        return
    # Audit recently completed customer legs once, after callback delivery settles.
    now = now_datetime()
    names = frappe.db.sql(
        """select name from `tabTwilio Hub Call Log` where sync_status='Done'
        and customer_sid is not null and end_time between %s and %s
        and last_sync < date_add(end_time, interval 5 minute)
        order by end_time limit 20""",
        (
            add_to_date(now, days=-cint(s.cdr_sync_lookback_days)),
            add_to_date(now, minutes=-5),
        ),
        pluck=True,
    )
    for name in names:
        row = mirror.locked(name)
        if row.sync_status == "Done":
            row.db_set("sync_status", "Verify")
    frappe.db.commit()
    run(names)


@frappe.whitelist(methods=["POST"])
def retry_failed():
    frappe.only_for("System Manager")
    for name in frappe.get_all(
        LOG, filters={"sync_status": "Review"}, pluck="name", limit_page_length=50
    ):
        row = mirror.locked(name)
        if row.sync_status == "Review":
            frappe.db.set_value(
                LOG,
                name,
                dict(
                    sync_status="Verify"
                    if row.browser_sid
                    else ("Outcome" if row.status in FINAL else "Active"),
                    attempts=0,
                    next_retry=None,
                ),
            )
