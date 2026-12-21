import re

import phonenumbers as pn
from phonenumbers import geocoder


def classify(raw):
    value = str(raw or "").strip()
    if not re.fullmatch(r"\+?[0-9(). \-]+", value):
        return None
    value = re.sub(r"[(). \-]", "", value)
    if value.startswith("00"):
        value = "+" + value[2:]
    if not value.startswith("+") and not re.fullmatch(r"0?\d{10}|91\d{10}", value):
        return None
    try:
        number = pn.parse(value, "IN")
    except pn.NumberParseException:
        return None
    region = pn.region_code_for_number(number)
    if not pn.is_valid_number(number) or not region or region == "001":
        return None
    return dict(
        e164=pn.format_number(number, pn.PhoneNumberFormat.E164),
        country_code=region,
        classification="domestic" if region == "IN" else "international",
        country=geocoder.country_name_for_number(number, "en") or region,
    )
