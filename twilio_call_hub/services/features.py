import frappe
from frappe.utils import cint

SETTINGS = "Twilio Hub Settings"
LOG = "Twilio Hub Call Log"
MAPPING = "Vobiz User Mapping"
MIRROR = "Vobiz Call Log"


def is_twilio_enabled(lock=False):
    # Never trust a boot flag or a cached settings document for admission.
    try:
        rows = frappe.db.sql(
            "select field, value from tabSingles where doctype=%s and field in ('enabled','enable_vobiz_console')"
            + (" lock in share mode" if lock else ""),
            SETTINGS,
        )
        flags = dict(rows)
        return all(cint(flags.get(k)) == 1 for k in ("enabled", "enable_vobiz_console"))
    except Exception:
        # A missing table during install must not break Desk boot. Never mask a transaction failure.
        if lock:
            raise
        return False


def require_enabled():
    if not is_twilio_enabled(lock=True):
        frappe.throw("Twilio calling is disabled", frappe.PermissionError)


def has_agent_access():
    """Check console visibility without requiring the agent to be idle."""
    user = frappe.session.user
    if not user or user == "Guest":
        return False
    try:
        rows = frappe.db.sql(
            """select m.custom_allow_twilio
               from `tabVobiz User Mapping` m
               join `tabUser` u on u.name=m.user
               where m.user=%s and m.enabled=1 and u.enabled=1 limit 2""",
            user,
        )
    except Exception:
        # Desk must still open during installation or a partial migration.
        return False
    return len(rows) == 1 and cint(rows[0][0]) == 1


def boot(bootinfo):
    bootinfo.twilio_call_hub = {"enabled": is_twilio_enabled() and has_agent_access()}


@frappe.whitelist()
def state():
    return {"enabled": is_twilio_enabled() and has_agent_access()}
