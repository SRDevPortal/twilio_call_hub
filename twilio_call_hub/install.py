import frappe
from frappe.utils import cint


def check():
    # A newly registered bench app may be missing from Frappe’s cached module map.
    frappe.local.app_modules["twilio_call_hub"] = ["twilio_call_hub"]
    frappe.local.module_app["twilio_call_hub"] = "twilio_call_hub"
    for app in ("vobiz_ai", "vobiz_click_to_call", "vobiz_system_call"):
        if app not in frappe.get_installed_apps():
            frappe.throw(f"Install {app} first")


def setup():
    from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

    fields = {
        "Vobiz User Mapping": [
            dict(
                fieldname="custom_allow_twilio",
                label="Allow This Agent to Call with Twilio",
                description="Allows Twilio calls when both Hub switches are enabled. To use Twilio only, also select Disable Vobiz Calls for This Agent.",
                fieldtype="Check",
                default="0",
                insert_after="enabled",
            ),
            dict(
                fieldname="custom_twilio_caller_id",
                label="Twilio Caller ID",
                fieldtype="Select",
                insert_after="custom_allow_twilio",
                hidden=1,
                no_copy=1,
                print_hide=1,
            ),
        ],
        "Vobiz Call Log": [
            dict(
                fieldname="custom_twilio_hub_call_log",
                label="Twilio Hub Call Log",
                fieldtype="Link",
                options="Twilio Hub Call Log",
                read_only=1,
                no_copy=1,
                print_hide=1,
                insert_after="source_app",
            )
        ],
    }
    for dt, definitions in fields.items():
        meta = frappe.get_meta(dt)
        for field in definitions:
            old = meta.get_field(field["fieldname"])
            if old and (
                old.fieldtype != field["fieldtype"] or (old.options or None) != field.get("options")
            ):
                frappe.throw("Incompatible field " + field["fieldname"])
    create_custom_fields(fields, update=True)


def mapping_changed(doc, method=None):
    previous = doc.get_doc_before_save()
    if not (cint(doc.get("custom_allow_twilio")) or (previous and cint(previous.get("custom_allow_twilio")))):
        return
    if method != "on_trash" and previous and not any(
        doc.has_value_changed(field) for field in ("user", "enabled", "custom_allow_twilio", "custom_twilio_caller_id")
    ):
        return
    for user in {doc.user, previous and previous.user}:
        if user:
            frappe.publish_realtime("twilio_hub_changed", user=user, after_commit=True)


def guard_mapping(doc, method=None):
    if doc.has_value_changed("custom_allow_twilio") and (
        not doc.is_new() or cint(doc.custom_allow_twilio)
    ):
        frappe.only_for("System Manager")
    previous = doc.get_doc_before_save()
    selected = doc.get("custom_twilio_caller_id") or ""
    changed = selected != ((previous and previous.get("custom_twilio_caller_id")) or "")
    if changed:
        frappe.only_for("System Manager")
    if selected and (changed or (doc.custom_allow_twilio and doc.has_value_changed("custom_allow_twilio"))):
        from twilio_call_hub.services.provider import callers

        if selected not in callers(frappe.db.get_single_value("Twilio Hub Settings", "caller_ids")):
            frappe.throw("Select an approved Twilio Caller ID or use the Hub default.")


def guard_link(doc, method=None):
    old = doc.get_doc_before_save()
    if (
        doc.get("source_app") != "twilio_call_hub"
        and not doc.get("custom_twilio_hub_call_log")
        and (not old or old.source_app != "twilio_call_hub")
    ):
        return
    if doc.is_new():
        if not doc.flags.hub_insert:
            raise frappe.PermissionError
    elif old and (
        old.source_app != doc.source_app
        or old.call_key != doc.call_key
        or old.user != doc.user
        or old.reference_doctype != doc.reference_doctype
        or old.reference_name != doc.reference_name
        or old.status != doc.status
        or old.custom_twilio_hub_call_log != doc.custom_twilio_hub_call_log
    ):
        raise frappe.PermissionError


def check_removal():
    if frappe.db.exists("Twilio Hub Call Log", {"sync_status": ["!=", "Done"]}):
        frappe.throw("Reconcile outstanding Twilio calls before removal.")
