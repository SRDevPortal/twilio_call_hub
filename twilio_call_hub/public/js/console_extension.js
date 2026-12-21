(() => {
  if (window.twilioHubBound) return;
  window.twilioHubBound = true;
  let enabled = Boolean(frappe.boot.twilio_call_hub?.enabled);
  let queue,
    desk,
    completed,
    generation = 0,
    batch = 0,
    stateRequest = 0,
    dialing = false;
  const api = (method, args = {}) =>
    frappe.xcall("twilio_call_hub." + method, args);
  const badge = (data) =>
    $("<small class='text-muted d-block hub-country'>").text(
      __("International") + " · " + data.country
    );

  // Repainting the queue during Details loading should not start another
  // lookup for the same rows. Only country labels are shared, never permissions.
  let countries;
  async function renderQueue(view, rows) {
    queue = [view, rows];
    const id = ++batch;
    if (!enabled) return;
    const table = view.page.main.find('[data-role="queue"]');
    table.find(".hub-country").remove();
    for (let i = 0; i < rows.length; i += 100) {
      const references = rows
        .slice(i, i + 100)
        .map(({ doctype, name }) => ({ doctype, name }));
      const key = JSON.stringify(
        rows
          .slice(i, i + 100)
          .map((r) => [r.doctype, r.name, r.modified, r.phone_field])
      );
      if (
        !countries ||
        countries.key !== key ||
        performance.now() >= countries.until
      ) {
        countries = {
          key,
          until: performance.now() + 30000,
          request: api("api.capability.get_queue_classifications", {
            references,
          }).catch(() => null),
        };
      }
      const lookup = countries;
      const result = await lookup.request;
      if (!result) {
        if (countries === lookup) countries = null;
        return;
      }
      if (!enabled || id !== batch) return;
      result.forEach((data, k) => {
        if (data?.classification === "international")
          table
            .find("tr[data-index]")
            .eq(i + k)
            .children()
            .eq(3)
            .append(badge(data));
      });
    }
  }

  const icon = (name) => $("<i aria-hidden='true'>").addClass("fa fa-" + name);
  const label = (el, glyph, text) =>
    el.empty().append(icon(glyph), document.createTextNode(" " + text));
  let liveTimer, ending, lastNotice, clockLog, clockStart;
  $("<style>")
    .text(
      `
    .hub-actions,.hub-live { display:inline-flex; align-items:center; gap:7px; flex-wrap:wrap; max-width:100% }
    .hub-actions .btn,.hub-live .btn { transition:background-color .16s,box-shadow .16s }
    .hub-actions .hub-start:not(:disabled):hover { background:#087c65; box-shadow:0 2px 6px #087c6530; color:white }
    .hub-actions .btn:focus-visible,.hub-live :focus-visible { outline:2px solid var(--primary); outline-offset:2px }
    .hub-test,.hub-phase,.hub-done { font-size:12px; font-weight:600; padding:3px 8px; border-radius:12px; white-space:nowrap }
    .hub-test { color:#894100; background:#fff1d6 }
    .hub-phase,.hub-done { color:#006747; background:#e3f7ed }
    .hub-trigger { position:relative; display:inline-flex }
    .hub-hint { display:none; position:absolute; z-index:15; top:calc(100% + 6px); left:0; background:#17232e; color:white; font-size:12px; line-height:1.6; border-radius:8px; padding:9px 12px; width:max-content; max-width:75vw; white-space:pre-line; box-shadow:0 6px 18px #0002; pointer-events:none }
    .hub-trigger:not(.hub-dismiss):hover .hub-hint,.hub-trigger:not(.hub-dismiss):focus-within .hub-hint { display:block }
    .hub-live ~ [data-workdesk-action="call"] { display:none!important }
    .hub-live time { font-variant-numeric:tabular-nums; margin-left:6px }
    .hub-live select { max-width:145px; background:transparent; color:inherit; border:0; cursor:pointer }
    .hub-live .hub-record { font-weight:600; font-size:11px; padding:3px 7px; border-radius:10px; color:#865400; background:#fff3d9 }
    .hub-live .hub-record.hub-confirmed { color:#b31929; background:#ffebed }
    .hub-record .fa-circle { font-size:9px }
    .hub-actions audio { max-width:240px; height:30px }
    .hub-media-note { font-size:12px; color:var(--text-muted) }
    .hub-live [aria-pressed="true"] { color:#894100; background:#fff1d6 }
    @media (prefers-reduced-motion:no-preference) {
      .hub-pulse i { animation:hubPulse 1.1s infinite }
      .hub-done { animation:hubDone .24s ease-out }
      @keyframes hubPulse { 50% { opacity:.45; transform:rotate(-15deg) } }
      @keyframes hubDone { from { opacity:0; transform:translateY(3px) } }
    }
  `
    )
    .appendTo("head");

  function hint(button, data, id) {
    const lines = [
      __("Twilio Calling"),
      __("Destination") + " · " + data.country,
      __("Number") + " · " + data.masked_number,
      __("Recording") +
        " · " +
        (data.recording_enabled ? __("Enabled") : __("Disabled")),
      __("Mode") +
        " · " +
        (data.test_call ? __("Test (real call)") : __("International")),
    ];
    const key = "hub-tip-" + id;
    button.attr("aria-describedby", key).wrap("<span class='hub-trigger'>");
    const trigger = button.parent();
    $("<span role='tooltip' class='hub-hint'>")
      .attr("id", key)
      .text(lines.join("\n"))
      .appendTo(trigger);
    trigger
      .on("mouseenter focusin", () => trigger.removeClass("hub-dismiss"))
      .on("keydown", (event) => {
        if (event.key === "Escape") {
          event.stopPropagation();
          trigger.addClass("hub-dismiss");
        }
      });
  }

  function liveControls(view, row, body, box, active) {
    const name = active.name;
    const phone = window.twilioHubPhone;
    const end = $(
      "<button type='button' class='btn btn-sm btn-danger'>"
    ).appendTo(box);
    label(end, "phone", __("End Call"));
    const phase = $("<span class='hub-phase' role='status'>").appendTo(box);
    const record = $("<span class='hub-record'>").hide().appendTo(box);
    const mute = $(
      "<button type='button' class='btn btn-sm btn-default'>"
    ).appendTo(box);
    function syncMute() {
      const muted = phone.muted(name);
      label(
        mute,
        muted ? "microphone-slash" : "microphone",
        muted ? __("Unmute") : __("Mute")
      );
      mute.attr("aria-pressed", String(muted));
    }
    mute.on("click", () => {
      phone.toggleMute(name);
      syncMute();
    });
    const speaker = $("<label class='btn btn-sm btn-default m-0'>")
      .append(icon("volume-up"))
      .appendTo(box);
    const select = $("<select>")
      .attr("aria-label", __("Speaker"))
      .appendTo(speaker);
    function syncOutputs() {
      const outputs = phone?.outputs(name) || [];
      speaker.toggle(outputs.length > 0);
      select.empty();
      outputs.forEach((item, i) => {
        $("<option>")
          .val(item.id)
          .text(item.label || __("Speaker") + " " + (i + 1))
          .prop("selected", item.selected)
          .appendTo(select);
      });
    }
    select.on("focus", syncOutputs).on("change", async () => {
      try {
        await phone.setOutput(name, select.val());
      } catch {
        syncOutputs();
        frappe.show_alert({
          message: __("Unable to switch speaker"),
          indicator: "orange",
        });
      }
    });
    end.on("click", async () => {
      if (ending === name || view.state.active_call?.name !== name) return;
      ending = name;
      end.prop("disabled", true);
      try {
        phone?.disconnect(name);
        const result = await api("api.call.end_call", { call_log: name });
        if (result?.terminal && view.state.active_call?.name === name) {
          if (view.state.workdesk_live_call_log === name)
            view.state.workdesk_live_call = result;
          view.handle_call_disconnected(result);
          view.render_workdesk_live_call();
          if (enabled && desk?.[0] === view) renderDesk(...desk);
        }
      } catch {
        frappe.show_alert({
          message: __("Check call status and retry End Call."),
          indicator: "orange",
        });
      } finally {
        ending = null;
        end.prop("disabled", false);
      }
    });
    let previous, owned;
    function tick() {
      if (!box[0].isConnected || !enabled) return clearInterval(liveTimer);
      const call = view.state.active_call;
      if (
        call?.name !== name ||
        call.terminal ||
        view.is_terminal_status?.(call.status)
      ) {
        clearInterval(liveTimer);
        return renderDesk(view, row, body);
      }
      const connected = call.status === "Connected";
      if (previous !== call.status) {
        previous = call.status;
        phase.toggleClass("hub-pulse", !connected);
        label(
          phase,
          connected ? "check-circle" : "phone",
          connected
            ? __("Connected")
            : call.status === "Ringing"
            ? __("Ringing…")
            : __("Calling…")
        );
        if (connected) {
          if (clockLog !== name) {
            clockLog = name;
            clockStart =
              performance.now() - (call.connected_seconds || 0) * 1000;
          }
          phase.append("<time role='timer' aria-live='off'></time>");
        }
      }
      if (connected) {
        const seconds = Math.floor((performance.now() - clockStart) / 1000);
        phase
          .find("time")
          .text(
            [Math.floor(seconds / 60), seconds % 60]
              .map((n) => String(n).padStart(2, "0"))
              .join(":")
          );
      }
      const status = call.recording_status;
      const confirmed = status === "Started";
      const failed = status === "Failed";
      const visible =
        connected && (confirmed || failed || status === "Starting");
      if (visible && record.data("status") !== status) {
        const description = confirmed
          ? __("Recording in progress")
          : failed
          ? __("Recording unavailable")
          : __("Recording requested");
        record
          .data("status", status)
          .attr({
            title: description,
            "aria-label": description,
            role: "status",
          })
          .toggleClass("hub-confirmed hub-pulse", confirmed);
        label(
          record,
          failed ? "exclamation-triangle" : "circle",
          failed ? __("Unavailable") : __("REC")
        );
      }
      record.toggle(visible);
      end.prop("disabled", ending === name);
      if (owned !== Boolean(phone?.owns(name))) {
        owned = Boolean(phone?.owns(name));
        mute.toggle(owned);
        if (owned) syncMute();
        syncOutputs();
      }
    }
    liveTimer = setInterval(tick, 500);
    if (box[0].isConnected) tick();
  }

  async function dial(view, row, capability, id, retry) {
    if (!enabled || dialing || id !== generation) return;
    dialing = true;
    const controls = desk[2].find(".hub-actions button").prop("disabled", true);
    label(controls.first().addClass("hub-pulse"), "phone", __("Calling…"));
    const selected = row.phone_field;
    let started;
    try {
      await frappe.require("/assets/twilio_call_hub/js/softphone.js");
      const isCurrent = () =>
        enabled &&
        id === generation &&
        row.phone_field === selected &&
        desk[2].is(":visible");
      if (!isCurrent()) return;
      await window.twilioHubPhone.prepare(isCurrent);
      if (
        !enabled ||
        id !== generation ||
        row.phone_field !== selected ||
        !desk[2].is(":visible")
      )
        return;
      const request_id = crypto.randomUUID();
      started = retry
        ? await api("api.call.retry_call", {
            call_log: retry,
            request_id,
            selection: capability.selection,
          })
        : await api("api.call.start_call", {
            reference_doctype: row.doctype,
            reference_name: row.name,
            selection: capability.selection,
            request_id,
          });
      if (!started.call_intent) return;
      if (
        !enabled ||
        id !== generation ||
        row.phone_field !== selected ||
        !desk[2].is(":visible")
      )
        throw Error("Contact changed");
      view.state.disposition_prompted_call_log = null;
      view.state.workdesk_live_call_log = started.call_log;
      view.state.workdesk_live_call = started;
      view.state.active_call = started;
      renderDesk(...desk);
      view.render_active_call();
      view.render_workdesk_live_call();
      view.update_workdesk_primary_action(row);
      await window.twilioHubPhone.connect(started);
      if (
        view.state.active_call?.name !== started.name ||
        ending === started.name
      )
        window.twilioHubPhone.disconnect(started.name);
      view.refresh_workdesk_live_call();
    } catch {
      if (started?.call_intent) {
        const result = await api("api.call.end_call", {
          call_log: started.call_log,
        }).catch(() => null);
        if (result?.terminal && view.state.active_call?.name === started.name) {
          if (view.state.workdesk_live_call_log === started.name)
            view.state.workdesk_live_call = result;
          view.handle_call_disconnected(result);
          view.render_workdesk_live_call();
          if (enabled && desk?.[0] === view) renderDesk(...desk);
        }
      }
      frappe.show_alert({
        message: __(
          "Twilio connection failed. Check microphone access and call status."
        ),
        indicator: "orange",
      });
    } finally {
      dialing = false;
      if (id === generation && enabled) renderDesk(...desk);
      window.twilioHubPhone?.disposeIdle();
    }
  }

  // The site scheduler may be paused. Retry only for the same visible, finished call.
  let audioTimer, audioLog, audioAttempts;
  function recordingOutcome(box, call, id) {
    if (call.status !== "Completed") return;
    const status = call.recording_status;
    if (status === "Completed") {
      const play = $(
        "<button type='button' class='btn btn-sm btn-default'>"
      ).appendTo(box);
      label(play, "play-circle", __("Play recording"));
      play.one("click", () => {
        const audio = $(
          "<audio controls preload='none' controlslist='nodownload'>"
        )
          .attr(
            "src",
            "/api/method/vobiz_click_to_call.api.recording.stream?call_log=" +
              encodeURIComponent(call.name)
          )
          .on("error", () =>
            audio.replaceWith($("<small>").text(__("Recording unavailable")))
          );
        play.replaceWith(audio);
        audio[0].play().catch(() => {});
      });
    } else if (status === "Failed") {
      const note = $("<span class='hub-media-note'>").appendTo(box);
      label(note, "exclamation-triangle", __("Recording unavailable"));
      note.attr(
        "title",
        call.recording_error || __("Check the Twilio call log")
      );
    } else if (["Starting", "Started", "Processing"].includes(status)) {
      const note = $("<span class='hub-media-note' role='status'>").appendTo(
        box
      );
      label(note, "hourglass-half", __("Processing recording"));
      if (audioLog !== call.name) {
        audioLog = call.name;
        audioAttempts = 0;
      }
      const delay = [15000, 45000, 120000, 300000, 450000][audioAttempts];
      if (!delay) return;
      audioTimer = setTimeout(async () => {
        if (generation !== id || !enabled || !box.is(":visible")) return;
        audioAttempts++;
        const updated = await api("api.call.check_audio", {
          call_log: call.name,
        }).catch(() => null);
        if (generation !== id || !enabled || !box.is(":visible")) return;
        if (updated?.name === call.name && updated.terminal)
          Object.assign(call, updated);
        note.remove();
        recordingOutcome(box, call, id);
      }, delay);
    }
  }

  // Offer an agent-confirmed choice only when the CRM dialog already allows it.
  $(document).on("shown.bs.modal.twilioHub", (event) => {
    if (!enabled || !desk) return;
    const view = desk[0];
    const controller = view.post_call_disposition;
    const dialog = controller?.dialog;
    if (!dialog || dialog.$wrapper[0] !== event.target) return;
    const call = [
      view.state.workdesk_live_call,
      view.state.active_call?.last_call,
      completed,
    ].find(
      (item) =>
        item?.name === controller.call_log &&
        item.provider === "twilio" &&
        item.status === "No Answer"
    );
    if (!call || call.reference_doctype !== "CRM Lead") return;
    const outcome = dialog.$wrapper.find('[data-role="call-outcome"]');
    if (!outcome.length || dialog.$wrapper.find(".hub-suggest").length) return;
    const choice = ["disposition", "lead_status"]
      .map((field) => {
        const input = dialog.fields_dict[field]?.$input;
        if (!input || input.prop("disabled") || !input.is(":visible")) return;
        const value = Array.from(input.find("option")).find(
          (opt) =>
            !opt.disabled && /^(no answer|not answered)$/i.test(opt.value)
        )?.value;
        return value && { field, value };
      })
      .find(Boolean);
    if (!choice || dialog.get_value("disposition")) return;
    $("<button type='button' class='btn btn-xs btn-default hub-suggest'>")
      .text(__("Use suggested") + " · " + choice.value)
      .one("click", function () {
        dialog.set_value(choice.field, choice.value);
        $(this).remove();
      })
      .insertAfter(outcome);
  });

  async function renderDesk(view, row, body) {
    desk = [view, row, body];
    const id = ++generation;
    clearInterval(liveTimer);
    clearTimeout(audioTimer);
    body.find(".hub-actions,.hub-live").remove();
    if (!enabled || !body.length) return;
    // The current call holds the agent reservation until disconnect.
    const first = row.call_phone_choices?.[0];
    const initial = first?.hub_initial;
    if (initial) delete first.hub_initial;
    const active = view.state.active_call;
    // The workdesk may still be detached during the Bootstrap show transition.
    const actions = body.find(".vobiz-workdesk-actions").first();
    if (!actions.length && body.find(".vobiz-detail-dialog").length) return;
    if (
      active?.provider === "twilio" &&
      active.name &&
      !active.terminal &&
      !view.is_terminal_status?.(active.status) &&
      active.reference_doctype === row.doctype &&
      active.reference_name === row.name
    ) {
      const live = $("<div class='hub-live'>").prependTo(
        actions.length ? actions : body
      );
      return liveControls(view, row, body, live, active);
    }
    const box = $(
      "<div class='hub-actions d-inline-flex align-items-center'>"
    ).prependTo(actions.length ? actions : body);
    const button = $(
      "<button type='button' class='btn btn-sm btn-primary hub-start' disabled>"
    )
      .text(__("Checking…"))
      .appendTo(box);
    // Only consume this result on first render for the exact selected field.
    // Every subsequent refresh and every dial still runs the server checks.
    const data =
      initial &&
      row.doctype === "CRM Lead" &&
      initial.reference === row.name &&
      first.fieldname === row.phone_field
        ? initial.data
        : await api("api.capability.get_capability", {
            reference_doctype: row.doctype,
            reference_name: row.name,
            selection: row.phone_field,
          }).catch(() => ({
            enabled: true,
            twilio_enabled: false,
            disabled_reason: __(
              "Could not check Twilio access. Reopen the workdesk to retry."
            ),
          }));
    if (id !== generation || !enabled) return;
    if (!data.enabled) return box.remove();
    label(button, "phone", __("Twilio Call"));
    const recent =
      view.state.workdesk_live_call ||
      view.state.active_call?.last_call ||
      completed;
    if (
      recent?.provider === "twilio" &&
      recent.terminal &&
      recent.reference_name === row.name &&
      recent.reference_doctype === row.doctype &&
      data.recording_enabled
    )
      recordingOutcome(box, recent, id);
    if (data.twilio_enabled) {
      hint(button, data, id);
      if (data.test_call)
        $("<span class='hub-test'>").text(__("Test")).appendTo(box);
      button
        .prop("disabled", false)
        .on("click", () => dial(view, row, data, id));
      const last = recent;
      if (
        last?.provider === "twilio" &&
        last.terminal &&
        last.reference_name === row.name &&
        last.reference_doctype === row.doctype
      ) {
        if (last.status === "Failed") {
          $("<small class='text-danger' role='status'>")
            .text(__("Call failed"))
            .appendTo(box);
        }
        if (last.status === "Completed" && lastNotice !== last.name) {
          lastNotice = last.name;
          const done = $("<span class='hub-done' role='status'>").appendTo(box);
          label(done, "check", __("Completed"));
          setTimeout(() => done.remove(), 2500);
        }
        const retry = $(
          "<button type='button' class='btn btn-sm btn-default'>"
        ).appendTo(box);
        label(retry, "repeat", __("Retry Call")).on("click", () =>
          dial(view, row, data, id, last.name)
        );
      }
    } else {
      $("<small tabindex='0' class='text-muted ml-2'>")
        .text(data.disabled_reason || __("Unavailable"))
        .appendTo(box);
    }
  }

  async function refresh() {
    const id = ++stateRequest;
    const state = await api("services.features.state").catch(() => ({
      enabled: false,
    }));
    if (id !== stateRequest) return;
    enabled = Boolean(state.enabled);
    if (!enabled) {
      countries = null;
      ++generation;
      ++batch;
      clearInterval(liveTimer);
      clearTimeout(audioTimer);
      $(".hub-actions,.hub-live,.hub-country").remove();
      window.twilioHubPhone?.disposeIdle();
      return;
    }
    if (desk && !dialing && desk[2].is(":visible")) renderDesk(...desk);
    if (queue) renderQueue(...queue);
  }
  $(document)
    .on("vobiz-workdesk.hub", (_, ...args) => {
      if (enabled) return renderDesk(...args);
      desk = args;
      // A tab can retain disabled boot data after an administrator enables calling.
      if (args[0].state.external_calls_only) return refresh();
    })
    .on("vobiz-queue.hub", (_, ...args) => renderQueue(...args));
  frappe.realtime.on("twilio_hub_changed", refresh);
  let statusRequest = 0;
  frappe.realtime.on("twilio_hub_status", async ({ call_log }) => {
    const view = desk?.[0];
    if (!view) return;
    const current = () =>
      [
        view.state.workdesk_live_call_log,
        view.state.active_call?.name,
        view.state.active_call?.last_call?.name,
      ].includes(call_log);
    if (!current()) return;
    const id = ++statusRequest;
    const call = await api("api.call.get_status", { call_log }).catch(
      () => null
    );
    if (!call || id !== statusRequest || !current() || desk?.[0] !== view)
      return;
    if (call.terminal) {
      completed = call;
      if (view.state.active_call?.last_call?.name === call_log)
        Object.assign(view.state.active_call.last_call, call);
    }
    if (view.state.workdesk_live_call_log === call_log)
      view.state.workdesk_live_call = call;
    if (view.state.active_call?.name === call_log) {
      if (call.terminal) view.handle_call_disconnected(call);
      else {
        view.state.active_call = call;
        view.render_active_call();
      }
    }
    view.render_workdesk_live_call();
    if (enabled) renderDesk(...desk);
  });
  frappe.realtime.socket?.on("connect", refresh);
  window.addEventListener("focus", () => {
    if (!dialing) refresh();
  });
})();
