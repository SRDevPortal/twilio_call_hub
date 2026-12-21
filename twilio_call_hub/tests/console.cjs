// Run from the bench root. All RPC and browser audio are simulated locally.
const assert = require("node:assert/strict");
const { chromium } = require("playwright");
const fs = require("node:fs");
const path = require("node:path");
(async () => {
  const browser = await chromium.launch({
    executablePath: process.env.CHROME,
    headless: true,
  });
  try {
    const page = await browser.newPage();
    const errors = [];
    page.on("pageerror", (e) => errors.push(e.message));
    await page.route("**/*", (route) =>
      route.fulfill({
        body: "<html><body><div id='desk'></div><table><tbody data-role='queue'><tr data-index='0'><td></td><td></td><td></td><td></td></tr></tbody></table></body></html>",
        contentType: "text/html",
      })
    );
    await page.goto("https://example.test");
    await page.addScriptTag({
      path: "apps/frappe/node_modules/jquery/dist/jquery.min.js",
    });
    await page.evaluate(() => {
      window.calls = [];
      window.events = {};
      window.enabled = false;
      window.__ = (s) => s;
      window.frappe = {
        pages: { "vobiz-agent-console": {} },
        templates: {},
        boot: { twilio_call_hub: { enabled: false } },
        realtime: { on: (name, callback) => (events[name] = callback) },
        xcall: async (method, args) => {
          calls.push(method);
          if (method.endsWith(".state")) return { enabled };
          if (method.endsWith("get_queue_classifications"))
            return [
              { classification: "international", country: "United States" },
            ];
          if (method.endsWith("get_capability")) {
            if (args.selection === "old")
              await new Promise((resolve) => setTimeout(resolve, 200));
            const allowed = args.selection !== "mobile_no";
            return {
              enabled,
              twilio_enabled: allowed,
              test_call: args.selection === "india",
              selection: "opaque",
              classification:
                allowed && args.selection !== "india"
                  ? "international"
                  : "domestic",
              country: args.selection === "india" ? "India" : "United States",
              masked_number: "********1234",
              recording_enabled: true,
            };
          }
          if (method.endsWith(".get_status"))
            return {
              name: "log",
              provider: "twilio",
              terminal: !window.phase,
              status: window.phase || "Completed",
              connected_seconds: 84,
              recording_status: window.rec || "Starting",
              reference_doctype: row.doctype,
              reference_name: row.name,
            };
          if (method.endsWith(".retry_call")) {
            window.retried = args;
            return {};
          }
          if (method.endsWith(".get_token")) return { token: "outgoing" };
          if (method.endsWith(".start_call"))
            return {
              call_log: "log",
              name: "log",
              twilio_call_log: "provider-log",
              call_intent: "one-use",
              provider: "twilio",
              reference_doctype: row.doctype,
              reference_name: row.name,
              status: "Initiated",
            };
        },
        require: async (url) => {
          if (!url.endsWith(".js")) throw Error("Invalid asset extension");
          calls.push(url);
        },
        show_alert: () => {},
      };
      window.mic = "deny";
      Object.defineProperty(navigator, "mediaDevices", {
        value: {
          async getUserMedia() {
            calls.push("microphone");
            if (mic === "deny") throw Error("Permission denied");
            if (mic === "wait")
              await new Promise((resolve) => (window.resumeMic = resolve));
            return {
              getTracks: () => [
                {
                  stop() {
                    calls.push("stopped");
                  },
                },
              ],
            };
          },
        },
      });
      window.Twilio = {
        Device: class {
          constructor(token) {
            this.audio = {
              isOutputSelectionSupported: true,
              availableOutputDevices: new Map([
                ["default", { deviceId: "default", label: "Default" }],
                ["usb", { deviceId: "usb", label: "USB" }],
              ]),
              speakerDevices: {
                get: () => new Set(),
                set: async (id) => (window.output = id),
              },
            };
            if (token !== "outgoing") throw Error("Unexpected token");
          }
          destroy() {
            calls.push("destroy");
          }
          on() {}
          async connect({ params }) {
            window.sent = params;
            calls.push("connect");
            window.listeners = {};
            return {
              on: (name, handler) => (listeners[name] = handler),
              isMuted: () => !!window.muted,
              mute: (value) => (window.muted = value),
              disconnect: () => listeners.disconnect(),
            };
          }
        },
      };
      window.row = { doctype: "CRM Lead", name: "test", phone_field: "old" };
      window.view = {
        page: { main: $(document) },
        state: {},
        handle_call_disconnected(call) {
          this.state.active_call = { last_call: call };
        },
        render_active_call() {},
        render_workdesk_live_call() {},
        update_workdesk_primary_action() {},
        refresh_workdesk_live_call() {},
      };
      window.show = () =>
        $(document).trigger("vobiz-workdesk", [view, row, $("#desk")]);
    });
    const code = fs.readFileSync(
      path.resolve(__dirname, "../public/js/console_extension.js"),
      "utf8"
    );
    const siteScript = require("node:child_process").execFileSync(
      "../env/bin/python",
      [
        "-c",
        "import frappe; frappe.init(site='sriaas.local'); frappe.connect(); p=frappe.get_doc('Page','vobiz-agent-console'); p.load_assets(); print(p.script); frappe.destroy()",
      ],
      { cwd: "sites", encoding: "utf8", maxBuffer: 2000000 }
    );
    assert(siteScript.includes("trigger('vobiz-workdesk'"));
    assert(siteScript.includes("trigger('vobiz-queue'"));
    await page.addScriptTag({ content: siteScript });
    await page.addScriptTag({ content: code });
    await page.addScriptTag({
      path: path.resolve(__dirname, "../public/js/softphone.js"),
    });
    assert.deepEqual(errors, []);
    assert(await page.evaluate(() => window.twilioHubBound));
    await page.evaluate(() => {
      show();
      $(document).trigger("vobiz-queue", [view, [row]]);
    });
    assert.deepEqual(await page.evaluate(() => calls), []);
    await page.evaluate(async () => {
      enabled = true;
      await events.twilio_hub_changed();
      row.phone_field = "mobile_no";
      show();
    });
    await page.waitForTimeout(250);
    assert.equal(await page.locator(".hub-actions button").isDisabled(), true);
    assert.equal(await page.locator("table .hub-country").count(), 1);
    // The selection changed once. Two redraws should share one new request.
    await page.evaluate(() => {
      $(document).trigger("vobiz-queue", [view, [row]]);
      $(document).trigger("vobiz-queue", [view, [row]]);
    });
    assert.equal(
      await page.evaluate(
        () => calls.filter((m) => m.endsWith("get_queue_classifications")).length
      ),
      2
    );
    const countChecks = () =>
      page.evaluate(
        () => calls.filter((m) => m.endsWith("get_capability")).length
      );
    const before = await countChecks();
    await page.evaluate(() => {
      row.phone_field = "india";
      row.call_phone_choices = [
        {
          fieldname: "india",
          hub_initial: {
            reference: row.name,
            data: {
              enabled: true,
              twilio_enabled: true,
              test_call: true,
              masked_number: "********1234",
              country: "India",
              selection: "opaque",
            },
          },
        },
      ];
      show();
    });
    assert.equal(await countChecks(), before);
    assert.equal(await page.locator("#desk .hub-test").count(), 1);
    await page.evaluate(() => {
      row.phone_field = "mobile_no";
      show();
    });
    assert.equal(await countChecks(), before + 1);
    assert.equal(await page.locator("#desk .hub-start").isDisabled(), true);
    // Bootstrap can attach the workdesk after the page's open event.
    await page.evaluate(() => {
      const wrapper = $(
        "<div id='late'><div class='vobiz-workdesk-actions'></div></div>"
      );
      $(document).trigger("vobiz-workdesk", [
        view,
        { ...row, phone_field: "india" },
        wrapper,
      ]);
      wrapper.appendTo(document.body);
    });
    await page
      .locator("#late .vobiz-workdesk-actions .hub-actions button")
      .waitFor({ timeout: 1500 });
    assert.equal(await page.locator("#late button").innerText(), "Twilio Call");
    assert.equal(await page.locator("#late .hub-test").innerText(), "Test");
    await page.locator("#late button").focus();
    assert.match(
      await page.locator("#late .hub-hint").innerText(),
      /India.*1234.*Enabled.*real call/s
    );
    await page.keyboard.press("Escape");
    assert.equal(await page.locator("#late .hub-hint").isVisible(), false);
    await page.evaluate(() => $("#late").remove());
    await page.evaluate(() => {
      row.phone_field = "india";
      show();
    });
    await page
      .getByRole("button", { name: "Twilio Call", exact: true })
      .waitFor({ timeout: 3000 });
    assert.equal(await page.locator("#desk .hub-country").count(), 0);
    await page.evaluate(() => {
      row.phone_field = "phone";
      show();
    });
    const button = page.locator(".hub-actions button");
    await button.hover();
    assert.match(
      await page.locator("#desk .hub-hint").innerText(),
      /United States/
    );
    assert.equal(
      await page.locator("#desk .hub-test,#desk .hub-country").count(),
      0
    );
    await button.click();
    assert.equal(await page.evaluate(() => calls.includes("microphone")), true);
    await page.evaluate(() => (window.mic = "wait"));
    await button.click();
    await page.waitForFunction(() => window.resumeMic);
    await page.evaluate(async () => {
      enabled = false;
      await events.twilio_hub_changed();
      resumeMic();
    });
    await page.waitForFunction(() => calls.includes("stopped"));
    assert.deepEqual(
      await page.evaluate(() =>
        calls.filter((c) => /get_token|start_call|twilio.min.js/.test(c))
      ),
      []
    );
    await page.evaluate(async () => {
      mic = "allow";
      enabled = true;
      await events.twilio_hub_changed();
    });
    await button.click();
    await page.waitForFunction(() => window.listeners?.disconnect);
    assert.equal(await button.count(), 0);
    await page.evaluate(() => show());
    assert.equal(await button.count(), 0);
    await page.getByText("Calling…").waitFor({ timeout: 2000 });
    for (const status of ["Ringing", "Connected"]) {
      await page.evaluate(async (state) => {
        window.phase = state;
        await events.twilio_hub_status({ call_log: "log" });
      }, status);
      assert.equal(
        await page.locator(".hub-record").isVisible(),
        status === "Connected"
      );
      assert.match(
        await page.locator(".hub-phase").innerText(),
        new RegExp(status)
      );
    }
    assert.equal(
      await page.locator(".hub-record").getAttribute("title"),
      "Recording requested"
    );
    await page.evaluate(async () => {
      window.rec = "Started";
      await events.twilio_hub_status({ call_log: "log" });
    });
    assert.equal(await page.locator(".hub-confirmed").innerText(), "REC");
    assert.equal(
      await page.locator(".hub-record").getAttribute("title"),
      "Recording in progress"
    );
    assert.equal(await page.locator(".hub-live time").innerText(), "01:24");
    await page.waitForTimeout(1100);
    assert.notEqual(await page.locator(".hub-live time").innerText(), "01:24");
    await page.getByRole("button", { name: "Mute", exact: true }).click();
    assert.equal(await page.evaluate(() => muted), true);
    await page.getByRole("button", { name: "Unmute" }).click();
    assert.equal(await page.evaluate(() => muted), false);
    await page.locator(".hub-live select").selectOption("usb");
    assert.equal(await page.evaluate(() => output), "usb");
    await page.evaluate(() => (window.phase = null));
    assert.deepEqual(await page.evaluate(() => sent), {
      HubLog: "provider-log",
      Intent: "one-use",
    });
    await page.evaluate(async () => {
      enabled = false;
      await events.twilio_hub_changed();
    });
    assert.equal(await page.evaluate(() => calls.includes("destroy")), false);
    await page.evaluate(async () => {
      enabled = true;
      await events.twilio_hub_changed();
    });
    await page.getByRole("button", { name: "End Call" }).click();
    assert.equal(
      await page.evaluate(
        () => calls.filter((x) => x.endsWith(".end_call")).length
      ),
      1
    );
    assert.equal(await page.evaluate(() => calls.includes("destroy")), true);
    await page.evaluate(async () => {
      listeners.disconnect();
      listeners.cancel();
      enabled = true;
      await events.twilio_hub_changed();
    });
    assert.equal(
      await page.evaluate(
        () => calls.filter((x) => x.endsWith(".complete_call")).length
      ),
      1
    );
    assert.equal(
      await page.evaluate(() => calls.filter((x) => x === "connect").length),
      1
    );
    await page.evaluate(async () => {
      await events.twilio_hub_status({ call_log: "log" });
    });
    assert.equal(await page.locator(".hub-live").count(), 0);
    await page.locator(".hub-done").waitFor({ timeout: 1500 });
    await page.getByText("Processing recording").waitFor({ timeout: 1500 });
    await page.evaluate(async () => {
      window.rec = "Completed";
      await events.twilio_hub_status({ call_log: "log" });
    });
    await page.getByText("Play recording").waitFor({ timeout: 1500 });
    await page.evaluate(() => {
      view.state.workdesk_live_call.status = "No Answer";
      const el = $(
        '<div><div data-role="call-outcome"></div><select><option></option><option>Not Answered</option></select></div>'
      ).appendTo(document.body);
      view.post_call_disposition = {
        call_log: "log",
        dialog: {
          $wrapper: el,
          fields_dict: { lead_status: { $input: el.find("select") } },
          get_value: () => "",
          set_value: (key, value) => (window.suggestion = [key, value]),
        },
      };
      el.trigger("shown.bs.modal");
    });
    assert.equal(await page.evaluate(() => window.suggestion), undefined);
    await page.locator(".hub-suggest").click({ timeout: 1500 });
    assert.deepEqual(await page.evaluate(() => suggestion), [
      "lead_status",
      "Not Answered",
    ]);
    await page.evaluate(() => {
      view.state.workdesk_live_call.status = "Failed";
      show();
    });
    await page.getByText("Call failed").waitFor({ timeout: 1500 });
    await page.getByText("Retry Call").click();
    await page.waitForFunction(() => window.retried);
    assert.equal(await page.evaluate(() => retried.selection), "opaque");
    await page.evaluate(async () => {
      enabled = false;
      await events.twilio_hub_changed();
    });
    assert.equal(await page.locator(".hub-country,.hub-actions").count(), 0);
    assert.deepEqual(errors, []);
    console.log(
      "Chromium toolbar, tooltip, switches, stale contact, timer, audio controls, end and retry passed"
    );
  } finally {
    await browser.close();
  }
})().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
