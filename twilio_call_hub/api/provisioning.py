import frappe

from twilio_call_hub.services.features import SETTINGS
from twilio_call_hub.services.provider import client, config, endpoint, validate


def label():
    return "Twilio Call Hub / " + frappe.local.site


def ownership(app, s):
    if app.friendly_name != label() or app.voice_url != endpoint(s, "outbound"):
        frappe.throw(
            "Unknown or shared TwiML Application. Configure a dedicated Hub application."
        )


@frappe.whitelist(methods=["POST"])
def sync_twilio_configuration(confirm_url, confirm_account, confirm_application):
    frappe.only_for("System Manager")
    with frappe.cache().lock("twilio-hub-provision", timeout=120, blocking_timeout=2):
        doc = frappe.get_single(SETTINGS)
        s = config(doc)
        validate(s, provision=True)
        url = endpoint(s, "outbound")
        if (confirm_url, confirm_account, confirm_application) != (
            url,
            s.account_sid,
            s.twiml_application_sid or "Create dedicated application",
        ):
            frappe.throw("Preview configuration again")
        api = client(s)
        try:
            if s.twiml_application_sid:
                app = api.applications(s.twiml_application_sid)
                ownership(app.fetch(), s)
                result = app.update(voice_url=url, voice_method="POST")
            else:
                matches = api.applications.list(friendly_name=label(), limit=2)
                if len(matches) > 1:
                    frappe.throw("Ambiguous Hub application")
                if matches:
                    result = matches[0]
                    ownership(result, s)
                    if result.voice_method != "POST":
                        result = api.applications(result.sid).update(
                            voice_url=url, voice_method="POST"
                        )
                else:
                    result = api.applications.create(
                        friendly_name=label(), voice_url=url, voice_method="POST"
                    )
                doc.twiml_application_sid = result.sid
                doc.save()
                frappe.db.commit()
        except frappe.ValidationError:
            raise
        except Exception:
            frappe.throw(
                "Could not provision Twilio. Verify the account and application before retrying."
            )
        return result.sid
