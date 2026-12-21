// Run from the bench root. Use the installed Frappe message renderer, without network calls.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const { chromium } = require("playwright");
(async () => {
  const browser = await chromium.launch({
    executablePath: process.env.CHROME,
    headless: true,
  });
  try {
    const page = await browser.newPage();
    await page.addScriptTag({
      path: "apps/frappe/node_modules/jquery/dist/jquery.min.js",
    });
    await page.evaluate(() => {
      window.__ = (s) => s;
      window.actions = {};
      window.dirty = false;
      window.frappe = {
        messages: {},
        provide() {},
        ui: {
          form: {
            on(dt, handlers) {
              handlers.refresh({
                add_custom_button(label, action) {
                  actions[label] = action;
                },
                is_dirty() {
                  return dirty;
                },
              });
            },
          },
        },
        msg_dialog: {
          wrapper: document.body,
          $wrapper: $("body"),
          msg_area: $("<div>").appendTo("body"),
          indicator: $("<span>"),
          set_title(title) {
            document.title = title;
          },
          show() {},
        },
        utils: {
          escape_html: (s) =>
            $("<div>").text(s).html().replaceAll('"', "&quot;"),
          replace_newlines: (s) => s,
        },
        async xcall(method, { mode }) {
          if (method !== "twilio_call_hub.api.readiness.check")
            throw Error("Unexpected RPC");
          if (mode === "numbers") return { unverified: ["<img src=x>"] };
          if (mode === "local")
            return {
              url: "https://example.org",
              countries: ["US"],
              agents: 0,
              pilot_checks: { both_switches_on: false },
            };
          if (mode === "credentials")
            return { account: "AC-test", application: "AP-test" };
          throw Error(mode);
        },
      };
    });
    const js = fs.readFileSync(
      "apps/frappe/frappe/public/js/frappe/ui/messages.js",
      "utf8"
    );
    await page.addScriptTag({
      content: js.slice(
        js.indexOf("frappe.msgprint = function"),
        js.indexOf("window.msgprint =")
      ),
    });
    await page.addScriptTag({
      path:
        __dirname +
        "/../twilio_call_hub/doctype/twilio_hub_settings/twilio_hub_settings.js",
    });
    for (const [label, text, color] of [
      ["Test Credentials", "Verified", "green"],
      ["Verify Caller IDs", "<img src=x>", "orange"],
      ["Check Configuration", "Both calling switches enabled", "orange"],
    ]) {
      await page.evaluate((label) => actions[label]().then(() => true), label);
      assert.equal(await page.title(), label);
      assert((await page.locator("body").innerText()).includes(text));
      assert.equal(await page.locator("img").count(), 0);
      assert(
        await page.evaluate(
          (c) => frappe.msg_dialog.indicator.hasClass(c),
          color
        )
      );
    }
    console.log(
      "All three settings dialogs passed with Frappe msgprint and simulated responses."
    );
  } finally {
    await browser.close();
  }
})().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
