import hashlib
import json

import frappe
from frappe.utils import cint, today
from vobiz_click_to_call import number_privacy
from vobiz_click_to_call.api import call as core
from vobiz_click_to_call.services import safety, settings
from vobiz_system_call.api.lifecycle import assert_available

from .features import MAPPING
from .provider import callers, config, validate


def digest(*args):
    return hashlib.sha256(json.dumps(args, default=str).encode()).hexdigest()


def identity(user):
    return "hub_" + digest(frappe.local.site, user)[:40]


def agent(user=None, lock=False, available=True):
    user = user or frappe.session.user
    rows = frappe.db.sql(
        "select name,custom_allow_twilio from `tabVobiz User Mapping` where user=%s and enabled=1"
        + (" for update" if lock else ""),
        user,
        as_dict=True,
    )
    if (
        user == "Guest"
        or len(rows) != 1
        or not cint(rows[0].custom_allow_twilio)
        or not frappe.db.get_value("User", user, "enabled")
    ):
        frappe.throw("Twilio access is disabled for this agent", frappe.PermissionError)
    mapping = frappe.get_doc(MAPPING, rows[0].name, for_update=lock)
    if available:
        assert_available(mapping)
    return mapping


def reference(dt, name, user=None):
    if (
        not settings.get_settings().enabled
        or not isinstance(dt, str)
        or dt not in settings.get_allowed_doctypes()
        or not isinstance(name, str)
    ):
        raise frappe.PermissionError
    doc = frappe.get_doc(dt, name)
    if not doc.has_permission("read", user=user) and not core.has_mapped_patient_access(
        dt, name, user
    ):
        raise frappe.PermissionError
    return doc


def choices(doc):
    fields = {"Patient": ("mobile", "phone"), "CRM Lead": ("mobile_no", "phone")}.get(
        doc.doctype
    )
    if fields:
        return [(f, doc.get(f)) for f in fields if str(doc.get(f) or "").strip()]
    return [(f, raw) for f, raw in core.collect_phone_candidates(doc) if "." not in f]


def resolve(doc, selection):
    options = choices(doc)
    if not selection and len(options) == 1:
        return options[0]
    if str(selection).startswith(number_privacy.PREFIX):
        raw, field = number_privacy.resolve_choice(doc, selection, options)
        return field, raw
    if not number_privacy.restricted():
        for field, raw in options:
            if field == selection:
                return field, raw
    frappe.throw("Select a saved contact again")


def effective_caller_id(s, mapping):
    # Only blank assignments inherit the validated default. Never redirect a revoked ID.
    selected = mapping.get("custom_twilio_caller_id") or s.default_caller_id
    return selected if selected in callers(s.caller_ids) else None


def destination_allowed(s, data, user, caller_id=None):
    if caller_id is None:
        caller_id = s.default_caller_id
    if not data:
        return False
    if data["country_code"] == "IN":
        return bool(
            cint(s.get("enable_test_mode")) == 1
            and user
            and user == s.get("test_agent")
            and data["e164"] == s.get("test_destination_number")
            and (caller_id or "").startswith("+")
            and not caller_id.startswith("+91")
        )
    return (
        data["classification"] == "international" and data["country_code"] in s.routes
    )


def policy(data, doc, mapping):
    if not data:
        frappe.throw("Select a valid saved phone number")
    s = config()
    validate(s)
    s.effective_caller_id = effective_caller_id(s, mapping)
    if not s.effective_caller_id:
        frappe.throw("Your assigned Twilio caller ID is no longer approved. Contact a System Manager.")
    if not destination_allowed(s, data, mapping.user, s.effective_caller_id):
        if data["country_code"] == "IN":
            frappe.throw(
                "Only the designated test agent and Indian test number are allowed."
            )
        frappe.throw("Twilio is unavailable for this country")
    if safety.get_blocked_reason(data["e164"], doc.doctype, doc.name):
        frappe.throw("Calling is blocked for this contact")
    safety.assert_call_allowed(
        customer_number=data["e164"],
        reference_doctype=doc.doctype,
        reference_name=doc.name,
        user=mapping.user,
        mapping=mapping.as_dict(),
    )
    return s


def check_limits(s, doc, user):
    # Starts for the same user already hold the mapping lock. Serialize across users on the reference.
    frappe.db.get_value(doc.doctype, doc.name, "name", for_update=True)
    for key, clause, values in (
        (
            "max_call_attempts_per_reference_per_day",
            "reference_doctype=%s and reference_name=%s",
            [doc.doctype, doc.name],
        ),
        ("max_calls_per_user_per_day", "user=%s", [user]),
    ):
        limit = cint(s.get(key))
        if (
            limit
            and len(
                frappe.db.sql(
                    "select name from `tabTwilio Hub Call Log` where start_time >= %s and "
                    + clause
                    + " limit %s for update",
                    [today(), *values, limit],
                )
            )
            >= limit
        ):
            frappe.throw("Twilio daily call limit reached")
