(() => {
  const field = "custom_twilio_caller_id";
  const admin = () => frappe.user.has_role("System Manager");

  function nativeFields(frm) {
    const doc = frm.doc;
    const external = !!doc.external_calls_only;
    // Keep conflicting values available to clear during a provider change.
    frm.toggle_display("agent_mobile", !external || !!doc.agent_mobile);
    frm.toggle_display("caller_id", !external || !!doc.caller_id);
    frm.toggle_display("agent_call_device", !external);
    frm.toggle_display(
      "browser_softphone_enabled",
      !external || !!doc.browser_softphone_enabled
    );
    for (const suffix of ["username", "password", "endpoint_uri"]) {
      frm.toggle_display("browser_softphone_" + suffix, !external);
    }
    frm.toggle_display("browser_call_recovery_enabled", !external);
    if (external && doc.browser_softphone_enabled)
      frm.toggle_display("browser_softphone_section", true);
  }

  async function providerChanged(frm) {
    const doc = frm.doc;
    // The default Mobile Bridge device can hide a checked softphone field.
    // Only adjust the unsaved draft. Never clear existing Vobiz credentials.
    if (frm.is_new()) {
      if (doc.external_calls_only && doc.browser_softphone_enabled) {
        frm.hubSoftphoneDraft = doc;
        await frm.set_value("browser_softphone_enabled", 0);
      } else if (!doc.external_calls_only && frm.hubSoftphoneDraft === doc) {
        frm.hubSoftphoneDraft = null;
        await frm.set_value("browser_softphone_enabled", 1);
      }
    }
    nativeFields(frm);
  }

  function render(frm) {
    const control = frm.fields_dict[field];
    if (!control) return;
    const visible = admin() && !!frm.doc.custom_allow_twilio;
    const cfg = frm.hubOptions;
    const selected = frm.doc[field] || "";
    const invalid = cfg && selected && !cfg.approved.includes(selected);
    const options = [
      { value: "", label: __("Use Hub Default") },
      ...(cfg?.approved || []),
    ];
    if (selected && (!cfg || invalid))
      options.push({
        value: selected,
        label: __("Saved number unavailable"),
        disabled: true,
      });
    frm.set_df_property(field, "options", options);
    frm.set_df_property(field, "read_only", !visible || !cfg);
    frm.toggle_display(field, visible);
    if (!visible) return;

    const box = control.$wrapper;
    if (!box.find(".hub-mapping-title").length) {
      box.css({
        marginBlock: "20px",
        padding: "16px clamp(12px, 2vw, 20px)",
        border: "1px solid var(--border-color)",
        borderRadius: "8px",
      });
      $("<div class='hub-mapping-title font-weight-bold mb-3'>")
        .text(__("Twilio Calling Configuration"))
        .prependTo(box);
    }
    box.find(".hub-mapping-summary").remove();
    box.find(".form-group").css("margin-bottom", 0);
    const summary = $("<div class='hub-mapping-summary small'>")
      .css({
        display: "grid",
        rowGap: "10px",
        marginTop: "16px",
        paddingTop: "14px",
        borderTop: "1px solid var(--border-color)",
      })
      .appendTo(box);
    if (!cfg) {
      summary.text(
        frm.hubLoadError
          ? __("Could not load approved caller IDs. Refresh to retry.")
          : __("Loading approved caller IDs...")
      );
      return;
    }
    function line(label, value, warning = false) {
      const row = $("<div class='d-flex justify-content-between flex-wrap'>")
        .css({ gap: "4px 16px", overflowWrap: "anywhere" })
        .appendTo(summary);
      $("<span class='text-muted'>").text(__(label)).appendTo(row);
      $("<strong>")
        .text(value)
        .toggleClass("text-danger", !!warning)
        .appendTo(row);
    }
    line(
      "Effective Caller ID",
      invalid
        ? __("No longer approved")
        : selected || cfg.default || __("Unconfigured"),
      invalid
    );
    line("Calling Device", __("Browser Audio"));
    line("Hub Switches", cfg.enabled ? __("Enabled") : __("Disabled"));
    if (invalid || !cfg.default)
      $("<div class='text-danger mt-2'>")
        .text(
          invalid
            ? __(
                "Calling blocked. Select an approved number or use the Hub default."
              )
            : __(
                "Calling blocked. Configure an approved default in Twilio Hub Settings."
              )
        )
        .appendTo(summary);
  }

  async function load(frm) {
    const request = (frm.hubRequest = (frm.hubRequest || 0) + 1);
    frm.hubOptions = null;
    frm.hubLoadError = false;
    render(frm);
    if (!admin() || !frm.doc.custom_allow_twilio) return;
    try {
      const cfg = await frappe.xcall(
        "twilio_call_hub.api.readiness.mapping_options"
      );
      if (request !== frm.hubRequest) return;
      frm.hubOptions = cfg;
    } catch {
      if (request !== frm.hubRequest) return;
      frm.hubLoadError = true;
    }
    render(frm);
  }

  frappe.ui.form.on("Vobiz User Mapping", {
    refresh(frm) {
      frm.set_df_property("custom_allow_twilio", "read_only", !admin());
      if (admin())
        frm.add_custom_button(__("Twilio Hub Settings"), () =>
          frappe.set_route("Form", "Twilio Hub Settings")
        );
      nativeFields(frm);
      return load(frm);
    },
    external_calls_only: providerChanged,
    validate(frm) {
      if (frm.is_new() && frm.doc.external_calls_only)
        return providerChanged(frm);
    },
    custom_allow_twilio: load,
    custom_twilio_caller_id: render,
  });
})();
