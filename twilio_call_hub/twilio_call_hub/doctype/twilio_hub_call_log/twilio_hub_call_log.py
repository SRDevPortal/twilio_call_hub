import frappe
from frappe.model.document import Document


class TwilioHubCallLog(Document):
    pass


def on_doctype_update():
    for fields in (
        ["user", "start_time"],
        ["reference_doctype", "reference_name", "start_time"],
        ["sync_status", "next_retry", "creation"],
        ["sync_status", "end_time"],
    ):
        frappe.db.add_index("Twilio Hub Call Log", fields)
