import frappe
from frappe.model.document import Document
from frappe.utils import cint

from twilio_call_hub.services.numbers import classify
from twilio_call_hub.services.provider import callers, config, validate


class TwilioHubSettings(Document):
    def validate(self):
        self.default_call_flow = "Agent First"
        if not cint(self.enable_call_recording):
            self.enable_ai_processing = 0
        old = self.get_doc_before_save()
        if old and (
            (old.enabled and not self.enabled)
            or (old.enable_vobiz_console and not self.enable_vobiz_console)
        ):
            return
        if cint(self.enable_ai_processing) and self.enabled and self.enable_vobiz_console:
            from twilio_call_hub.services.media import ai_key
            if not ai_key():
                frappe.throw("Enable transcript scoring and configure the OpenAI API key in Vobiz AI Settings first.")
        if cint(self.enable_test_mode):
            test = classify(self.test_destination_number)
            if not test or test["country_code"] != "IN":
                frappe.throw("Enter one valid Indian test number with +91.")
            self.test_destination_number = test["e164"]
            if (
                not self.test_agent
                or not frappe.db.get_value("User", self.test_agent, "enabled")
                or not frappe.db.exists(
                    "Vobiz User Mapping",
                    {"user": self.test_agent, "enabled": 1, "custom_allow_twilio": 1},
                )
            ):
                frappe.throw("Select an enabled agent with Twilio calling permission.")
            caller = classify(config(self).default_caller_id)
            if not caller or caller["country_code"] == "IN":
                frappe.throw("India test calls require a non-Indian default caller ID.")
        if self.enabled and self.enable_vobiz_console:
            self.caller_ids = "\n".join(callers(self.caller_ids))
            for key in (
                "agent_ring_timeout",
                "max_call_duration",
                "http_timeout",
                "cdr_sync_lookback_days",
            ):
                if cint(self.get(key)) <= 0:
                    frappe.throw("Positive value required for " + key)
            for key in (
                "max_call_attempts_per_reference_per_day",
                "max_calls_per_user_per_day",
            ):
                if cint(self.get(key)) < 0:
                    frappe.throw("Negative call limit")
            validate(config(self))

    def on_update(self):
        if not (self.enabled and self.enable_vobiz_console):
            # Expire unused intents even when a switch is immediately re-enabled.
            frappe.db.sql(
                """update `tabTwilio Hub Call Log` set expires_at=%s
                where consumed_at is null and sync_status='Active'""",
                frappe.utils.now_datetime(),
            )
        elif any(
            self.has_value_changed(field)
            for field in ("enable_test_mode", "test_agent", "test_destination_number")
        ):
            frappe.db.sql(
                """update `tabTwilio Hub Call Log` set expires_at=%s
                where country='IN' and consumed_at is null and sync_status='Active'""",
                frappe.utils.now_datetime(),
            )
        frappe.publish_realtime("twilio_hub_changed", after_commit=True)
