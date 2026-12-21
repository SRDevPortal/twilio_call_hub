import frappe

from twilio_call_hub.api.provisioning import ownership
from twilio_call_hub.services.features import MAPPING
from twilio_call_hub.services.provider import (
    callers,
    client,
    config,
    endpoint,
    validate,
)


@frappe.whitelist()
def check(mode="local"):
    frappe.only_for("System Manager")
    s = config()
    if mode not in ("preview", "credentials", "numbers", "local"):
        frappe.throw("Unknown readiness check")
    required = ["account_sid", "auth_token", "webhook_base_url"]
    if mode == "local":
        required.extend(
            [
                "api_key_sid",
                "api_key_secret",
                "twiml_application_sid",
                "caller_ids",
                "default_caller_id",
                "allowed_countries",
            ]
        )
    elif mode == "numbers":
        required.append("caller_ids")
    missing = [field for field in required if not s.get(field)]
    if missing:
        frappe.throw("Missing Twilio settings — " + ", ".join(missing))
    validate(s, provision=mode in ("preview", "credentials", "numbers"))
    result = dict(
        account=s.account_sid,
        application=s.twiml_application_sid or "Create dedicated application",
        url=endpoint(s, "outbound"),
        agents=frappe.db.count(MAPPING, {"enabled": 1, "custom_allow_twilio": 1}),
        provider_enabled=s.enabled,
        console_enabled=s.enable_vobiz_console,
        countries=sorted(s.routes),
    )
    if mode == "preview":
        return result
    try:
        api = client(s)
        api.api.accounts(s.account_sid).fetch()
        if mode in ("numbers", "local"):
            result["unverified"] = [
                n
                for n in callers(s.caller_ids)
                if not api.incoming_phone_numbers.list(phone_number=n, limit=1)
                and not api.outgoing_caller_ids.list(phone_number=n, limit=1)
            ]
        if mode == "local":
            app = api.applications(s.twiml_application_sid).fetch()
            ownership(app, s)
            result["post_method"] = app.voice_method == "POST"
            result["pilot_checks"] = {
                "both_switches_on": bool(s.enabled and s.enable_vobiz_console),
                "agent_opted_in": bool(result["agents"]),
                "daily_limits_configured": bool(
                    s.max_call_attempts_per_reference_per_day
                    and s.max_calls_per_user_per_day
                ),
                "default_caller_verified": s.default_caller_id
                not in result["unverified"],
                "outbound_post": result["post_method"],
            }
    except frappe.ValidationError:
        raise
    except Exception:
        frappe.throw(
            "Twilio verification failed. Check credentials and the dedicated application."
        )
    return result


@frappe.whitelist()
def mapping_options():
    """Return the minimal configuration for the mapping form, even when calling is off."""
    frappe.only_for("System Manager")
    settings = frappe.get_single("Twilio Hub Settings")
    approved = callers(settings.caller_ids)
    defaults = callers(settings.default_caller_id or frappe.conf.get("twilio_default_caller_id"))
    return {
        "approved": approved,
        "default": defaults[0] if len(defaults) == 1 and defaults[0] in approved else "",
        "enabled": bool(settings.enabled and settings.enable_vobiz_console),
    }
