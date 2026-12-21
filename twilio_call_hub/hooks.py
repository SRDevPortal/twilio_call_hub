app_name = "twilio_call_hub"
app_title = "Twilio Call Hub"
app_publisher = "SRIAAS"
app_description = "Outbound Twilio calls in Vobiz"
app_email = "webdevelopersriaas@gmail.com"
app_license = "MIT"

before_install = "twilio_call_hub.install.check"
after_install = "twilio_call_hub.install.setup"
after_migrate = "twilio_call_hub.install.setup"
before_uninstall = "twilio_call_hub.install.check_removal"
boot_session = "twilio_call_hub.services.features.boot"
page_js = {"vobiz-agent-console": "public/js/console_extension.js"}
doctype_js = {"Vobiz User Mapping": "public/js/user_mapping.js"}
doc_events = {
    "Vobiz User Mapping": {
        "validate": "twilio_call_hub.install.guard_mapping",
        "on_update": "twilio_call_hub.install.mapping_changed",
        "on_trash": "twilio_call_hub.install.mapping_changed",
    },
    "Vobiz Call Log": {
        "validate": "twilio_call_hub.install.guard_link",
        "on_update": "twilio_call_hub.services.mirror.on_update",
    },
}
vobiz_provider_labels = {"twilio_call_hub": "Twilio"}
vobiz_external_providers = {"twilio_call_hub": "twilio_call_hub.api.call.dispatch"}
scheduler_events = {
    "cron": {
        "* * * * *": ["twilio_call_hub.jobs.reconcile"],
        "*/5 * * * *": ["twilio_call_hub.jobs.repair"],
    }
}
app_include_js = ["/assets/twilio_call_hub/js/console_cache.js?v=4.10"]

override_whitelisted_methods = {
    "vobiz_click_to_call.api.console.get_reference_context":
        "twilio_call_hub.api.capability.workdesk_context",
}
