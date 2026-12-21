import frappe
from twilio.jwt.access_token import AccessToken
from twilio.jwt.access_token.grants import VoiceGrant

from twilio_call_hub.services.authorization import agent, identity
from twilio_call_hub.services.features import require_enabled
from twilio_call_hub.services.provider import config, validate


@frappe.whitelist(methods=["POST"])
def get_token():
    require_enabled()
    mapping = agent()
    s = config()
    validate(s)
    token = AccessToken(
        s.account_sid,
        s.api_key_sid,
        s.api_key_secret,
        identity=identity(mapping.user),
        ttl=300,
    )
    token.add_grant(
        VoiceGrant(
            outgoing_application_sid=s.twiml_application_sid, incoming_allow=False
        )
    )
    jwt = token.to_jwt()
    return dict(token=jwt.decode() if isinstance(jwt, bytes) else jwt, ttl=300)
