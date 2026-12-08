# Phase 0 verification runbook

Use staging and approved test accounts. Record UTC timestamps, deployment commits, pass/fail results and private references to redacted evidence.

The owner accepted the existing monitoring, Neon, AI/voice and legal evidence for Phase 0. The remaining procedures in those areas are available for later verification. The owner decision is recorded in the [Phase 0 checklist](IMPLIMENTATION.md#phase-0-evidence-checklist).

## Render and pingers

The published free plans support the required frequency. UptimeRobot advertises five-minute checks and its standard website monitor accepts multiple success statuses. cron-job.org supports minute-level scheduling, reports a 30-second execution timeout, and retains individual execution results. Confirm the actual method and HTTP 200 response in request history. Render documents 15 minutes of idle time before sleep. Record the observed wake time from the drill. [UptimeRobot](https://uptimerobot.com/free-uptime-monitoring/) · [cron-job.org FAQ](https://cron-job.org/en/faq/) · [Render Free](https://render.com/docs/free)

1. Render → **riskfree-desk-api → Settings**. Check Singapore, Free, Docker, branch main and health path /healthz. In Deploys, open the deployment that ran with PHASE0_BINANCE_PROBE=1. Capture the host and “bookTicker and klines OK” from its startup logs, or the actual HTTP error. If unavailable, enable the flag for one staging deploy, capture the logs, then restore it to 0.
2. UptimeRobot → **Monitors** and cron-job.org → **Cronjobs**. Confirm both target https://riskfree-desk-api.onrender.com/healthz and receive HTTP 200. cron-job.org uses GET to verify the response body. UptimeRobot's HTTP monitor uses HEAD by default and can retry with GET. Record each monitor's method, timeout, active status, interval and recent successful requests. Compare their timestamps to check the intended five-minute offset. If both can be aligned at ten minutes, use complementary minutes 00/10/20/30/40/50 and 05/15/25/35/45/55. Keep requests free of credentials. [UptimeRobot retry behavior](https://help.uptimerobot.com/en/articles/11358466-how-to-debug-a-monitor-showing-as-down-in-uptimerobot)
3. Record when both checks were paused and the last inbound traffic time. Close WebSockets and stop all other requests during the idle window. Wait at least 15 minutes from the last inbound traffic and record the observed sleep status. Make one timed GET to /healthz and record HTTP status and wake latency. Restart staging and verify HTTP health and the WebSocket echo. Restore both pingers immediately even if the drill fails, then record a fresh successful check for each.

### Render evidence 2026-12-08

Owner-provided logs for the Render Free service `riskfree-desk-api`. Times below are as displayed in the supplied logs. The timezone was unspecified.

| Time | Instance | Observation |
| --- | --- | --- |
| 04:11:45 PM | `z24p6` | Last reported `GET /healthz` returned HTTP 200. |
| 04:11:46 PM | `z24p6` | Shutdown started, application shutdown completed, and Uvicorn exited. |
| 04:12:51 PM | `b8f7x` | New container initialized. Startup probe logged `https://data-api.binance.vision: bookTicker and klines OK` and `wss://stream.binance.com:9443: kline WebSocket OK`. |
| 04:13:03 PM | `b8f7x` | Uvicorn started and waited for application startup. |
| 04:13:04 PM | `b8f7x` | Application startup completed on port 10000. |
| 04:13:05 PM | `b8f7x` | First post-recovery `GET /healthz` returned HTTP 200. |
| 04:13:05–04:18:15 PM | `b8f7x` | Repeated GETs returned HTTP 200 at approximately five-second intervals. External HEAD checks returned HTTP 405. |

**Passed:** Binance REST through the fallback host and Binance WebSocket in Render Singapore. Shutdown to container initialization was 65 seconds. Shutdown to the first healthy GET was 79 seconds. The reported healthy window lasted 5 minutes 10 seconds.

#### Binance startup probe

The owner confirmed `PHASE0_BINANCE_PROBE=1` on the December 8, 2026 startup of `riskfree-desk-api` container `b8f7x`. The reported log lines were:

```text
04:12:51 PM [ b8f7x ] wss://stream.binance.com:9443: kline WebSocket OK
04:12:51 PM [ b8f7x ] https://data-api.binance.vision: bookTicker and klines OK
```

Both endpoints passed in this extract with no HTTP 418 or 451 reported. Application startup completed at 04:13:04 PM. The earlier Singapore attempt to `api.binance.com` returned HTTP 418. The successful public market-data host satisfies Phase 0.7.

**Pending:** Record the pinger pause and restoration events, the idle duration and wake trigger, and the forced restart action. Confirm the post-test value of `PHASE0_BINANCE_PROBE` if it changed for this deployment.

### Pinger evidence 2026-12-08

| Provider | Owner-reported configuration | Result |
| --- | --- | --- |
| cron-job.org | Riskfree Desk Healthz, job `9031720`, GET every 5 minutes (`*/5 * * * *`) | **PASS.** More than 45 consecutive HTTP 200 responses, 12:00 PM to 4:20 PM as displayed. The reported details response was `{"status":"ok"}`. Responses were about 510 ms to 1.3 s. |
| UptimeRobot | HTTP/S monitor `804946988`, reported 10-minute interval | **FAIL in supplied history.** The report lists 44.791% uptime, four incidents and 6 h 3 m 31 s downtime. The monitor reported a 298 ms average response time. Render logged HEAD returning HTTP 405. |

A direct check reproduced HEAD 405 and GET 200 on the same live URL. This proves the route's method mismatch. UptimeRobot documents a GET retry after a failed HEAD, so the individual incident export is needed to establish which attempts failed. The app change adds HEAD to the same health handler. The local regression test confirms HTTP 200, matching GET status and headers, and an empty HEAD body. [UptimeRobot retry behavior](https://help.uptimerobot.com/en/articles/11358466-how-to-debug-a-monitor-showing-as-down-in-uptimerobot)

**PASS — deployed endpoint compatibility.** After commit `e112ad9` rolled out, a direct check at 2026-12-08 16:27:03 IST returned HEAD 200, followed by GET 200 with `{"status":"ok"}`. The UptimeRobot dashboard still needs a fresh successful check from that monitor. [Fix commit](https://github.com/karan-bhargava20/Demo-Trading-Website/commit/e112ad9d9264d368d659eb0bcc9ff684196f8ac1)

The reported intervals are within ten minutes for each service. A five-minute cron schedule can coincide with a ten-minute monitor, so the required offset needs paired timestamps. Capture successful post-fix checks from both services and verify their active state after the controlled drill.

**Owner follow-up:** The owner checked both monitoring services and reported they are working. This records the owner's live check alongside the previously saved HTTP and recovery evidence.

The owner report names four artifacts. The raw files are pending in the evidence register. File them privately after redacting account details and record a timestamp and SHA-256 for each.

- `cronjob-execution-history.png`
- `cronjob-response-details.png`
- `uptimerobot-dashboard.png`
- `uptimerobot-logs.csv`

## Neon usage and projection

1. Neon → **Risk-Free-Desk → staging → Monitoring**. Verify the selected branch and compute. At each window boundary capture UTC time, meter scope, billing period, cumulative CU-hours and precision. Keep the scope and period identical and document other workloads. If the display is project-wide and other branches are active, use per-compute usage buckets or keep the comparison open.
2. Take readings for idle and pending windows. The completed 10-minute smoke test proves one synthetic reconciliation. For a budget projection, use enough repeated cycles that the delta exceeds display rounding. The existing probe supports a longer pending window using the 15-minute reconcile cadence. Capture compute active intervals, peak connections, CPU/RAM and row deltas. Record the number of reconciles.
   The probe prints the UTC start and end of its workload window. Match these timestamps to the monitoring buckets when calculating each delta.
3. **Wall-clock elapsed hours** = end UTC minus start UTC in hours. **Compute active hours** = sum of intervals marked active in that window. **Actual CU-hours** = end usage counter minus start counter, or the sum of usage buckets in that exact window. Compute active hours and CU-hours differ when the compute size changes.
4. **31-day workload projection** = actual window CU-hours divided by wall-clock hours, times 744. Show separate idle and pending projections. For a mixed estimate, state the assumed time share in each state and weight the two rates accordingly. List month-to-date actual usage separately. Do not extrapolate a rounded zero or treat the earlier cumulative 0.6 CU-hours as a workload delta. Use 100 CU-hours as the documented budget threshold when collecting the later projection.

## Google OAuth configuration

- Google Cloud → **Google Auth Platform → Clients**. Verify a **Web application** client with authorized JavaScript origin **https://riskfree-desk.pages.dev**. Confirm Branding, Audience, test users where applicable, and Data Access. Use identity only, with no additional Google API scopes. The Phase 0 test should use GIS popup/One Tap with a JavaScript credential callback. A redirect URI is required only for redirect mode and must match the exact login URL. [Google setup](https://developers.google.com/identity/gsi/web/guides/get-google-api-clientid) · [Callback reference](https://developers.google.com/identity/gsi/web/reference/js-reference)
- Use the same client ID in **VITE_GOOGLE_CLIENT_ID** for the Cloudflare Pages build and **GOOGLE_CLIENT_ID** for Render staging and the private local probe. The ID is public. This popup flow needs no client secret.
- The owner configured the ID in all three locations. Commit `ed7a2da` added diagnostics after an initial HTTP 401. A credential-free comparison confirmed Render and the published Pages bundle match the private local client ID. The owner then completed a live Google popup sign-in. The active Chrome tab at `https://riskfree-desk.pages.dev/phase0-google` displayed **Google ID token verified.** A follow-up empty POST from the Pages origin returned HTTP 404, confirming the staging guard was closed after the test.
- The deployed Phase 0 probe at /phase0-google calls the staging-only verifier at /api/phase0/google-verify. Verify the audience in Render staging, then enable PHASE0_GOOGLE_PROBE=1 for the test. Open https://riskfree-desk.pages.dev/phase0-google and complete the Google popup personally. The callback sends the token directly to the staging verifier and displays only the result. Record the origin and verified status, then restore PHASE0_GOOGLE_PROBE=0. The hidden-prompt terminal verifier remains available for local tests.

## Provider evidence and voice tests

- **OpenRouter:** Capture the actual **Settings → Privacy** state for use of inputs and outputs to improve OpenRouter in the workspace used by the test credential. Separately retain the existing **Default Workspace → Observability** evidence for **Input & output logging OFF** and its SHA-256. Workspace logging and provider retention are distinct. Verify the application-side config uses the approved model IDs and omits provider.zdr on the free NVIDIA calls.
- **Groq:** Capture **Settings → Data Controls** in the intended org with **Global ZDR** and **Inference APIs ZDR** visible. Record the batch and fine-tuning controls if shown. The account settings are separate from the project's whisper-large-v3 translations setting. [Groq trust center](https://trust.groq.com/faq)
- Store dated evidence and hashes privately. Redact personal identifiers and credential displays before sharing evidence references.
- From `apps/api`, load the external private environment and run `uv run --locked --env-file /path/to/private/.env python -m app.probe_phase0_voice`. Open `http://127.0.0.1:8765` in a browser on that machine. Run the loopback harness on each test platform. It requires `OPENROUTER_API_KEY` and `GROQ_API_KEY` and accepts requests from its own local origin.
- Record the English, Hindi and Hinglish phrases in Chrome WebM/Opus and Safari MP4/AAC at 5 s and 25 s. Include silence. Repeat on the remaining documented browser targets. Capture the browser and format, mic permission outcome, redacted English transcript, reference word error rate, filtering scores and provider latency. Keep audio in memory and use only the displayed test phrases. The harness validates the chart intent before sending fixed English fixture text to the model. Production AI access stays gated.
- Use each playback mode to verify Fish S2.1, Fish S3, browser speech and text. The screen reports provider first-byte timing separately from the browser `playing` event. If autoplay is blocked, use the Play button to confirm audio and record that sample as manual playback. Exclude manual plays from automatic latency p75. For the successful automatic samples, sort the times and use the value at position `ceil(0.75 × count)` with positions beginning at 1.

## Browser layout and keyboard

**PASS (2026-12-08).** On the live Cloudflare Pages site, Chrome responsive mode showed the app at 360 px and 1280 px. At both widths, Tab focused Contact/Report and reached the labeled Category, Message and optional Reply email fields and the Send report button. Enter or Space operated the form disclosure, and the focused Send report button showed a visible outline. The form fit the viewport width. The Phase 0 Google test page rendered its sign-in button at both widths.

## Real microphone voice evidence

| Fixture | Browser and capture | Translation and intent | Playback |
| --- | --- | --- | --- |
| English, five seconds, 2026-12-08 12:45:15 UTC | Chrome on Windows, WebM/Opus, 5.004 s | Groq HTTP 200 in 0.672 s. Detected English. The segment scored `no_speech_prob=0.021` and `avg_logprob=-0.264`. The transcript was a greeting and had no chart intent. | LLM and TTS skipped. |
| English, five seconds, 2026-12-08 12:45:50 UTC | Chrome on Windows, WebM/Opus, 5.012 s | Groq HTTP 200 in 0.719 s. Detected English. The only segment had `no_speech_prob=0.312` and `avg_logprob=-0.803`. The expected chart intent was absent and the reference word error rate was 1.0. | The intent guard stopped the LLM and TTS stages. |
| English, five seconds, 2026-12-08 12:46:05 UTC | Chrome on Windows, WebM/Opus, 5.015 s | Groq HTTP 200 in 0.734 s. Detected English. The segment scored `no_speech_prob=0.023` and `avg_logprob=-0.622`. The transcript was a personal status statement and had no chart intent. | LLM and TTS skipped. |

Microphone capture, format, the Groq response and rejection of off-script speech were verified in the three runs. The 100% word error rates compare these transcripts to the exact chart reference sentence. A run with the reference sentence is needed to assess its transcription accuracy and measure playback.

## Fish Audio settings

Verified using short synthetic requests to `fish-audio/s2.1-pro-free:free` and `fish-audio/s3-pro:free` through OpenRouter, routed to Fish Audio only.

| Request | S2.1 Pro Free | S3 Pro Free |
| --- | --- | --- |
| MP3 with the `voice` field omitted, `instructions` and `speed: 1.0` | HTTP 200, `audio/mpeg`, generation ID present | HTTP 200, `audio/mpeg`, generation ID present |
| `voice: "default"` | HTTP 400 | HTTP 400 |
| PCM with `voice` omitted | HTTP 200, `audio/pcm` | HTTP 200, `audio/pcm` |
| `timestamp_granularities: ["word"]` | HTTP 200, JSON with base64 audio and six word entries | HTTP 200, JSON with base64 audio and six word entries |

Use the provider-selected voice by omitting `voice`. Keep the normal playback request in MP3 mode with timestamps omitted. The requests establish accepted fields and response shapes. The effect of varying speech rate, custom voice references, model-specific style behavior, ignored sampling fields and latency percentiles were outside this test. OpenRouter documents Fish inline bracket instructions and multi-speaker support across compatible Fish models. The owner's S3-only characterization of those features was not verified. [OpenRouter TTS guide](https://openrouter.ai/docs/guides/overview/multimodal/tts) · [S2.1 Pro Free](https://openrouter.ai/fish-audio/s2.1-pro-free:free) · [S3 Pro Free](https://openrouter.ai/fish-audio/s3-pro:free)

## Owner approval and provider terms

The owner approved production use of OpenRouter models, allowed the documented provider training use, and approved the minors policy. Approval of the policy is recorded in the counsel package. Public minors access still requires a tested parental consent workflow and counsel approval. Keep personal information out of provider prompts and synthesized replies.

OpenRouter requires compliance with the applicable model terms. Both configured NVIDIA free Nemotron endpoints link to the NVIDIA API Trial Terms. The published §1.4 limits trial use to internal testing and evaluation and requires a separate subscription for production use. The owner approval is filed. The production route authorization is still open. [OpenRouter terms](https://openrouter.ai/terms) · [NVIDIA API Trial Terms](https://assets.ngc.nvidia.com/products/api-catalog/legal/NVIDIA%20API%20Trial%20Terms%20of%20Service.pdf)
