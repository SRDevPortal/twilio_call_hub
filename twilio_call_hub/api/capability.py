import frappe
from vobiz_click_to_call.number_privacy import phone_choice

from twilio_call_hub.services.authorization import (
    agent,
    choices,
    policy,
    reference,
    resolve,
)
from twilio_call_hub.services.features import has_agent_access, is_twilio_enabled
from twilio_call_hub.services.numbers import classify


def badge(data):
    if not data:
        return dict(classification="invalid", country="", country_code="")
    return {key: data[key] for key in ("classification", "country", "country_code")}


@frappe.whitelist()
def get_capability(reference_doctype, reference_name, selection=None):
    if not is_twilio_enabled() or not has_agent_access():
        return {"enabled": False, "twilio_enabled": False}
    doc = reference(reference_doctype, reference_name)
    result = dict(enabled=True, twilio_enabled=False, **badge(None))
    try:
        _, raw = resolve(doc, selection)
        data = classify(raw)
        result.update(badge(data))
        settings = policy(data, doc, agent())
        result.update(
            twilio_enabled=True,
            masked_number="********" + data["e164"][-4:],
            recording_enabled=bool(frappe.utils.cint(settings.get("enable_call_recording"))),
            test_call=data["country_code"] == "IN",
            selection=phone_choice(doc.doctype, doc.name, raw),
        )
    except (frappe.ValidationError, frappe.PermissionError) as exc:
        result["disabled_reason"] = str(exc) or "Twilio unavailable"
        frappe.clear_last_message()
    return result


@frappe.whitelist()
def get_queue_classifications(references):
    if not is_twilio_enabled() or not has_agent_access():
        return []
    result = []
    for item in frappe.parse_json(references)[:100]:
        try:
            doc = reference(item["doctype"], item["name"])
            options = choices(doc)
            result.append(badge(classify(options[0][1]) if options else None))
        except (frappe.PermissionError, frappe.DoesNotExistError):
            result.append(None)
    return result


@frappe.whitelist()
def workdesk_context(reference_doctype, reference_name, lite=0):
    """Return the first phone's availability with the lightweight workdesk response."""
    from vobiz_click_to_call.api.console import get_reference_context

    context = get_reference_context(reference_doctype, reference_name, lite=lite)
    phones = context.get("phone_choices") or []
    if reference_doctype != "CRM Lead" or not frappe.utils.cint(lite) or not phones:
        return context
    selection = phones[0].get("fieldname")
    if not selection:
        return context
    try:
        data = get_capability(reference_doctype, reference_name, selection)
        if data.get("enabled"):
            phones[0]["hub_initial"] = dict(reference=reference_name, data=data)
    except frappe.PermissionError:
        frappe.clear_last_message()
    except Exception:
        # A provider outage must not block opening the CRM record.
        frappe.logger().warning("Twilio initial capability unavailable")
    return context
