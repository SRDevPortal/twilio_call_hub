# Twilio Call Hub

Outbound international browser calls from the Vobiz Agent Console on Frappe v15. The existing agent mapping controls availability. Twilio Hub Call Log stores provider state. A linked Vobiz Call Log supplies history, summaries and manual disposition. Never run native AI, recording or Vobiz CDR processing on a Hub mirror.

## Deployment

Deploy the matching changes to vobiz_click_to_call, vobiz_system_call and vobiz_ai together. These apps provide shared reservation checks, console events, provider dispatch and processing exclusions. Install those three apps first. The separate new_assignement_system app owns international assignment and can operate without the Hub.

On a new bench, register the app with Bench, install the Python dependencies from pyproject.toml and back up the site. With the source registered, run the following commands from the bench directory, replacing SITE with the target site name. Skip install-app for upgrades. Review pending migrations across installed apps before running migrate.

```sh
bench --site SITE install-app twilio_call_hub
bench --site SITE migrate
bench build --app twilio_call_hub
bench --site SITE clear-cache
```

Restart the site's web and background processes using the deployment's service manager. Verify workers, scheduler, realtime and HTTPS access. Reload any existing Desk tabs. Confirm Twilio Hub Settings, Twilio Hub Call Log, Vobiz User Mapping.custom_allow_twilio and Vobiz Call Log.custom_twilio_hub_call_log exist. International Routing Settings, International Routing Rule and International Routing Member are installed by new_assignement_system.

## Controlled pilot

1. Keep both Hub switches and agent opt-ins off. As System Manager, enter the Account SID, Auth Token, API Key SID, API Key Secret and public HTTPS origin in Twilio Hub Settings. Keep secrets in protected configuration. Check for existing site configuration overrides or fallback values. Leave CRM Twilio disabled to avoid conflicting browser devices.
2. Save, then use Test Credentials. Sync Twilio Configuration previews the exact outbound URL. Confirmation can create or update the dedicated TwiML application on Twilio. Verify the site-specific name and URL before approving. Never reuse the international bench application. Preserve all inbound number routes. Check Configuration and Verify Caller IDs perform remote reads. No readiness action places a call.
3. The public POST endpoints under /api/method/twilio_call_hub.api.twiml. are outbound, status and dial_complete. Preserve the query string, form body and X-Twilio-Signature through the proxy. The configured public origin must match the signed URL. Test callback delivery from outside the network.
4. Enter approved caller IDs in E.164 format and choose one verified default from that list. Set allowed destination countries using two-letter codes such as US or GB. Confirm account geographic permissions. Set positive timeouts, duration and lookback. Set **nonzero** daily limits for both the reference and user. Zero removes the corresponding cap. Keep diagnostic storage off unless needed.
5. Pass the disabled-mode checks in the V4 plan. On one enabled Vobiz User Mapping, select Allow This Agent to Call with Twilio. For Twilio-only agents also select Disable Vobiz Calls for This Agent, clear Agent Mobile and Vobiz Number, and disable Browser Softphone. This keeps Vobiz blocked even when the Hub is off. Enable both the provider and Vobiz console switches. The agent must be available, accepting calls and permitted to read the selected record. Select a saved international number with an explicit + or 00 prefix. Native calling remains separate.
6. With a consenting test recipient, verify audio in both directions, ringing, customer answer time, duration, End, one history entry, disposition, one follow-up and availability restoration. Repeat with no answer. Test disabling during a call, stale browser tabs and disconnected browser recovery. Check the provider account and both linked records before expanding access.

## India test call

In Twilio Hub Settings, enable **Allow One Indian Test Number** only for a supervised test. Choose the authorized user and one consenting recipient?s +91 number. Use a verified non-Indian default caller ID and check India dialing permissions. This exception permits real, billable calls. It leaves the international destination list and assignment rules unchanged.

