const { chromium } = require("playwright");
const assert = require("node:assert/strict");
const path = require("node:path");
(async () => {
  const browser = await chromium.launch({ executablePath: process.env.CHROME });
  try {
    const page = await browser.newPage();
    const cssDir = "sites/assets/frappe/dist/css";
    const desk = require("node:fs")
      .readdirSync(cssDir)
      .find((name) => /^desk[.]bundle[.].+[.]css$/.test(name));
    await page.addStyleTag({ path: path.join(cssDir, desk) });
    await page.addScriptTag({
      path: "apps/frappe/node_modules/jquery/dist/jquery.min.js",
    });
    await page.evaluate(() => {
      window.__ = (s) => s;
      window.is_null = (v) => v == null || v === "";
      window.cstr = (v) => String(v ?? "");
      window.admin = true;
      window.requests = 0;
      window.config = {
        approved: ["+14155552672", "+14155552673"],
        default: "+14155552672",
        enabled: true,
      };
      window.frappe = {
        user: { has_role: () => admin },
        ui: {
          form: {
            ControlData: class {},
            on: (dt, events) => (window.events = events),
          },
        },
        xcall: async () => {
          requests++;
          return config;
        },
      };
    });
    await page.addScriptTag({
      path: "apps/frappe/frappe/public/js/frappe/form/controls/select.js",
    });
    await page.addScriptTag({
      path: path.join(__dirname, "../public/js/user_mapping.js"),
    });
    await page.evaluate(async () => {
      const key = "custom_twilio_caller_id";
      const box = $("<div><select></select></div>").appendTo("body");
      box.css("max-width", "750px");
      box.after(
        "<div id='next-field'>Disable Vobiz Calls for This Agent</div>"
      );
      const select = box.find("select");
      window.visible = {};
      window.frm = {
        doc: { custom_allow_twilio: 0, external_calls_only: 0 },
        fields_dict: { [key]: { $wrapper: box } },
        toggle_display(field, show) {
          visible[field] = show;
          if (field === key) box.toggle(show);
        },
        set_df_property(field, prop, val) {
          if (field !== key) return;
          if (prop === "options") {
            select.empty().add_options(val);
            select.val(this.doc[key] || "");
          }
          if (prop === "read_only") select.prop("disabled", !!val);
        },
        is_new() {
          return !!this.doc.__islocal;
        },
        async set_value(field, value) {
          this.doc[field] = value;
        },
        add_custom_button() {},
      };
      select.on("change", () => {
        frm.doc[key] = select.val();
        events[key](frm);
      });
      await events.refresh(frm);
    });
    assert.equal(await page.evaluate(() => requests), 0);
    assert(
      await page.evaluate(
        () =>
          visible.agent_mobile &&
          visible.caller_id &&
          visible.agent_call_device &&
          !visible.custom_twilio_caller_id
      )
    );
    await page.evaluate(async () => {
      Object.assign(frm.doc, {
        external_calls_only: 1,
        custom_allow_twilio: 1,
      });
      await events.refresh(frm);
    });
    assert(
      await page.evaluate(
        () =>
          !visible.agent_mobile &&
          !visible.caller_id &&
          !visible.agent_call_device &&
          !visible.browser_softphone_enabled
      )
    );
    assert.equal(
      await page.locator("option:checked").innerText(),
      "Use Hub Default"
    );
    for (const width of [1440, 320]) {
      await page.setViewportSize({ width, height: 800 });
      const spacing = await page.evaluate(() => {
        const panel = frm.fields_dict.custom_twilio_caller_id.$wrapper[0];
        const rows = panel.querySelectorAll(".hub-mapping-summary > div");
        return {
          below:
            document.querySelector("#next-field").getBoundingClientRect().top -
            panel.getBoundingClientRect().bottom,
          between:
            rows[1].getBoundingClientRect().top -
            rows[0].getBoundingClientRect().bottom,
          overflow: panel.scrollWidth > panel.clientWidth,
        };
      });
      assert(spacing.below >= 20 && spacing.between >= 10 && !spacing.overflow);
      console.log(width, spacing);
    }
    const summary = page.locator(".hub-mapping-summary");
    assert.match(await summary.innerText(), /14155552672/);
    await page.selectOption("select", "+14155552673");
    assert.match(await summary.innerText(), /14155552673/);
    await page.evaluate(() => {
      frm.doc.external_calls_only = 0;
      return events.external_calls_only(frm);
    });
    assert(
      await page.evaluate(
        () => visible.agent_call_device && visible.custom_twilio_caller_id
      )
    );
    await page.evaluate(async () => {
      config.approved.pop();
      await events.refresh(frm);
    });
    assert.match(await summary.innerText(), /No longer approved/);
    await page.selectOption("select", { label: "Use Hub Default" });
    assert.equal(
      await page.evaluate(() => frm.doc.custom_twilio_caller_id),
      ""
    );
    const states = await page.evaluate(async () => {
      const doc = frm.doc;
      Object.assign(doc, {
        __islocal: 1,
        browser_softphone_enabled: 1,
        external_calls_only: 1,
      });
      await events.external_calls_only(frm);
      const off = doc.browser_softphone_enabled;
      doc.external_calls_only = 0;
      await events.external_calls_only(frm);
      const restored = doc.browser_softphone_enabled;
      doc.external_calls_only = 1;
      await events.validate(frm);
      const beforeSave = doc.browser_softphone_enabled;
      Object.assign(doc, {
        __islocal: 0,
        browser_softphone_enabled: 1,
        agent_mobile: "saved",
      });
      await events.external_calls_only(frm);
      return [
        off,
        restored,
        beforeSave,
        doc.browser_softphone_enabled,
        doc.agent_mobile,
        visible.browser_softphone_section,
      ];
    });
    assert.deepEqual(states, [0, 1, 0, 1, "saved", true]);
    await page.evaluate(async () => {
      admin = false;
      await events.refresh(frm);
    });
    assert.equal(await page.locator("select").isVisible(), false);
    console.log(
      "Mapping checks passed for native, external, dual, revoked, default and non-manager states"
    );
  } finally {
    await browser.close();
  }
})().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
