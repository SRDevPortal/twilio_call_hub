frappe.ui.form.on("Twilio Hub Settings", {
  enable_call_recording(frm) {
    if (!frm.doc.enable_call_recording) frm.set_value("enable_ai_processing", 0);
  },
  refresh(frm) {
    const check = (mode) =>
      frappe.xcall("twilio_call_hub.api.readiness.check", { mode });
    for (const [label, mode] of [
      ["Check Configuration", "local"],
      ["Test Credentials", "credentials"],
      ["Verify Caller IDs", "numbers"],
    ]) {
      frm.add_custom_button(__(label), async () => {
        if (frm.is_dirty())
          return frappe.msgprint(__("Save your settings first"));
        const result = await check(mode);
        const unverified = result.unverified || [];
        const rows = [[__("Twilio account access"), __("Verified")]];
        if (mode !== "credentials") {
          rows.push([
            __("Unverified caller IDs"),
            unverified.join(", ") || __("None"),
          ]);
        }
        const checks = result.pilot_checks || {};
        if (mode === "local") {
          rows.push(
            [__("Outbound URL"), result.url],
            [__("Allowed countries"), result.countries.join(", ")],
            [__("Enabled agents with Twilio access"), result.agents]
          );
          for (const [key, name] of [
            ["both_switches_on", "Both calling switches enabled"],
            ["agent_opted_in", "Agent opted in"],
            ["daily_limits_configured", "Daily limits configured"],
            ["default_caller_verified", "Default caller ID verified"],
            ["outbound_post", "Outbound webhook uses POST"],
          ]) {
            rows.push([__(name), checks[key] ? __("Yes") : __("No")]);
          }
        }
        const warning =
          unverified.length || Object.values(checks).includes(false);
        frappe.msgprint({
          title: __(label),
          indicator: warning ? "orange" : "green",
          clear: true,
          as_table: true,
          message: rows.map((row) =>
            row.map((value) => frappe.utils.escape_html(String(value)))
          ),
        });
      });
    }
    frm.add_custom_button(__("Sync Twilio Configuration"), async () => {
      if (frm.is_dirty())
        return frappe.msgprint(__("Save your settings first"));
      const preview = await check("preview");
      frappe.confirm(
        frappe.utils.escape_html(JSON.stringify(preview)),
        async () => {
          await frappe.xcall(
            "twilio_call_hub.api.provisioning.sync_twilio_configuration",
            {
              confirm_url: preview.url,
              confirm_account: preview.account,
              confirm_application: preview.application,
            }
          );
          frm.reload_doc();
        }
      );
    });
    frm.add_custom_button(__("View Call Logs"), () =>
      frappe.set_route("List", "Twilio Hub Call Log")
    );
    frm.add_custom_button(__("Review Unresolved Calls"), () =>
      frappe.set_route("List", "Twilio Hub Call Log", { sync_status: "Review" })
    );
    frm.add_custom_button(__("Retry Failed Sync"), () =>
      frappe
        .xcall("twilio_call_hub.jobs.retry_failed")
        .then(() => frappe.show_alert(__("Retry scheduled")))
    );
  },
});
