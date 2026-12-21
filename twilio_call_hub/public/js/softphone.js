(() => {
  let device, call, log;
  const owns = (name) => Boolean(call && name === log);
  function outputs(name) {
    const audio = device?.audio;
    if (!owns(name) || !audio?.isOutputSelectionSupported) return [];
    const selected = audio.speakerDevices.get();
    return Array.from(audio.availableOutputDevices.values(), (item) => ({
      id: item.deviceId,
      label: item.label,
      selected: Array.from(selected).some((d) => d.deviceId === item.deviceId),
    }));
  }
  function setOutput(name, id) {
    if (!owns(name)) throw Error("Call ended");
    return device.audio.speakerDevices.set(id);
  }
  function toggleMute(name) {
    if (!owns(name)) return;
    call.mute(!call.isMuted());
  }
  function disconnect(name) {
    if (owns(name)) call.disconnect();
  }
  function disposeIdle() {
    if (!call && device) {
      device.destroy();
      device = null;
    }
  }
  async function prepare(isCurrent) {
    if (call) throw Error("Busy");
    const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    stream.getTracks().forEach((track) => track.stop());
    if (!isCurrent()) return;
    await frappe.require("/assets/twilio_call_hub/js/vendor/twilio.min.js");
    if (!isCurrent()) return;
    const { token } = await frappe.xcall(
      "twilio_call_hub.api.device.get_token"
    );
    if (!isCurrent()) return;
    disposeIdle();
    device = new window.Twilio.Device(token);
    device.on("error", () =>
      frappe.show_alert(__("Twilio device unavailable"))
    );
  }
  async function connect(start) {
    const current = await device.connect({
      params: { HubLog: start.twilio_call_log, Intent: start.call_intent },
    });
    call = current;
    log = start.call_log;
    function ended() {
      if (call !== current) return;
      call = null;
      log = null;
      disposeIdle();
      frappe.xcall("twilio_call_hub.api.call.complete_call", {
        call_log: start.call_log,
      });
    }
    for (const event of ["error", "cancel", "disconnect", "reject"])
      current.on(event, ended);
  }
  window.twilioHubPhone = {
    prepare,
    connect,
    disposeIdle,
    owns,
    toggleMute,
    disconnect,
    outputs,
    setOutput,
    muted: (name) => owns(name) && call.isMuted(),
  };
})();