Select the saved number on an accessible lead. The workdesk shows **Twilio Test Call (India)** when the selected agent and destination match. Normal availability, access, DND and daily limits still apply. Turn the checkbox off and save after testing. This expires unused India intents. Calls already in progress can still finish.

## Assignment

Configure pipeline rules and members in International Routing Settings. Preview unowned international leads while calling is off. Review the masked destinations and proposed targets. Only enable preferential routing after approval. Processing selected leads also requires the existing assignment engine and queue to be enabled. Workers recheck eligibility and ownership. Ordinary assignment remains the fallback when no eligible preference applies.

## Recovery and rollback

Disable either Hub switch to stop new calls, retries and token issuance. Keep credentials, callbacks, the scheduler and workers available for existing calls. Disable international routing independently. A consumed intent requires confirmation before releasing the agent. Unused intents expire after 90 seconds. The minute job reconciles active work. The five-minute job retries disposition copies and optionally checks recent CDRs. Review unresolved calls in Twilio Hub Call Log, fix configuration or connectivity and use Retry Failed Sync. Confirm termination against the provider before any manual intervention. Preserve both logs and links. Removal is guarded while synchronization is outstanding.

## Offline verification

Run from the bench root on a disposable test site with Redis and MariaDB available. The two smoke checks roll back synthetic records. Use a disabled site with an unmapped Administrator. The browser test loads the page from sriaas.local and uses simulated audio and RPC. It requires Playwright, Chromium and jQuery.

```sh
env/bin/python -m unittest twilio_call_hub.tests.test_hub
VOBIZ_TEST_SITE=SITE VOBIZ_TEST_SITES_PATH="$PWD/sites" env/bin/python -m unittest twilio_call_hub.tests.test_contention
bench --site SITE execute twilio_call_hub.tests.site_smoke.run
bench --site SITE execute new_assignement_system.tests.international_smoke.run
node apps/twilio_call_hub/twilio_call_hub/tests/console.cjs
```

The contention suite uses temporary randomly named InnoDB tables. Offline results cannot establish public webhook reachability, Twilio account permissions or audio quality.

## Optional Twilio recording and AI

Both switches in **Twilio Hub Settings ? Call Recording and AI** default to off. Obtain the required permissions for recording and external processing before enabling them.

* Recording starts at answer for new Twilio calls. Keep the public webhook reachable for the signed recording callback. The hub stores the recording SID and duration. Audio remains with Twilio. Authorized users play it from **Agent Workdesk ? Vobiz Summary ? Audio Recordings**. Turning recording off blocks further playback requests and new recordings. It does not delete media or stop an in-progress Twilio recording.
* AI requires recording, **Score Transcripts With AI** and an OpenAI API key in **Vobiz AI Settings**, plus a running default queue worker. For opted-in calls, the worker sends MP3 audio to OpenAI for transcription (24 MiB application limit) and the transcript for scoring. Review the transcript, score, summary and errors in the linked **Vobiz Call Log**. Manual dispositions and CRM tasks stay under agent control. Disabling the switch does not erase prior results.
* Test with a consented call after enabling recording alone. Confirm the recording reaches Completed and plays for an authorized user. Verify that disabling recording blocks new playback requests. Enable both switches for a separate consented AI test and confirm the linked log reaches Scored. Existing calls are never backfilled.

### Recording status and recovery

The workdesk hides REC until the customer answers. Amber means requested. Pulsing red requires Twilio's signed in-progress event. A completed media event enables playback. Unanswered calls without audio finish at Not Started. The optional No Answer suggestion uses an existing CRM choice and requires agent action.

Twilio Hub Call Log shows Processing while an answered call awaits audio. The linked Vobiz log uses Starting until media arrives because its status list has no Processing option. A worker checks the browser leg on completion. The open workdesk retries for up to about 15 minutes. The five-minute repair job also checks pending records when the site scheduler is running. With the scheduler stopped and the workdesk closed, recovery depends on the worker and signed callbacks. A late completed event can recover a failed recording. Check Recording Error for a sanitized reason.
