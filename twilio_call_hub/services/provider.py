import ipaddress
import re
from urllib.parse import urlsplit

import frappe
import phonenumbers
from frappe.utils import cint
from twilio.http.http_client import TwilioHttpClient
from twilio.rest import Client

from .features import SETTINGS
from .numbers import classify


def config(doc=None):
    doc = doc or frappe.get_single(SETTINGS)
    s = frappe._dict(doc.as_dict())
    for key in (
        "account_sid",
        "auth_token",
        "api_key_sid",
        "api_key_secret",
        "twiml_application_sid",
        "webhook_base_url",
        "default_caller_id",
        "default_country_code",
    ):
        value = (
            doc.get_password(key, raise_exception=False)
            if key in ("auth_token", "api_key_secret")
            else s.get(key)
        )
        s[key] = str(value or frappe.conf.get("twilio_" + key) or "").strip()
    s.webhook_base_url = s.webhook_base_url.rstrip("/")
    s.routes = set(re.findall(r"[^,\s]+", (s.allowed_countries or "").upper()))
    return s


def check_url(url):
    u = urlsplit(url)
    host = (u.hostname or "").rstrip(".")
    if (
        u.scheme != "https"
        or "." not in host
        or host.endswith((".localhost", ".local", ".internal"))
        or u.username is not None
        or u.query
        or u.fragment
        or u.path
    ):
        frappe.throw("Use a public HTTPS origin for Twilio callbacks")
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return
    if not ip.is_global:
        frappe.throw("Private webhook address")


def callers(raw):
    result = []
    for item in re.split("[,\n]", raw or ""):
        if not item.strip():
            continue
        data = classify(item)
        if not data:
            frappe.throw("Invalid caller ID")
        if data["e164"] not in result:
            result.append(data["e164"])
    return result


def validate(s, provision=False):
    check_url(s.webhook_base_url)
    keys = (
        {"account_sid": "AC"}
        if provision
        else {"account_sid": "AC", "api_key_sid": "SK", "twiml_application_sid": "AP"}
    )
    for field, prefix in keys.items():
        if not re.fullmatch(prefix + "[a-fA-F0-9]{32}", s[field]):
            frappe.throw("Invalid " + field)
    if not s.auth_token or not (provision or s.api_key_secret):
        frappe.throw("Missing Twilio credentials")
    if frappe.db.exists("DocType", "CRM Twilio Settings") and cint(
        frappe.db.get_single_value("CRM Twilio Settings", "enabled")
    ):
        frappe.throw("CRM Twilio is already enabled")
    if not provision:
        ids = callers(s.default_caller_id)
        if len(ids) != 1 or ids[0] not in callers(s.caller_ids):
            frappe.throw("Select an approved default Twilio caller ID")
        s.default_caller_id = ids[0]
        if not s.routes or any(
            c not in phonenumbers.SUPPORTED_REGIONS or c == "IN" for c in s.routes
        ):
            frappe.throw("Configure approved international destinations")


def client(s):
    return Client(
        s.account_sid,
        s.auth_token,
        http_client=TwilioHttpClient(timeout=cint(s.http_timeout) or 20),
    )


def endpoint(s, method):
    return s.webhook_base_url + "/api/method/twilio_call_hub.api.twiml." + method
