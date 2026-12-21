(() => {
  try {
    if (localStorage.getItem("twilio_hub_console_version") !== "4.10") {
      localStorage.removeItem("_page:vobiz-agent-console");
      localStorage.setItem("twilio_hub_console_version", "4.10");
    }
  } catch {
    /* Storage may be disabled. */
  }
})();
