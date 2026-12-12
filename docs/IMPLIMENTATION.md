# IMPLIMENTATION.md — Build Plan with Prerequisites & Gates

**How to use:** Work phases in order. A phase starts only when all **Prerequisites** are met and is complete only when every **Gate** item passes. Tick boxes and record evidence (report link / test name). Trading behaviour = `RULE.md`; architecture = `TECHINCALS.md`.

## Status tracker
| Phase | Status | Gate passed on |
|---|---|---|
| 0 Foundation & Decisions | ✅ Complete | 2026-12-08 |
| 1A Google Login & Onboarding | ✅ Complete · device checks accepted by the owner | 2026-12-08 |
| 1B Server Pricing & Charts | Live charts verified · Binance cooldown blocks Render history retest | |
| 1C Trading Engine, Portfolio & Offline Watcher | [Deployed · live recovery and latency checks open](#phase-1c--trading-engine-portfolio--offline-watcher) | |
| 1D Guardrails, Privacy Ops & MVP Release | [Deployed for testing · MVP release checks open](#phase-1d--guardrails-privacy-ops--mvp-release) | |
| 2 Learning Layer | ☐ | |
| 3 AI Voice Agent | ☐ | |

## Universal gate (every phase, in addition to its own)
- [ ] CI green: tests, lint, typecheck
- [ ] Lighthouse CI (mobile): LCP ≤ 2.5 s, CLS ≤ 0.1; static-shell TTFB ≤ 300 ms
- [ ] No secrets in repo or client bundle (gitleaks + build-output grep)
- [ ] Works at 360 px and ≥ 1280 px; keyboard navigable
- [ ] Docs updated (`TECHINCALS.md` / `RULE.md` when behaviour changes)
- [ ] Free-tier budgets checked: Neon CU-hours this month, Render instance hours

---

## Phase 0 — Foundation & Decisions
**Prerequisites**
- Free accounts (access confirmed by the owner; OpenRouter and Groq access previously recorded): Cloudflare, **Neon**, **Render**, Google Cloud (OAuth client), OpenRouter (LLM + Fish Audio TTS), **Groq (speech-to-text)**, GitHub, two free uptime-pinger services.
- The owner confirmed that the current Markdown documents replace `plan.docx` and `Teck_Stack_Guide_Line.docx` for the prerequisite. Review baseline: the current Markdown documents, including `RULE.md`.

**Tasks**

Local Phase 0 implementation evidence: web build/typecheck, 5 API tests, Ruff, mypy, and offline Alembic SQL through 0003 passed. The Render blueprint, Lighthouse and secret-scan jobs, Contact/Report route and form, feature flag migration and startup checks, and Google/Binance probes are in the workspace. [Staging CI applied and verified 0003_support_requests](https://github.com/karan-bhargava20/Demo-Trading-Website/actions/runs/47936602395). Google probe: `uv run --locked python -m app.probe_google` from apps/api with the client ID supplied. Binance probe: `python -m app.probe_binance` from the API runtime in Singapore.


The latest deployed foundation and CI results are recorded below. The evidence checklist tracks each remaining live verification separately.

- [x] 0.1 Monorepo scaffold (`apps/web`, `apps/api`, `config`, `migrations`), pre-commit hook configured locally (`.githooks/pre-commit`)
- [x] 0.2 `.env.example` with variables from TECHINCALS §13; `.env` ignored
- [x] 0.3 CI: lint, typecheck, tests, Lighthouse CI, gitleaks, Alembic migration check. [Passing CI run](https://github.com/karan-bhargava20/Demo-Trading-Website/actions/runs/47953586397).
- [x] 0.4 **Neon:** create project, roles (`app_owner`, `app_user_ops`, `app_server_ops`), pooled + direct URLs; run migrations from CI (direct URL); enable a staging **branch**. Owner-run evidence (2026-12-08): `alembic current` against the configured Neon connection returned `0001_baseline (head)`. Owner reports Risk-Free-Desk / staging / neondb, with public.alembic_version at 0001_baseline. Owner-provided SQL output shows both runtime roles have USAGE without CREATE on public, and all three roles report false for SUPERUSER, CREATEROLE, CREATEDB and BYPASSRLS. The [staging database audit](https://github.com/karan-bhargava20/Demo-Trading-Website/actions/runs/47953434615) verified 0003_support_requests at head, effective Phase 0 schema/table privileges, and the disabled minors flag with an empty reference. Contact/Report exercised the Render runtime connection. Owner verified pooled staging sign-in to neondb for app_server_ops and app_user_ops. Both returned the expected role and SELECT 1. Profile column grants are tested in Phase 1A. The owner refreshed the private staging credential and the subsequent load smoke test verified both pooled connections (see 0.10). The [staging migration CI run](https://github.com/karan-bhargava20/Demo-Trading-Website/actions/runs/47932639043) succeeded and confirmed all migration heads. Use the manual Staging migrations workflow with DATABASE_URL_DIRECT scoped to the GitHub staging environment.
- [x] 0.5 **Render:** deploy FastAPI (**region Singapore**) with `/healthz` (no DB call) and a WebSocket echo; Cloudflare Pages deploy of the web shell. Live evidence (2026-12-08): [Pages](https://riskfree-desk.pages.dev) serves the shell and its bundle points to Render. [Render health](https://riskfree-desk-api.onrender.com/healthz) returned status ok; WebSocket echo round-trip passed. After the Render CORS setting was updated, the Pages-origin preflight passed and Contact/Report returned HTTP 201 (test ID: 7d368a23-f3f6-449c-abaf-555728195709).
- [x] 0.6 **Keep-awake and recovery — accepted for Phase 0 by the owner.** The cron-job.org history, observed Render recovery and deployed HEAD/GET fix passed. The controlled idle drill and UptimeRobot post-fix monitor history have no recorded results. [Pinger report](phase-0-verification.md#pinger-evidence-2026-12-08)
- [x] 0.7 **Binance reachability from Render Singapore (RULE R-38):** with `PHASE0_BINANCE_PROBE=1` on 2026-12-08, container `b8f7x` logged success for `bookTicker` and `klines` on `data-api.binance.vision` and for the Binance kline WebSocket at 04:12:51 PM. Startup completed at 04:13:04 PM. The earlier `api.binance.com` test returned HTTP 418. The public market-data fallback satisfies the gate. [Exact startup log lines](phase-0-verification.md#binance-startup-probe)
- [x] 0.8 **Google OAuth client and live sign-in passed.** The owner completed sign-in from `https://riskfree-desk.pages.dev/phase0-google`, and the open Chrome page showed **Google ID token verified.** Render and Pages matched the private local client ID. A follow-up empty POST returned HTTP 404, confirming the temporary verifier was closed. [OAuth evidence](phase-0-verification.md#google-oauth-configuration)
- [x] 0.9 **AI/voice smoke tests (pre-sprint) = tests T4 + T5:** from the backend, (a) **Groq STT:** send Hindi, English and Hinglish sample clips (webm/opus from Chrome, mp4/aac from Safari, 5 s and 25 s) to `whisper-large-v3` `/audio/translations`; record the English text, `no_speech_prob`/`avg_logprob`, latency, rate-limit headers, daily audio-second limits and the 10 s minimum; test a silent clip (hallucination check); confirm `whisper-large-v3-turbo` cannot translate; (b) **LLM:** run the two-call reasoning script (second call passes `reasoning_details` back unmodified) against the **primary** `nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free` and **backup 1** `nvidia/nemotron-3.5-super-vl:free`; also image input, a tool-call round trip (record tool-error rate), failover with `reasoning_details` stripped, empty-completion behaviour, reasoning on vs off latency; (c) **TTS:** Fish Audio `fish-audio/s2.1-pro-free:free` (English and Hindi text; `voice` parameter; audio Content-Type check; `X-Generation-Id`), and `fish-audio/s3-pro:free` as optional fallback; (d) end-to-end **time-to-first-audio**; (e) browser matrix for `MediaRecorder` + mic; (f) data-terms review is its own gated task — see **0.14**. *(The supplied LLM sample omits the `Authorization` header on its second request — our client always sends one shared header set.)* **Phase 0 owner acceptance:** the available provider report is sufficient for this phase. The browser matrix and remaining unmeasured criteria below are retained for the later voice gate.
- [x] 0.10 **Neon pending-order smoke test (10 minutes, owner-approved):** Both staging pooled runtime roles connected, one simulated pending-order reconciliation ran, and zero application rows were written. Owner-run result: `pending: 10 min, 1 reconciles, 0 application rows written`. Recorded pre-test total: 0.6 CU-hours since Dec 1, with Render suspended. The owner waived the monthly CU-hour projection for Phase 0.
- [x] 0.11 **D5 scope lock — APPROVED by owner (2026-12-03):** Phase 1 = Candlestick + Line, Trend/Horizontal/Vertical lines, R:R overlay; all else Phase 2.4. Recorded as ADR-014.
- [x] 0.12 **D2 minors policy — accepted by the owner.** Staging has minors access disabled. [Learning simulator notices and minors policy](phase-0-minors-consent-draft.md)
- [x] 0.13 Design tokens, light/dark theme, app-shell skeleton. Web production build passed with theme tokens.
- [x] 0.14 **Voice privacy baseline (ADR-020) — accepted by the owner.** The owner reported Groq Global and Inference APIs ZDR enabled, with Batch and Fine-tuning off. The owner recorded provider training use for OpenRouter, NVIDIA and Fish Audio and accepted their terms. Local test flag references are set. [Groq Services Agreement](https://console.groq.com/docs/legal/services-agreement)
- [x] 0.15 **Support contact — mailbox deferred (owner will create later):** the in-app Contact/Report form writes to `support_requests` and returned HTTP 201 from Pages (see 0.5). The owner-reviewed legal copy names the in-app form. Set `SUPPORT_EMAIL` when the owner creates a mailbox.
- [x] 0.16 **OpenRouter settings — accepted for Phase 0 by the owner.** The workspace logging-off screenshot is filed. The owner approved OpenRouter and NVIDIA training use and waived the separate account Privacy screenshot for this phase. The NVIDIA free calls omit `provider.zdr=true`. [Workspace screenshot](proofs/openrouter-privacy-2026-12-07.png)
- [x] 0.17 **D9/D10 decision — accepted by the owner.** The owner approved OpenRouter models for production and provider training use. Public AI still needs a written production sign-off and provider-authorized production routes. The configured NVIDIA free routes link to trial terms with an internal-use limit in §1.4.
- [x] 0.18 **Feature flag implementation:** migration `0002_feature_flags` seeds `voice`, `minors` and `public_ai`. The ignored local config uses `LOCAL-DEV-TEST-01/02/03`. Startup tests cover all three local references being forced off in staging and production, missing references, and explicit voice/AI kill switches. [Release flag rules](RULE.md#16-ai-agent-trading-rules-phase-3)

**Live verification update (2026-12-08)**

- **PASS (local)** — 14 API tests, Ruff, mypy and the TypeScript/Vite production build. The empty-reply test injects two empty primary completions, observes one retry with reasoning disabled, then checks the backup receives the conversation with reasoning details removed. Explicitly disabling voice or public AI overrides a signed database flag. The ignored local flag file contains the three local references with all features disabled.
- **PASS (reasoning on), mixed result (reasoning off)** — Six live strawberry-fixture requests returned HTTP 200. With reasoning on, both models passed the answer and continuation checks. Primary full-response times were 2.31 s and 3.25 s, backup times were 1.25 s and 2.75 s. With reasoning off, the primary failed the answer check in 0.94 s and the backup passed in 0.55 s. No rate-limit headers were returned. This is one sample per condition.

- **PASS — deployment and CI.** Commit `730937f` reached main. GitHub Actions passed API tests, lint, mypy, offline migration SQL, the web build, Lighthouse and secret scanning. [CI run](https://github.com/karan-bhargava20/Demo-Trading-Website/actions/runs/48038367521)
- **PASS — deployed OAuth wiring and Google sign-in.** The Pages probe returned HTTP 200, and the owner completed a real Google popup sign-in. The open Chrome page displayed **Google ID token verified.** The verifier returns only status. A follow-up empty request returned HTTP 401, which confirms the probe was still open at the time of the check. [Pages probe](https://riskfree-desk.pages.dev/phase0-google)
- **PASS — provider configuration and default speech requests.** The private LLM_MODELS list matches the two verified models in order. Fish S2.1 returned HTTP 200, nonempty audio with an audio MIME type, and an X-Generation-Id header for English and Hindi synthetic text. The requests omitted the optional voice ID. An explicit voice value of `default` returned HTTP 400. The speech-model metadata lookup at the tested free model path returned HTTP 404. Keep the optional ID unset pending a supported voice ID. These tests measure the provider response; human playback and browser fallbacks are pending.
- **BLOCKED — management access:** The private environment contains GOOGLE_CLIENT_ID but no NEON_API_KEY, RENDER_API_KEY, UPTIMEROBOT_API_KEY or CRON_JOB_API_KEY. No monitoring or recovery action was taken.


- **BLOCKED — signed-in dashboards:** Fresh Computer Use inventory detected the running Windows Chrome window but returned no browser sessions or tabs and reported "The browser access host is unavailable." The desktop helper process was running. This does not establish an authenticated tab connection. The previous native URL-detection fallback was not repeated. No dashboard settings were changed, no monitoring was paused, and no service was restarted. Use the official ChatGPT Chrome extension and attach a dashboard tab through @Chrome or the attachment menu in a supported ChatGPT surface before retrying.
- **PASS — Google client ID configuration:** The private local, published Pages and live Render audience values match. The successful popup and server verification exercised the Pages origin.


- [Verification runbook](phase-0-verification.md) and [learning simulator notices](phase-0-minors-consent-draft.md).
- Phase 0 failover probe injected HTTP 429 for the primary LLM after real primary reasoning history was obtained. The live backup returned HTTP 200 and retained the requested number; the probe verified that primary reasoning_details was stripped and model order was correct. Injected Fish S2.1 HTTP 429 reached live S3, which returned HTTP 200 audio in 0.33 s to first bytes. Four automated probe tests cover history preservation, both LLMs unavailable, JSON 200 fallback and both TTS models unavailable. These checks exercise the Phase 0 probe, while the production breaker and browser fallback remain Phase 3 work.
- One synthetic provider voice chain reached first audio bytes in 1.62 s (STT 0.61 s, complete LLM reply 0.55 s, TTS first bytes 0.47 s). The follow-up streaming run reached first bytes in 2.36 s (STT 0.62 s, LLM first text 0.47 s, LLM full reply 0.52 s, TTS first bytes 1.22 s). Browser recording, playback and p75 are unverified.
- Hinglish isolation: on the same synthesized short “Chart kholo” sample, Groq transcription and translation both retained “chart” and omitted a recognized action in raw output. The segment filter did not remove it and intent validation was unchanged. First observed loss is upstream of translation and intent extraction, at the synthetic audio/recognition boundary. Provider language metadata was inconclusive. A separately synthesized longer mixed-language sample passed both paths, including symbol, timeframe, chart and action. Browser speech samples are still required to distinguish fixture pronunciation from recognition sensitivity.
- **PASS — observed Render instance recovery.** The owner supplied shutdown and startup logs for `z24p6` and `b8f7x`. From the shutdown line, the new container initialized in 65 s and the first healthy GET arrived in 79 s. Successful GETs continued for 5 min 10 s. External HEAD probes returned HTTP 405. [Render log extract](phase-0-verification.md#render-evidence-2026-12-08)


- Authenticated dashboard access remains blocked. Outstanding dashboard evidence includes both pingers' settings and histories, the controlled drill steps, Neon Monitoring deltas, Google OAuth settings and provider privacy controls.
- Live provider probe: uv loaded the private environment and ran the synthetic requests in app.probe_phase0_ai. Both approved Nemotron models returned HTTP 200 and passed same-model reasoning continuation, image color identification, and validated tool-call round-trip. The primary-history test against the backup passed after removing reasoning_details. Chat responses took 0.39–1.72 s per request in this sample; no rate-limit headers were observed. The follow-up above covers injected provider failures. The browser matrix remains open.
- Fish Audio S2.1 Pro Free and optional S3 Pro Free each returned nonempty HTTP 200 audio payloads (1.44 s and 0.66 s). Groq whisper-large-v3 translations returned HTTP 200 for five seconds of silence (0.78 s), and the documented quality filter rejected the silence. Groq rejected the whisper-large-v3-turbo translations request with HTTP 400 (0.83 s), as expected. Synthetic English passed the initial intent check; longer Hindi passed the retest with domain hints and quality filtering. Both Hinglish attempts returned HTTP 200 but failed the expected intent check. Synthetic samples do not cover the required browser recordings, 5 s/25 s language matrix or end-to-end first-audio timing. The Phase 0 T4/T5 gate remains open.
- Private environment check: OPENROUTER_API_KEY, GROQ_API_KEY and GOOGLE_CLIENT_ID present. The previously filed OpenRouter Observability screenshot hash matched PLANS.md; it covers logging only. Account-specific OpenRouter Privacy and Groq ZDR evidence remain open.
- Neon: existing pooled login and 10-minute workload results remain accepted. A fresh monthly projection requires timestamped compute usage; the 0.6 CU-hour cumulative reading is not a workload delta.
- **PASS — owner review of the simulator notices and minors policy.** [English and Hindi disclaimer, privacy and AI disclosures](phase-0-minors-consent-draft.md)

**Phase 0 evidence checklist**

The owner accepted the existing monitoring, Neon and AI/voice evidence and approved the learning simulator notices and minors policy for Phase 0.

- [x] Repo scaffold, local dependency setup and public environment template. The private environment and local flags are ignored.
- [x] API tests, Ruff, mypy and TypeScript/Vite build. Twenty-one current local API tests passed. GitHub Actions also passed for the deployed HEAD fix, including offline migration SQL, Lighthouse and gitleaks. [Deployed fix CI](https://github.com/karan-bhargava20/Demo-Trading-Website/actions/runs/48044757175)
- [x] Local web output check for credential material and server-only names. CI now runs the same check on its build output.
- [x] Browser layout and keyboard check passed on the live Pages site at 360 px and 1280 px in Chrome responsive mode. Contact/Report opened by keyboard and each field and the Send report button were reachable with visible focus. The Google test button rendered at both widths. [Browser verification](phase-0-verification.md#browser-layout-and-keyboard)
- [x] Live Pages shell, Render HTTP 200, WebSocket echo and Contact/Report HTTP 201. See 0.5.
- [x] Published pinger plan capability and Render idle policy checked. [Verification steps and sources](phase-0-verification.md#render-and-pingers)
- [x] Render instance shutdown and recovery observed. Container initialized after 65 s, first healthy GET after 79 s, and HTTP 200 continued for 5 min 10 s. [Render log extract](phase-0-verification.md#render-evidence-2026-12-08)
- [x] cron-job.org owner-reported GET history passed. More than 45 consecutive HTTP 200 checks at five-minute intervals.
- [x] HEAD compatibility regression passed locally and on Render. Commit `e112ad9` restored HEAD 200 while GET still returned HTTP 200 and `{"status":"ok"}`.
- [x] Monitoring accepted for Phase 0. The owner waived the UptimeRobot post-fix history, pinger timing and restoration evidence, and the remaining controlled-drill records. Those observations have no recorded results.
- [x] Binance WebSocket received a live tick in Render Singapore. See 0.7.
- [x] Binance REST `bookTicker` and `klines` passed from Render Singapore using `data-api.binance.vision`.
- [x] Neon staging migration and privilege audit passed. Both pooled runtime roles authenticated and completed `SELECT 1`. See 0.4.
- [x] Neon 10-minute workload passed with one reconciliation and zero application rows written. UTC window logging and the calculation procedure are ready. See 0.10 and the [Neon runbook](phase-0-verification.md#neon-usage-and-projection).
- [x] Neon accepted for Phase 0. The owner waived the remaining usage evidence. Monthly Neon CU-hours and Render instance hours have no recorded measurements for this gate.
- [x] Pages OAuth probe and Render verifier deployed. After the owner confirmed configuring all three environments, the live Pages bundle was rechecked and matched the local client ID. Render health returned HTTP 200 and the verifier's CORS header matched the Pages origin.
- [x] The live staging verifier's configured Google audience matches the deployed Pages client ID and private local configuration.
- [x] Owner completed a live Google sign-in from the authorized Pages origin. Chrome showed **Google ID token verified.**
- [x] Temporary OAuth verifier closed. A credential-free POST with the Pages origin returned HTTP 404.
- [x] AI provider smoke checks passed for live reasoning continuity, image input, validated tool calls and forced LLM failover. `LLM_MODELS` matches the approved order. See the live results for the mixed reasoning-off outcome.
- [x] Voice provider smoke checks passed for Groq silence filtering, English and Hindi synthetic fixtures, Fish audio output, Fish failover and synthetic provider timing. See the live results for the mixed Hinglish outcome.
- [x] Phase 0 browser voice harness. Automated tests cover foreign origins, unsupported audio, withheld LLM/TTS requests on silence or missing intent, fixed synthetic inputs to LLM/TTS, and fallback from a JSON TTS response to audio.
- [x] AI and voice accepted for Phase 0. The owner waived the remaining browser speech and playback evidence, p75 first-playable-audio result and explicit Fish voice ID for this phase.
- [x] OpenRouter workspace logging-off evidence. Recomputed the screenshot SHA-256 and matched it to the recorded digest. [Privacy evidence](PLANS.md)
- [x] Provider privacy evidence accepted for Phase 0. The owner waived further account screenshots. The OpenRouter account Privacy setting and Groq account-specific ZDR screenshot have no independently verified result on file.
- [x] D5 owner approval and D9/D10 owner acceptance recorded.
- [x] Owner reviewed the English/Hindi disclaimer, privacy and AI/voice notices, and minors policy. The staging minors flag was verified disabled.

**Gate**
- [x] Web and API deployed from the GitHub repo; Neon migrated via CI. Pages shell and API origin verified, Render `/healthz` 200 and WebSocket echo passed, Contact/Report returned 201, and staging audit confirmed `0003_support_requests` at head.
- [x] Binance fallback host `data-api.binance.vision` served `bookTicker` and `klines` from Render Singapore. [Owner-provided startup evidence](phase-0-verification.md#render-evidence-2026-12-08)
- [x] **T4/T5 evidence accepted for Phase 0 by the owner.** The provider report is filed and `LLM_MODELS` matches the verified order. Full browser and production tests remain in the Phase 3 gate.
- [x] **Neon evidence accepted for Phase 0 by the owner.** The monthly projection below 100 CU-hours was waived for this gate. Any later phase that prescribes a Neon projection still needs its own evidence.
- [x] **D5 approved and D2 accepted for Phase 0.** ADR-014 records the chart scope. The staging minors flag is disabled.
- [x] **0.14–0.18 evidence accepted for Phase 0 by the owner.** Workspace logging evidence, D9/D10 acceptance and fail-closed flag tests are on file.
- [x] Baseline Lighthouse mobile LCP ≤ 2.5 s. [Passing CI assertions](https://github.com/karan-bhargava20/Demo-Trading-Website/actions/runs/47953586397).

---

## Phase 1A — Google Login & Onboarding
**Prerequisites**
- Phase 0 gate passed; Google OAuth client working; roles and pooled DB URL in place.

**Tasks**
- [x] 1A.1 **Migration:** `users`, `profiles`, `sessions`, `consents`, `parental_consents`, `wallets`, `notifications`, `usage_events`, `usage_counters`, `feature_usage` (TECHINCALS §6). Migration `0004_google_onboarding` also adds the initial-credit ledger and age-block deletion records.
- [x] 1A.2 **Least-privilege DB:** `app_user_ops` gets `SELECT` on scoped rows + **column-level `UPDATE (display_name, avatar_url, language, ui_mode)`** on `profiles`; RLS on user tables via `app.user_id`; sensitive changes only through `SECURITY DEFINER` functions (`fn_ack_disclaimer`, `fn_complete_onboarding`, `fn_set_age_bracket`, `fn_set_consent_status`) granted to `app_server_ops`.
- [x] 1A.3 `POST /api/auth/google`: verify Google ID token (signature, `aud`, `iss`, `exp`, `email_verified`); upsert user by Google `sub`.
- [x] 1A.4 **First-login transaction:** take the advisory lock for Google `sub` before the user upsert, create the profile and active wallet idempotently, and insert the ₹5,00,000 ledger credit only when the wallet is created. Local database tests cover concurrent logins and rollback before wallet creation. The pooled Neon gate is tracked below.
- [x] 1A.5 Sessions: 15-min access JWT + rotating refresh token (stored hashed in `sessions`, httpOnly `Secure` cookie, `SameSite=None` on cross-site API); `POST /api/auth/refresh`, `/logout`; Google One Tap is available when cookie refresh is unavailable. See the Apple Device Check for the owner's acceptance of the Safari verification status.
- [x] 1A.6 Login page (value prop above the fold, Google button).
- [x] 1A.7 **Onboarding gate (desktop modal + mobile full-screen, state saved server-side):**
  - Step 1: IMPORTANT disclaimer (EN + HI), the in-app **Contact / Report** form (no support mailbox exists yet), **"I Agree & Continue"** → `fn_ack_disclaimer(version)`
  - Step 2: "Welcome <name> — your free account is ready"; experience, language, age bracket → `fn_complete_onboarding`
  - Step 3: "VIRTUAL PAPER" badge, ₹5,00,000 shown, Simple/Advanced cards, ✓ on selection, **Start trading** only after selection → `ui_mode`
- [x] 1A.8 **Age gating:** `under 15` → friendly stop; `15–17` → while **`MINORS_ENABLED=false`** (default) show "RiskFree Desk isn't open to under-18s yet". In both cases the account created at first login is **purged immediately** (`fn_purge_age_blocked`: users, profiles, wallet, ledger, sessions; hashed marker in `deletion_ledger`; anonymous counter only). Parent-email confirmation, pending onboarding and Simple-only mode are implemented behind the flag and verified locally with a simulated email provider. Actual delivery and the approved sign-off are prerequisites to enabling access.
- [x] 1A.9 `PATCH /api/me` accepts **only** `display_name`, `avatar_url`, `language`, `ui_mode` (`extra="forbid"`); uses the pooled `app_user_ops` connection.
- [x] 1A.10 Route guards: unauthenticated → login; incomplete gate → resume at the stored step.
- [x] 1A.11 i18n scaffolding (EN/HI) for gate strings.
- [x] 1A.12 Usage events: record `login`, `onboarding_step`, `mode_selected` into `usage_events`.

**Implementation evidence.** The web build, Ruff and mypy passed. Playwright with mocked Google and API responses passed at 360 px and 1280 px. The original login suite ran 200 rounds each for two requests with the same test token, two with different signed test tokens, and 20 with different signed test tokens on disposable PostgreSQL. Each round had one user, one profile, one active wallet and one ₹5,00,000 initial credit. A forced mid-login failure rolled back the user insert. Dropping the partial unique index caused login to fail, and the fixture restored it. Tests also passed for session rotation, logout, safe profile edits, blocked-age purge and disclaimer re-acknowledgement. The guardian flow tests described below now run against migration `0005_guardian_consent`.

**Staging migration evidence.**

- [x] **Step 1.1 — backup.** The owner created `staging-backup-0004` from the `staging` branch before migration, with expiry set to Never. The owner reports that the production branch was untouched. [Neon branches](https://console.neon.tech/app/projects/sweet-breeze-74194445/branches?database=neondb)
- [x] **Step 1.2 — migration.** The owner ran Alembic on `staging` and confirmed `0004_google_onboarding (head)`. The SQL Editor showed the Phase 1A schema and RLS in `neondb.public`. [Staging SQL Editor](https://console.neon.tech/app/projects/sweet-breeze-74194445/branches/br-super-bird-bis7p6ot/sql-editor?database=neondb&schema=public&table=profiles)
- [x] **Step 1.3 — read-only pooled staging audit.** Both runtime roles authenticated to the known staging endpoint. The catalog showed 16 public tables, 14 RLS-enabled tables and 12 policies. Both wallet uniqueness indexes exist, and the minors flag is disabled. All ten authentication and onboarding routines are owned by `app_owner`, use `SECURITY DEFINER` with `search_path=pg_catalog`, and grant execution to `app_server_ops`. `app_user_ops` lacks execution on these routines and RLS bypass. Its effective profile UPDATE grant covers exactly `display_name`, `avatar_url`, `language` and `ui_mode`, and it cannot select session refresh hashes. The user-table policies scope ownership to `app.user_id`. Ledger visibility follows the wallet policy and the support policy permits anonymous inserts. The pooled role cannot read `alembic_version`, so the revision above is the owner's Alembic evidence.

**Staging app deployment.**

- [x] **Step 1.4 — Render.** Phase 1A routes appear in the live API schema and `/healthz` returned HTTP 200 after commit `37b9392`. [Render API schema](https://riskfree-desk-api.onrender.com/openapi.json)
- [x] **Step 1.5 — Cloudflare Pages.** The live `/login` bundle contains the Phase 1A login flow and Google Identity Services. GitHub Actions passed for the deployment commit. [Pages login](https://riskfree-desk.pages.dev/login) · [CI run](https://github.com/karan-bhargava20/Demo-Trading-Website/actions/runs/48081243168)
- [x] **Step 1.6 — login readiness.** After the owner saved the missing Render settings, the invalid Google fixture returned HTTP 401 `GOOGLE_LOGIN_FAILED` and the anonymous profile request returned HTTP 401. The Pages-origin PATCH preflight and Render health returned HTTP 200. The live response allows the Pages origin with credentials. The personal Google onboarding test and verification of the authenticated database path are next.

**Google sign-in follow-up (2026-12-08).** The owner observed `/api/auth/refresh` returning HTTP 401 on `/login`, followed by a Google FedCM `NetworkError` and a "User declined or dismissed prompt" cooldown. A 401 is the expected refresh response when there is no valid app session. The frontend was automatically invoking One Tap after every such response. Commit `80e54d8` limits that automatic prompt to a browser that has previously completed an app session; a new visitor uses the visible Google button. The session hint stores only a boolean, is cleared on logout and age-block purge, and never stores credentials. TypeScript, the production web build, four Playwright tests on installed Chrome (mobile and desktop), and [CI run 48110483896](https://github.com/karan-bhargava20/Demo-Trading-Website/actions/runs/48110483896) passed. The live Pages bundle `/assets/index-BcfrLmK5.js` contains the session hint, confirming deployment.

**Live sign-in and age gate.** The owner reused the same Google account and saw “RiskFree Desk isn’t open to under-18s yet.” after selecting both `under 15` and `15–17`, matching R-131. The browser also reported a refresh 401 and a Google popup COOP warning. The live Pages `/login` response returned HTTP 200 and carried no COOP header. The warning did not prevent the owner from reaching the age question. A later read-only check of the owner's open Chrome tab confirmed the live Pages dashboard showed **VIRTUAL PAPER** and **₹5,00,000** in virtual funds after onboarding. No credentials were read or recorded.

**Staging database follow-up.** Using synthetic accounts and the confirmed Neon staging pooler, the API harness rejected protected profile fields and resumed onboarding from a second authenticated session. The disclaimer appeared again only after its stored version was changed. Both age brackets were checked against the staging purge function in a rolled-back transaction. The user, profile, session, wallet, ledger, consent and usage-event rows were absent after each purge. The database denied an attempt to enable minors without a sign-off, and the live flag was still off. The staging schema has no structured phone or full birth-date columns.

**Staging T1.** Passed 200/200 rounds in each of the three Phase 1A concurrency cases: two identical signed test tokens, two distinct signed test tokens, and a burst of 20 distinct signed test tokens for the same synthetic Google subject. All 4,800 successful login responses used one consistent wallet per round. Each round also verified one user, one profile, one active wallet, one `initial_credit` entry and ₹5,00,000. Connection failures interrupted earlier runs. The tests resumed the remaining rounds with reconnects and one 20-request burst at a time, then verified zero synthetic accounts remained. The unique-index and advisory-lock mutations were run only on disposable local PostgreSQL.

**Guardian confirmation implementation.** All 42 API tests passed on disposable PostgreSQL 17 at migration `0005_guardian_consent`. The guardian test covered delivery failure with rollback, email and token hashes, the resend delay, rejected expired and reused links, and Simple-only access after explicit confirmation. Login, refresh and disclaimer requests were also tested together, and a rollback-only mutation verified that removing the advisory lock disabled the lock assertion. Six Playwright tests passed at mobile and desktop sizes on installed Chrome, including explicit consent. Brevo HTTPS is the selected transport because Render Free blocks standard SMTP ports. Actual delivery requires a verified sender and server environment variables `PARENTAL_EMAIL_API_KEY` and `PARENTAL_EMAIL_FROM`. Staging and production minors access stays disabled under the existing sign-off rule. See [authentication and session design](TECHINCALS.md#4-auth--sessions-google-only).

**Step 1.7 — guardian deployment.** Commit `c0245db` passed [CI](https://github.com/karan-bhargava20/Demo-Trading-Website/actions/runs/48117643086). The known direct staging endpoint advanced from `0004_google_onboarding` to `0005_guardian_consent (head)`. Only `app_server_ops` can execute guardian confirmation among the runtime roles. `app_user_ops` cannot read the confirmation hash. Pages served the guardian UI bundle, Render served the guardian route and healthy status, and the live confirmation endpoint returned HTTP 403 `MINORS_DISABLED` with the staging flag off.

**Gate**
- [x] E2E (Playwright, mobile + desktop): Google login (mocked) → gate steps 1–3 → dashboard shell; navbar shows **₹5,00,000** from the first-login wallet. Tests also cover resume from a second page, Hindi and sign-out. The live adult flow was verified on the owner's signed-in Chrome tab with the same balance.
- [x] **T1 Phase 1A login races:** Two requests with identical tokens, two with distinct tokens and 20 concurrent requests passed 200 rounds each on the Neon pooled URL. Every round left exactly one user, profile, active wallet and initial credit with a balance of ₹5,00,000 before cleanup. Local mutation checks passed. The Appendix A case involving wallet reset depends on its later implementation.
- [x] **Privilege tests:** The deployed API returned HTTP 200 to the synthetic staging session, rejected ten protected profile fields with HTTP 422, and accepted a safe display-name update. The synthetic profile and session were removed. Local PostgreSQL denied restricted edits as `app_user_ops`, and the staging audit confirmed the effective column grants.
- [x] RLS test: user A cannot read/write user B's rows. The staging pooled test seeded two synthetic accounts, checked ownership across all 11 user-scoped tables, and confirmed a safe-field update could not modify the other profile.
- [x] Disclaimer acceptance persists from mobile to desktop and desktop to mobile. Both directions passed in separate Chrome contexts with 360 px and 1280 px viewports, using the actual API and disposable PostgreSQL with fixture Google sign-ins. The staging API harness also verified that notice re-acknowledgement is required after the stored version changes.
- [x] `under 15` and `15–17` are blocked and purged while `MINORS_ENABLED=false`. Live UI, local API and staging purge evidence are recorded above. The staging DB rejected an enable without `signoff_ref`. The flag tests verify the API keeps missing or invalid sign-offs disabled.
- [x] Data minimisation review: the Phase 1A forms and Google claim handling use the planned account fields. The staging schema contains no structured phone or full birth-date columns. Age is stored as a bracket.
- [x] **Mobile Testing** — The owner accepted the existing evidence on 2026-12-08. Hindi onboarding passed in Windows Chrome at mobile and desktop viewports. The owner waived the separate Android device check.
- [x] **Apple Device Check** — The owner accepted the existing evidence on 2026-12-08. [WebKit on macOS 15 Intel](https://github.com/karan-bhargava20/Demo-Trading-Website/actions/runs/48125278121) passed Hindi onboarding. The owner waived separate iOS rendering and real-device Safari session checks.

---

## Phase 1B — Server Pricing & Charts
**Prerequisites**
- Phase 1A gate passed; **D5 approved 2026-12-03 (ADR-014)**
- `config/instruments.yaml` drafted; Lightweight Charts v5 (plugin/primitive API) confirmed

**Tasks**
- [x] 1B.1 Navbar: logo · user name · virtual money (Equity) from `GET /api/portfolio`
- [x] 1B.2 Sidebar instrument list (search, categories, favourites; drawer/bottom sheet on mobile)
- [x] 1B.3 `GET /api/candles` — yfinance in threadpool (stocks/forex), Binance klines (crypto) via ordered base list; TTL cache, coalescing, backoff
- [x] 1B.4 Client cache in `sessionStorage` (versioned keys, size cap)
- [x] 1B.5 **`PriceService.get_execution_quote(symbol)`** — **server-side only**: crypto → Binance REST `bookTicker` at request time (timeout 2 s, ordered bases, age ≤ 2 s); yfinance assets → server cache, refreshed on demand if older than 5 s; returns bid/ask/last/age; failure → `PRICE_UNAVAILABLE`. The strict market-order input has no market-price field.
- [x] 1B.6 Broadcaster: one task per active symbol (yfinance assets), bounded micro-ticks, stop at 0 subscribers
- [x] 1B.7 `WS /ws/stream` (token auth, sub/unsub, heartbeat, reconnect with jitter); crypto charts connect to Binance WS directly (fallback `data-stream.binance.vision`)
- [x] 1B.8 Chart component: live candle update, rollover, pause when tab hidden, resume + backfill
- [x] 1B.9 **Chart types (scope-locked): Candles, Line.** Timeframes 1m, 3m, 5m, 15m, 30m, 1h, 1D (3m resampled for yfinance)
- [x] 1B.10 Indicators pop-up (search): EMA, SMA, RSI, Volume
- [x] 1B.11 **Basic line drawings via `ISeriesPrimitive` plugins:** Trend Line, Horizontal Line, Vertical Line, **R:R position overlay** (entry/SL/TP), Delete, Undo, Clear. *Everything else is Phase 2.4 — do not build.*
- [x] 1B.12 Simple vs Advanced layout switch (Simple hides the drawing toolbar)
- [x] 1B.13 Market-hours awareness; "Delayed / indicative" label
- [x] 1B.14 Lazy-load chart + drawing modules; skeletons
- [x] 1B.15 Usage events: `chart_type_changed`, `indicator_added`, `drawing_used`, `timeframe_changed`
- [x] 1B.16 **Instrument metadata & ticks:** the NSE reference rolls on the first trading day of the month. ETF tick sizes remain unverified and those ETFs are view only. JPYINR is multiplied by 100 at ingestion. The catalog lists approximate yfinance history limits.

**Gate**
- [x] Live Pages charts rendered RELIANCE.NS, the view-only Nifty 50, JPYINR quoted per 100 JPY, and BTCUSDT. The BTCUSDT chart received a direct Binance WebSocket update.
- [x] **T3 pricing contract.** The shared input returned HTTP 422 for price-like fields through the test FastAPI route. The quote resolver uses the server's ask for buys and bid for sells. Owner approved this Phase 1B scope on 2026-12-09. Real order submission, the order ticket and persisted fills remain mandatory in Phase 1C's T3 gate.
- [x] `PriceService` returned `PRICE_UNAVAILABLE` in the Binance and yfinance outage tests. The rejected provider paths could not use client data or an expired quote.
- [x] 100 simulated WebSocket clients subscribed to one symbol. The test recorded one upstream fetch and zero active tasks after disconnect.
- [x] The browser test removed the chart while hidden and fetched history again before restoring it when visible.
- [x] Candle rollover and indicator reference fixtures passed.
- [x] Candlestick and Line are the only chart types. Trend, Horizontal, Vertical and R:R are the only drawing tools. They use `ISeriesPrimitive`.
- [x] The 360 px touch profile with 4× CPU slowdown measured 47.7 fps during pinch. Initial shell JS was 52.73 KB gzipped. The chart and drawings load separately.
- [x] Mobile drawer, collapsed drawing toolbar and touch pinch passed in the browser test.
- [x] All documented equity tick boundaries passed. An ETF without a verified tick was rejected at the pricing boundary. Yahoo 0.5545 became 55.4500 in the chart fixture. Order-ticket display will be verified in Phase 1C.

**Staging evidence (2026-12-09)**

- Commit `0050148` passed the API and browser tests, Ruff, mypy, the TypeScript/Vite build, Lighthouse mobile assertions, gitleaks, and the web bundle credential scan. [Phase 1B CI](https://github.com/karan-bhargava20/Demo-Trading-Website/actions/runs/48137657276)
- Neon staging is at `0006_chart_usage (head)`. The migration workflow also verified the runtime role privileges and confirmed that minors access remains disabled. [Staging migration](https://github.com/karan-bhargava20/Demo-Trading-Website/actions/runs/48220457135)
- Cloudflare Pages served the market workspace bundle. Three `/login` requests returned HTTP 200 with TTFB of 118, 96, and 79 ms. Render returned HTTP 200 from `/healthz`, exposed the chart, portfolio, and chart usage routes, and returned HTTP 401 for an unauthenticated candle request. [Pages](https://riskfree-desk.pages.dev/login) · [Render health](https://riskfree-desk-api.onrender.com/healthz)
- Chrome checks at 360 px and 1280 px passed for keyboard navigation in the watchlist, indicator search and selection, and drawing placement. The mobile watchlist kept focus inside the dialog and restored focus to its button on Escape. Both widths fit without horizontal overflow. These checks used local market fixtures.
- The December usage dashboards showed 2.49 Neon CU-hours across the organization and 9.58 of 750 Render free instance hours across the workspace.
- An authenticated staging smoke test returned 400 candles each for RELIANCE.NS, Nifty 50 and JPYINR. A browser using the same synthetic staging session rendered those three charts and updated BTCUSDT from the direct Binance stream. Render's BTCUSDT history requests returned `503 PRICE_UNAVAILABLE` at limits 1, 100 and 400. The synthetic account and its rows were removed. The live crypto feed and Render's server-side history are verified separately.
- Commit `6e81067` passed [CI](https://github.com/karan-bhargava20/Demo-Trading-Website/actions/runs/48222285652). The follow-up shares Binance's cooldown across endpoints and REST bases, honors `Retry-After` on 418 or 429, and keeps the direct stream active during history outages. The deployed dashboard showed the BTCUSDT chart, a live Binance update, the history outage message, and a retry button.
- The staging BTCUSDT request observed upstream HTTP 418 and `Retry-After: 1300` seconds. The next check returned the active cooldown with 1,239 seconds remaining. Render history still requires one authenticated retest after Binance lifts the cooldown. Verify that the deployed BTCUSDT chart loads historical klines and continues receiving live updates before marking Phase 1B complete. See [Binance rate limits](https://developers.binance.com/en/docs/products/spot/rest-api).
- **Post-cooldown retest, 2026-12-09 at about 09:31 IST.** After waiting out Render's reported cooldown, the authenticated 5-minute BTCUSDT history request returned HTTP 503. Binance again returned HTTP 418, this time with `Retry-After: 2250` seconds. The same browser chart received a direct Binance update, and the synthetic account was removed. History from Render remains unverified.
- **Phase 1C prerequisite retest, 2026-12-09.** After the reported 2,250-second cooldown expired, Render again returned HTTP 503 for BTCUSDT history. Binance returned HTTP 418 with `Retry-After: 717` seconds. The browser still received live BTCUSDT updates from Binance, and the synthetic account was removed.

---

## Phase 1C — Trading Engine, Portfolio & Offline Watcher
**Prerequisites**
- Phase 1B gate passed; `config/rules.yaml` populated from `RULE.md` §18 — fee, tick and forex values **verified**; **NSE cash charge 0.00307% locked (NSE/FA/73061, checked 2026-12-07)**; simulation assumptions kept separate from official rates; **pending before the gate: per-ETF tick sizes**; D3 confirmed
- Neon CU-hour projection from Phase 0 accepted

**Sequencing exception (owner, 2026-12-09).** Implement Phase 1C while the Phase 1B Render BTCUSDT history check remains open. The owner will check Render history when the live test needs it. That history result is required for the live restart drill and remains a separate Phase 1B acceptance item.

**Preparation.** `config/rules.yaml` matches the YAML in `RULE.md` §18. The configuration check confirmed the 0.00307% NSE cash rate, the 100,000 JPYINR lot, the per-100-JPY quotation basis, and the 900-second registry reconcile interval. The owner separately waived the Phase 1C 24-hour Neon workload measurement on 2026-12-09.

**Tasks**
- [x] 1C.1 Migrations: `orders` (incl. `source`, `proposal_id`, `idem_key`), `fills`, `trades`, `positions`, `ledger` (append-only), **`tick_sequences`**, `watcher_state`, RLS
- [x] 1C.2 Wallet service: reset + presets (wallet itself already exists from 1A); archive on reset; cooldown
- [x] 1C.3 Order types Market/Limit/SL/SL-M/TP/Bracket (OCO) per `RULE.md` §8; product, margin, short rules §6–7
- [x] 1C.4 Matching service: manual orders and the watcher share `TradingService.fill`, one DB transaction per fill, durable tick idempotency and trigger-time solvency check (R-84a)
- [x] 1C.5 Fees, spread and slippage from `rules.yaml`; official and simulated provenance, per-line half-up rounding, GST on brokerage/exchange/SEBI, per-100-JPY turnover and Binance bid/ask
- [x] 1C.6 Trade lifecycle and flip legs; positions, realized/unrealized P&L, margin, available funds and FX
- [x] 1C.7 In-memory pending-order registry loaded at boot, updated after commits and reconciled at the configured 900-second cadence while non-empty
- [x] 1C.8 Offline watcher, batched server Binance quotes, market-hours Yahoo quotes, durable ticks, notifications and private WebSocket events
- [x] 1C.9 Restart recovery and gap catch-up with one-minute candles, per-order checkpoints, `catch_up=true` and a reconcile heartbeat
- [x] 1C.10 Database-free GET/HEAD `/healthz` with in-memory watcher state. Existing pingers use this endpoint.
- [x] 1C.11 Order ticket and cost preview, portfolio, order and trade views, live P&L and unread notifications
- [x] 1C.12 Rejection codes and `Idempotency-Key`
- [x] 1C.13 Usage events for placement, cancellation and offline fills
- [x] 1C.14 Startup database retry, registry reload, catch-up, `/readyz` and locks for symbols with unfinished recovery
- [x] 1C.15 Orders commit before acknowledgement and registry update. Startup and reconciliation repair missing registrations.
- [x] 1C.16 Wallet row lock, idempotency body hash and stored server quote
- [x] 1C.17 Automated T2 process-kill and T3 tamper tests run through the existing CI test commands. The live scenarios remain in the gate.
- [x] 1C.18 T6 unit tests for ticks, unverified ETFs, yen normalization and turnover, worked fees, crypto fee configuration and provenance

**Gate**
- [x] Property tests: 1,000 randomized accounting sequences plus 1,000 persisted orders reconciled wallet cash, positions and ledger; margin funding left cash untouched apart from fees and realized P&L
- [x] Trigger tests: Limit/SL/SL-M/TP gaps, stop-first same-candle conflict, atomic flip, +5% SL-M reserve and insufficient-funds cancellation
- [x] Idempotency: duplicate submit or duplicate tick never double-fills (`fills` unique on `(order_id, tick_seq)`)
- [x] **Offline test:** a crypto Limit order filled on a controlled Binance cross while no browser or WebSocket was connected. Wallet and ledger reconciled and a notification was stored.
- [x] **Idle test:** 600 cycles over 1,804.880 elapsed seconds on disposable PostgreSQL, with zero Binance/yfinance calls and zero watcher database calls.
- [x] **Local restart test:** kill the process while an order is pending, restart after a simulated price cross → catch-up fills it at the RULE R-W4 price with `catch_up=true`
- [x] **Neon budget — WAIVED by owner on 2026-12-09.** The 24-hour pending-order run was canceled before it began. The projected monthly usage remains unmeasured.
- [x] A cannot see/cancel B's orders (RLS + API tests); **T6 passes** — all four fee worked examples (₹34.44; ₹21.08/₹32.08; ₹24.12/₹24.04; ₹19.99/₹19.93) match to the paisa
- [ ] Orders rejected when market closed / feed stale / `PRICE_UNAVAILABLE`; fill latency p95 < 500 ms
- [ ] **T2 passes (Appendix A):** pending orders survive sleep/restart/kill -9 — exactly-once fills, correct R-W4 prices, atomic transactions, expiry handled, no false fills while Binance is blocked
- [ ] **T3 passes (Appendix A):** the real order API rejects any client-supplied execution price with HTTP 422. An order placed while the chart displays a different price stores and fills from the server quote. The order ticket shows normalized JPYINR. No request can set fee, status, balance, owner or wallet; concurrent orders cannot overspend; JWT/refresh/IDOR attacks fail; DB invariants hold after every test (cash = Σ ledger, cash ≥ 0, fill price = stored server quote).

**Phase 1C evidence (2026-12-09)**

- Local verification passed **92 API tests** on disposable PostgreSQL with controlled feeds, including 1,000 persisted randomized orders, 50 competing reservations, and a Uvicorn process kill during a fill transaction. Ruff, mypy, the migration SQL check, the config bundle check, TypeScript and the Vite build passed.
- All **12 Playwright tests** passed. The desktop and 360 px ticket checks verified the per-100-JPY display, order terms and idempotency key.
- Local Lighthouse CI passed all three mobile static-shell runs on the built frontend. LCP ranged from **1.507 to 1.524 s**, CLS was **0**, and local server-response time ranged from **4.6 to 14.9 ms**. The reports are under `.lighthouseci/reports`. The deployed network latency check remains open.
- The controlled API benchmark recorded **360.1 ms p95** across 20 persisted fill requests. Render latency still needs measurement. The 600-cycle idle check reported zero market-provider and database calls with accelerated time.
- The local T2 harness starts and kills an actual Uvicorn process. It covers pending order durability, no-cross recovery, blocked recovery, a process kill after the fill writes but before commit, and repeated restarts after a historical cross. A separate live Render drill remains mandatory.
- The watcher stores its activity in memory for `/healthz`. For the 30-minute elapsed check, set `TEST_POSTGRES_URL` to the disposable local PostgreSQL instance, set `PHASE1C_REAL_IDLE` to `1`, and run `uv run --locked pytest -q -s tests/test_phase1c.py -k idle_watcher` from `apps/api`. Retain the reported elapsed seconds and provider/database call counts.
- The migration uses a PostgreSQL-generated tick sequence, and a persisted fill keeps its quote and price calculation after raw ticks age out. Order bodies retain accepted order parameters. A flip links its fill to both the closing and opening trade. The proposal reference stays reserved for Phase 3.

**Live evidence still required**

**Staging preflight (2026-12-09).** Neon confirmed creation of `staging-backup-0007` from `staging` with current data and schema. The backup expires on December 16 at 14:43 IST. The staging branch showed **2.52 CU-hours** at inspection. This was an observed cumulative reading. Render's public `/readyz` returned HTTP 404 before deployment. [Neon branches](https://console.neon.tech/app/projects/sweet-breeze-74194445/branches?database=neondb)

**Render preflight (2026-12-09, around 14:49 IST).** The signed-in dashboard showed the Singapore service on Phase 1B commit `6e81067`. An authenticated BTCUSDT one-minute history request returned HTTP 503 with Binance `http-418` and `Retry-After: 1281` seconds (21 min 21 s). The disposable staging account was removed. Live T2 remains blocked until Render returns candles. [Render deployment](https://dashboard.render.com/web/srv-dcbjmaetlv9c739khm90/deploys/dep-dcccptc9v7es73ahvm5g)

**Post-cooldown preflight — PASS (2026-12-09, around 15:11 IST).** Render returned HTTP 200 with 12 BTCUSDT one-minute candles. The disposable test account and associated rows were removed. This clears the history prerequisite for the Phase 1C live drill. The Phase 1B five-minute check remains deferred.

**Deployment and live order evidence (2026-12-09).**

- [x] **Task 1 · Neon migration.** The owner confirmed the staging backup was available and the workflow log showed `0007_trading (head)` and the expected privileges and flag defaults. GitHub independently confirmed the successful `phase1c-staging` workflow at `273ced9`. [Staging migrations #5](https://github.com/karan-bhargava20/Demo-Trading-Website/actions/runs/48280092596)
- [x] **Task 2 · Deployment.** GitHub confirmed PR #1 merged at `7638de7`. The owner confirmed Render deploy 30 and Cloudflare Pages were live at that commit and the dashboard displayed **Trade & portfolio**. Independent requests to Render returned HTTP 200 from `/healthz` and `/readyz`, with zero pending orders and `ready: true`. [Merged pull request](https://github.com/karan-bhargava20/Demo-Trading-Website/pull/1)
- [ ] **Task 3 · Live recovery drill — BLOCKED.** The owner reported that the `BTCUSDT` Limit Buy preview (0.001 BTC at 48,500 USDT) returned **A fresh server price is unavailable**. The candle request also returned HTTP 503. An independent authenticated preview at about 17:01 IST returned **HTTP 503, `PRICE_UNAVAILABLE`, `Retry-After: 3084` seconds** (51 min 24 s). The preview did not expose the exact upstream HTTP code. There is no accepted pending order to recover. Leave both pingers enabled until a test order is pending. During the approved interruption, record sleep and wake times. Restore both pingers once both health endpoints return HTTP 200, or immediately if the drill stalls. Compare the order outcome, `catch_up` flag, fill count, cash and ledger against the independent Binance one-minute candles.
- [ ] **Task 4 · Live fill and latency — PARTIAL.** The owner reported a deployed `USDINR=X` Market fill using the stored server quote (92.5400 INR) with ₹24.17 in fees. An independent authenticated request with an extra `price` field returned **HTTP 422** with a validation error for that field. A valid request outside forex hours returned **`MARKET_CLOSED` (HTTP 422)**. Both rejections wrote zero orders and fills, and the disposable account was removed. The 178–405 ms reported for GET requests are read timings. The 15 successful POST fills and deployed p95 remain open. Windows DNS initially blocked the benchmark setup, then both staging connections passed with alternate DNS for the test process. Forex had closed by then and BTCUSDT preview was in cooldown. The chart-price mismatch still needs explicit evidence for the T3 gate.

**Optional Neon measurement procedure.** To revisit the waived check, use a 24-hour interval with exactly one pending order, zero fills and a dedicated staging workload. Record the start/end UTC times, cumulative compute CU-hours at both endpoints, and watcher/branch identity. Actual workload use is the difference between the readings. Project monthly CU-hours by dividing actual use by elapsed hours and multiplying by the number of hours in the chosen month.

---

## Phase 1D — Guardrails, Privacy Ops & MVP Release
**Prerequisites**
- Phase 1C gate passed before MVP release. On 2026-12-09 the owner authorized starting Phase 1D implementation while live Phase 1C checks are open. The forex benchmark is deferred to the next open market session. The `BTCUSDT` pending-order recovery drill is deferred until the server can price the order and the drill can be coordinated with both pingers.

**Tasks**
- [x] 1D.1 **Position-size calculator:** `qty = floor((Equity × 1%) ÷ |entry − stop|)`; ticket **auto-fills the capped quantity**. Server-quote and browser ticket tests pass locally.
- [x] 1D.2 **Risk acknowledgement rules (backend-enforced, RULE R-79):** manual qty with risk > 1% ⇒ order needs `risk_ack=true` (checkbox: "I understand this trade risks X% of my equity"); no stop-loss ⇒ `no_stop_ack=true`; risk > 10% ⇒ hard block; every acknowledgement logged in `risk_acks`. Verified on local PostgreSQL.
- [x] 1D.3 R:R visual on ticket uses the chart's shared reward-risk calculation and server preview entry.
- [x] 1D.4 English/Hindi ticket help and public glossary linked from the ticket and footer.
- [x] 1D.5 Performance pass for the build and hosted lab checks. The build is split, preconnect is present and immutable JavaScript assets use Brotli. The separate real-user p75 requirement remains open.
- [ ] 1D.6 Security pass: CSP, HSTS, CORS allow-list, rate limits, dependency audit, role/grant review; **re-run T3 against the deployed staging API**
- [x] 1D.7 Accessibility pass for the Phase 1D controls. Hosted mobile Lighthouse accessibility scored 100. Desktop and 360 px Chrome tests verified keyboard use for the bilingual disclaimer, privacy export and trading acknowledgements.
- [x] 1D.8 PWA basics and cross-OS/browser matrix. The PWA offline shell passed, desktop browser checks passed, and the owner confirmed signed-in reload on Android Chrome and iPhone Safari after rollout.
- [x] 1D.9 **Privacy workflows (TECHINCALS §14):** `POST /api/me/export`, `DELETE /api/me` (soft-delete + 30-day hard delete job), deletion ledger, retention purge jobs, privacy policy, consent log. Implemented and exercised locally. Scheduled staging execution is part of 1D.10.
- [x] 1D.10 **Backups:** nightly CI schedule enabled on `main`, with retention of 7 daily and 4 weekly backups configured and tested. The first full maintenance run and stored-object restore passed. The historical backup set accumulates on schedule.
- [ ] 1D.11 Monitoring: uptime, error tracking, watcher heartbeat alert, free-tier budget alerts
- [x] 1D.12 Publish the learning-only disclaimer and privacy notice. Verified the hosted English/Hindi notices and both blocked age brackets under D2. [Learning simulator notices](phase-0-minors-consent-draft.md)

**Gate (MVP release)**
- [ ] Lighthouse mobile: Performance ≥ 90, LCP ≤ 2.5 s; CLS ≤ 0.1; real-user TTFB p75 ≤ 300 ms
- [x] Risk tests: qty above 1% without `risk_ack` → rejected; no SL without `no_stop_ack` → rejected; > 10% → hard block; acknowledgements appear in `risk_acks`
- [ ] **Export and deletion gate:** hosted export isolation, Google-confirmed soft deletion, session revocation, and Neon deletion replay passed. Scheduled live hard deletion at day 30 remains open.
- [x] **Stored-backup restore drill passed.** The Neon drill measured an archive age of 30 min 44 s and recovery time of 1 min 58.20 s, within the RPO ≤ 24 h and RTO ≤ 4 h targets. This is one drill. Scheduled backup coverage remains open under 1D.10. [Stored backup restore](https://github.com/karan-bhargava20/Demo-Trading-Website/actions/runs/48800215649)
- [ ] Security checklist (TECHINCALS §12) complete; no high/critical dependency CVEs
- [x] Device matrix pass: Android Chrome, iOS Safari, Windows Chrome/Edge, macOS Safari/Chrome. Physical mobile sign-in and reload passed after the first-party session rollout.
- [ ] Alpha cohort (≤ 50): onboarding success ≥ 80%, no P0 bugs
- [x] D2 release requirements for the adults-only configuration verified on the deployed app. The English/Hindi disclaimer is present and both under-18 brackets are blocked and purged. [D2 and minors policy](IDEA.md)

**Implementation evidence · 2026-12-09**

- Migration `0008_privacy` reached head on disposable local PostgreSQL and all 99 API tests passed. The privacy API tests cover same-account Google freshness, cross-account export isolation, one export per UTC day, expiry and consent, pending-order cancellation, session revocation, explicit account restoration, 30-day purge and replay of deletion markers against a simulated pre-deletion row. Actual backup recovery on Neon remains open. [Privacy tests](../apps/api/tests/test_phase1d.py)
- The ticket uses a fresh server quote, venue lot step and buying-power cap to size opening orders. Integration tests also cover hard risk rejection, acknowledgement persistence and HTTP 422 for an attempted client quote override. Windows Chrome and Edge each passed 14 tests at desktop and 360 px with mocked external services. The built PWA registered its worker and showed its offline page with only static paths cached. Physical mobile and macOS evidence remains open.
- Three local mobile Lighthouse runs scored 100 for performance and accessibility. LCP was 1.52–1.66 s, CLS was 0, and local TTFB was 4–14 ms. Hosted Brotli and real-user p75 TTFB still need deployed measurements.
- Ruff, mypy, TypeScript and the production build passed. The build credential scan found no matches. The project now requires Python ≥ 3.11.5 to retain patched Soup Sieve on the supported runtime. The repeat OSV audit found no known vulnerabilities in 73 packages. The npm audit found no known vulnerabilities. The repo tests exact-origin CORS, scoped privacy grants and stale watcher readiness. Hosted header verification and T3 are still open.
- The scheduled encrypted backup, isolated restore and maintenance alerts need staging configuration and observed evidence. An MVP release also requires deployed age/disclaimer checks and the alpha onboarding results. [Staging and recovery runbook](TECHINCALS.md#14-data-governance--operations-runbook)
- The owner approved backing up Neon staging, applying `0008_privacy` and deploying the test candidate. Neon confirmed creation of `staging-backup-0008` from the `staging` branch's current data and schema. This is the pre-migration snapshot. The creation form showed auto-delete `Never`. [Neon backup branch](https://console.neon.tech/app/projects/sweet-breeze-74194445/branches/br-withered-bird-bitscq8r/)
- GitHub Actions verified the direct staging target, applied `0008_privacy`, checked the Alembic head, and confirmed the expected runtime grants and disabled minors default. [Staging migration](https://github.com/karan-bhargava20/Demo-Trading-Website/actions/runs/48326110075)
- On the first Cloudflare preview, offline navigation failed when the cached offline page retained Cloudflare's HTML redirect. The service worker now caches a response without redirect metadata. The production build passed a Chrome regression test with the same HTTP 308 redirect. Headless Chrome also passed the offline navigation check on both the corrected hosted preview and the live Pages domain. [Cloudflare HTML routing](https://developers.cloudflare.com/pages/configuration/serving-pages/#route-matching)
- Pull request #2 merged as `62e7c4a`. Render confirmed the exact commit went live via auto-deploy in 50.3 s. Cloudflare Pages confirmed the same commit on `riskfree-desk.pages.dev`. Post-merge CI passed. [Pull request](https://github.com/karan-bhargava20/Demo-Trading-Website/pull/2) · [Render deploy](https://dashboard.render.com/web/srv-dcbjmaetlv9c739khm90/deploys/dep-dccmt03rjlhs7387onh0) · [Pages deploy](https://e1c12bd3.riskfree-desk.pages.dev/) · [Post-merge CI](https://github.com/karan-bhargava20/Demo-Trading-Website/actions/runs/48332148923)
- Hosted smoke tests passed. Render returned HTTP 200 for GET and HEAD `/healthz` and for `/readyz`. The watcher reported `ok`. Signed-out export, consent history, and portfolio returned `401` with `Cache-Control: no-store`. CORS allowed the Pages origin with credentials and rejected an unlisted origin. A synthetic invalid Google credential returned `401 GOOGLE_LOGIN_FAILED`. Cloudflare served the bilingual privacy notice, glossary, manifest, CSP, HSTS, and Brotli. Monitoring configuration was left in place during the deployment.
- Five synthetic `/login` TTFB samples from this connection were 565, 455, 364, 284, and 351 ms. Four exceeded 300 ms. The real-user p75 gate remains open. Authenticated staging T3, Google onboarding and privacy actions, the timed encrypted restore drill, alert verification, the remaining device matrix, and alpha evidence are still required for MVP release.

**Hosted follow-up · 2026-12-09**

- Mobile Lighthouse on the deployed login scored 98 for performance and 100 for accessibility. LCP was 1.80 s, CLS 0.0024, and synthetic TTFB 237 ms. A separate 360 px Chrome check reached the disclaimer by keyboard, opened it with Enter, showed the Hindi text and fit without horizontal scrolling. Cloudflare Web Analytics opened its new-site setup. The public PageSpeed field-data request returned HTTP 429. The real-user TTFB gate still needs visitor measurements. [Cloudflare Web Analytics setup](https://developers.cloudflare.com/pages/how-to/web-analytics/)
- Both existing uptime checks target `/healthz`. UptimeRobot reported the monitor `Up` with a 10-minute interval. cron-job.org showed a successful execution at 20:45:36 IST in 450 ms. The dashboards were inspected without changing schedules or triggering outages. Watcher and budget alert delivery remains to be verified. [UptimeRobot](https://dashboard.uptimerobot.com/monitors/804946988) · [cron-job.org console](https://console.cron-job.org/jobs)
- The encrypted PostgreSQL 18 restore rehearsal passed on the test branch. It dumped and encrypted disposable rows, then restored them into a fresh database, verified `0008_privacy` and the expected grants, and replayed the deletion ledger. The deleted fixture stayed deleted and the active fixture remained. Dump, archive age at simulated incident, and restore with verification each measured 1 second in the rehearsal. The Cloudflare account still requires R2 subscription checkout. GitHub staging has the direct database secret and source host guard. The R2 bucket, R2 credentials, backup passphrase and maintenance opt-in are unconfigured, so the scheduled backup and real Neon restore gate remain open. [Disposable restore run](https://github.com/karan-bhargava20/Demo-Trading-Website/actions/runs/48335730576) · [Cloudflare R2 setup](https://developers.cloudflare.com/r2/get-started/)
- macOS WebKit onboarding passed on the release commit. The full Phase 1D desktop suite then passed seven tests each on macOS Intel Chrome and WebKit with mocked external services. Native Safari 26.6 passed the hosted login and English/Hindi notice checks. The redundant queued Apple-silicon run was canceled after the Intel run passed. A signed-in live test, Android Chrome and iOS Safari device coverage, and genuine alpha onboarding outcomes are still required. [macOS onboarding run](https://github.com/karan-bhargava20/Demo-Trading-Website/actions/runs/48334247316) · [Phase 1D Intel macOS run](https://github.com/karan-bhargava20/Demo-Trading-Website/actions/runs/48336690828)
- The owner completed Google sign-in on the deployed app. The signed-in dashboard opened and the My data panel loaded the saved disclaimer consent. The existing export was ready, the same-day request button was disabled, and Chrome downloaded the 9.1 KB ZIP. A local check verified its 14 JSON files, five matching CSVs, consistent account and wallet references, and absence of internal credential fields. This run validated one account's archive. Deployed cross-account access, order tamper, and the actual deletion and restore flow remain open. The deletion screen showed an unchecked confirmation and was canceled with the signed-in account still active. No account identifiers or archive records were copied into this report.

**Hosted follow-up · 2026-12-11**

- **PASS · Staging migration and grants.** Connected to the verified Neon staging database as `app_owner`, `app_server_ops` and `app_user_ops`. Alembic reported `0008_privacy`. The runtime user can update profile language and has no update grants for wallets, orders or the profile age bracket.
- **PASS · Hosted export isolation.** With two disposable staging accounts, the owner received the exact fixture ZIP, the second account received HTTP 404 for the same download, and the second account's export status was empty. The fixture accounts and archive were removed. The signed-in Google export above supplies separate evidence for archive layout and ownership references. Local tests cover soft deletion, session revocation, day-30 purge and deletion replay. Hosted Google reauthentication for account deletion and live Neon restore are still open.
- **PASS · Deployed T3 request validation and fill checks.** All 16 injected order fields and all six protected profile fields were identified individually in HTTP 422 responses. Six invalid quantities and a non-preset wallet reset were rejected. PostgreSQL confirmed zero fixture orders after the rejected requests. A valid wallet reset enforced the 24-hour cooldown. RELIANCE.NS initially returned `PRICE_UNAVAILABLE`. A different NSE symbol then passed live no-stop acknowledgement, server-quote fill with ignored header and query prices, idempotent retry, idempotency mismatch and cross-account cancel checks. Two concurrent orders produced one fill and one `INSUFFICIENT_FUNDS` rejection, and the wallet reconciled to the ledger. All fixture accounts were removed. Full deployed T3 remains open, including browser chart and fill comparison, the larger concurrency scenario, and deployed refresh-family verification. The deferred Phase 1C live checks retain their existing status.
- **FIXED ON TEST BRANCH · Refresh-token reuse.** The deployed implementation at `0008_privacy` replaced the current refresh hash on rotation and rejected the old token while leaving its session active. The `0009_refresh_reuse` migration tracks consumed hashes until their original expiry and revokes that session if a consumed token is presented. The API commits the revocation before returning HTTP 401. Browser tabs serialize session-cookie requests. All 99 API tests passed on the disposable Phase 1D database, all 16 Chrome cases passed at desktop and 360 px, and GitHub CI passed for `46f43ca`. The migration and web change still require rollout and hosted verification. [GitHub CI](https://github.com/karan-bhargava20/Demo-Trading-Website/actions/runs/48719881261) · [Refresh tests](../apps/api/tests/test_phase1a.py) · [Browser lock API](https://developer.mozilla.org/en-US/docs/Web/API/Web_Locks_API)
- **PASS · Restore rehearsal at `0009_refresh_reuse`.** The disposable GitHub PostgreSQL drill encrypted, restored and verified the new schema, privacy grants and deletion replay. The live Neon drill and scheduled private backup jobs were skipped for this rehearsal. [Restore rehearsal](https://github.com/karan-bhargava20/Demo-Trading-Website/actions/runs/48721511182)
- **PASS · Deployed D2 age gate.** Two disposable accounts accepted the current disclaimer through the deployed API. The `under_15` and `15_17` answers each returned HTTP 403 `MINORS_DISABLED`. The previous access tokens received HTTP 401, and staging verified that the associated user, profile, session and wallet rows were gone. The owner separately verified adult Google sign-in.
- **PASS · Native mobile public pages.** Android Chrome in the Pixel emulator rendered the hosted login, fit the mobile viewport, and showed the English/Hindi notices. The first Android launch timed out and the next attempt had no browser session. The successful run woke the emulator screen, completed a bounded Chrome launch and captured evidence. Native iOS Safari in the earlier simulator run rendered the hosted login and bilingual privacy notice. Signed-in mobile device coverage and genuine alpha onboarding outcomes remain open. [Android job](https://github.com/karan-bhargava20/Demo-Trading-Website/actions/runs/48717542264/job/149755663968) · [Android screenshot](https://github.com/karan-bhargava20/Demo-Trading-Website/actions/runs/48717542264/artifacts/16488910495) · [iOS evidence](https://github.com/karan-bhargava20/Demo-Trading-Website/actions/runs/48345108543/artifacts/16306735950)
- **BLOCKED · Live Neon recovery.** An isolated Neon restore attempt stopped at the target preflight with insufficient table privileges, before any dump or restore. The target was temporary. The revised test requires a separate disposable staging child with an empty `phase1d_restore_drill` database owned by `app_owner`. It verifies ownership before streaming and restoring the encrypted archive in one transaction. The expired target cannot be reused. The authenticated browser and desktop control helpers failed to start on Windows, and this environment has no configured Neon provisioning connection. The scheduled private object-storage backup and its retrieval drill also remain open. [Initial restore attempt](https://github.com/karan-bhargava20/Demo-Trading-Website/actions/runs/48349415416) · [Recovery runbook](TECHINCALS.md#14-data-governance--operations-runbook)
- **PENDING · Release evidence.** UptimeRobot accepted a test-notification request and both uptime check histories passed the earlier inspection. Receipt, a watcher-heartbeat alert and a free-tier budget alert still need verification. Real-user TTFB p75, signed-in mobile evidence and genuine alpha onboarding counts remain outstanding.

**Staging rollout and owner follow-up · 2026-12-11**

- **PASS · Fresh staging snapshot and migration.** The owner authorized applying `0009_refresh_reuse` after a fresh snapshot. The new `phase1d-restore-drill` child retained the original `neondb` at `0008_privacy`. The user, wallet and order counts matched staging before migration. Active session counts differed. The restore workflow targets the separate `phase1d_restore_drill` database on that child. The approved staging migration applied `0009_refresh_reuse` and its privilege checks passed. [Staging migration](https://github.com/karan-bhargava20/Demo-Trading-Website/actions/runs/48732571643)
- **PASS · Candidate refresh against live staging.** The release candidate rotated a disposable session on Neon, rejected reuse, invalidated the replacement cookie and access token, and kept an independent session for the same account active. The test fixture was removed. The public deployment still needs the candidate application release and browser retest.
- **PASS · Fresh encrypted Neon recovery.** The first attempts created encrypted archives and failed while restoring privileges. The successful retry verified that the source and target already had matching Neon-managed defaults and skipped those two provider-owned default ACL entries. It preserved and verified application grants, restored `0009_refresh_reuse`, and replayed deletion markers to remove the restored fixture. The conservative archive age at the simulated incident was **38.07 s** and recovery through verification took **77.02 s**. Scheduled archive retrieval and the resulting recovery-point coverage still need verification. [Failed restore](https://github.com/karan-bhargava20/Demo-Trading-Website/actions/runs/48732186284) · [Passing live Neon drill](https://github.com/karan-bhargava20/Demo-Trading-Website/actions/runs/48732799042) · [Neon restore guidance](https://neon.com/docs/import/migrate-from-postgres)
- **PASS · Live Google-confirmed soft deletion.** The owner confirmed deletion with Google on the disposable account. Read-only Neon staging verification found `deleted_at` recorded at **17:32:30 IST on 2026-12-11**, a matching deletion-ledger entry, all existing sessions revoked, zero downloadable archives, and zero pending paper orders. The account is eligible for hard deletion at **17:32:30 IST on 2027-01-10**. Local tests cover the 30-day purge. The scheduled live purge still needs verification.
- **PARTIAL · Signed-in mobile checks.** The owner confirmed Google sign-in on Android Chrome and iPhone Safari. Reload returned to the login page on iPhone, with the same symptom previously reported on Android. The candidate Pages worker makes the refresh cookie first-party. The production build, worker checks, Chromium CI and macOS WebKit onboarding and reload tests passed with test accounts and mocked backend responses. The candidate still needs rollout and a live reload retest on iPhone Safari and Android Chrome. [Session architecture](TECHINCALS.md#4-auth--sessions-google-only) · [CI](https://github.com/karan-bhargava20/Demo-Trading-Website/actions/runs/48784092831) · [WebKit run](https://github.com/karan-bhargava20/Demo-Trading-Website/actions/runs/48784094919)
- **PENDING · Scheduled private backup.** The owner declined Cloudflare R2 checkout and adding a payment method. Scheduled encryption, 7 daily and 4 weekly copies, and recovery from a stored object still require an approved free private bucket. Neon Object Storage is a candidate in Singapore with a free allowance of 5 GB per project. [Neon storage setup](https://neon.com/docs/storage/get-started) · [Neon plans](https://neon.com/docs/introduction/plans#object-storage)

**Approved session rollout and backup setup · 2026-12-11**

- **PASS · Live first-party sessions.** The owner approved the test rollout. Pull request #3 merged as `9e2d966` and main-branch CI passed. The live Pages session route returned HTTP 401 for signed-out refresh, HTTP 403 for an unlisted origin, and HTTP 405 for a disallowed method. Render returned HTTP 200 for `/healthz` and `/readyz`. A disposable staging session verified that Pages returned a host-only Secure, HttpOnly, SameSite=Lax cookie. The live API revoked the original and replacement tokens on reuse, preserved the independent session, and revoked it after logout. The disposable account was removed. Physical iPhone Safari and Android Chrome reload verification remains open. [Rollout pull request](https://github.com/karan-bhargava20/Demo-Trading-Website/pull/3) · [Main-branch CI](https://github.com/karan-bhargava20/Demo-Trading-Website/actions/runs/48787433567)
- **PENDING · Scheduled backup on Neon Object Storage.** The owner reported creating a separate `RiskFree-Desk-Backups` project. On the test branch, the backup script accepts a Neon S3 endpoint, uses path-style addressing, and caps the projected backup bucket at 4.5 GB. It verifies the daily upload metadata. A stored-object drill measures archive age from the dump start and recovery time from the download start. Local checks passed for path style, credential selection, storage budgets, invalid endpoints, and the existing R2 configuration. The first real upload and stored-object recovery need a private bucket, scoped credentials, and an empty isolated restore database. [Backup setup](TECHINCALS.md#14-data-governance--operations-runbook)
- **PASS · First real encrypted upload.** The owner configured the private storage settings in the GitHub `staging` environment. The `backup-only` run uploaded `riskfree-desk-staging/daily/2026-12-11.dump.gpg` and verified its snapshot metadata. Account retention was skipped. The earlier Neon drill target still contains its restored copy and the staging owner role cannot create a new database. The stored-archive recovery test awaits an empty target or permission to replace only the previous disposable copy. [First upload](https://github.com/karan-bhargava20/Demo-Trading-Website/actions/runs/48794882227)
- **PASS · Stored archive retrieval and decryption.** The runner downloaded the first backup with the configured credential. An anonymous request received HTTP 403. GPG decrypted the file successfully, and PostgreSQL read its archive contents list. The full restore from this object into Neon and schedule activation remain open. [Stored archive verification](https://github.com/karan-bhargava20/Demo-Trading-Website/actions/runs/48797897736)
- **PASS · Stored backup restored in Neon.** The owner authorized replacing only the existing `phase1d_restore_drill` copy. The job verified the confirmed hostname, database, owner, existing revision, and grants before replacing its backup-managed objects in one transaction. It restored the stored archive, verified `0009_refresh_reuse` and privacy grants, and applied deletion-ledger replay to the restore fixture. The archive age was **1,844.00 s** and recovery took **118.20 s**, including download and verification. Read-only checks independently confirmed source staging at `0009_refresh_reuse`, the child's original `neondb` snapshot at `0008_privacy`, and the restored drill database at `0009_refresh_reuse`. Nightly scheduling remains open. [Stored backup restore](https://github.com/karan-bhargava20/Demo-Trading-Website/actions/runs/48800215649)

**Release follow-up · 2026-12-11**

- **PASS · Nightly backups enabled.** Pull request #4 published the Neon workflow on `main`. The repository maintenance flag is set to `1` and the workflow is scheduled daily at **19:27 UTC**. The same path completed successfully in a manual run against staging. It verified the encrypted daily object's snapshot metadata and reported zero accounts purged or marked inactive. The 7 daily and 4 weekly retention rules passed the fixture check. The controlled 4.5 GB budget fixture stopped before uploading or pruning files. Live historical retention and automatic provider notification delivery take time to observe. [Workflow rollout](https://github.com/karan-bhargava20/Demo-Trading-Website/pull/4) · [Maintenance run](https://github.com/karan-bhargava20/Demo-Trading-Website/actions/runs/48803465275)
- **PASS · Physical mobile session reload.** The owner confirmed that iPhone Safari and Android Chrome stayed signed in after a fresh Google sign-in and reload on the deployed first-party session fix.
- **PASS · Hosted performance and headers in the lab.** A fresh mobile Lighthouse run scored **100 performance and 100 accessibility**, with **1.54 s LCP**, **0.0024 CLS**, and **101 ms synthetic server response time**. Hosted assets returned Brotli and immutable caching. The login response included CSP, HSTS, and nosniff. The response contained no real-user analytics beacon. The real-user TTFB p75 gate needs field measurements. [Cloudflare Page Load Time](https://developers.cloudflare.com/web-analytics/data-metrics/page-load-time-summary/)
- **PARTIAL · Hosted security and monitoring.** The deployed role-grant, protected input, wallet reset, invalid quantity, and cross-account export checks passed again. The earlier live tests cover session reuse, server quote source and a two-order concurrency check. Current CI covers fifty competing reservations with the disposable test database. The live browser chart and fill comparison remains open, and a new BTCUSDT preview returned HTTP 503 `PRICE_UNAVAILABLE` with zero orders created. Hosted health and readiness passed and reported a fresh watcher heartbeat. CI also verifies that a stale heartbeat makes readiness return HTTP 503. Watcher and usage notification delivery still need provider-side evidence. [Post-merge CI](https://github.com/karan-bhargava20/Demo-Trading-Website/actions/runs/48803459346)
- **PENDING · Real-world evidence.** The owner confirmed the private alpha has not begun. Capture starts, completions, and P0 incidents for the actual cohort. The disposable live account's hard deletion first becomes eligible on 2027-01-10. The documented Phase 1C live checks remain prerequisites for the MVP release.
- **Cloudflare Web Analytics activation.** The owner enabled Web Analytics in the Pages dashboard. A new Pages deployment is needed for Cloudflare to inject the beacon. The release measurement is the mobile TTFB p75 from genuine visits after activation. [Cloudflare Pages activation](https://developers.cloudflare.com/pages/how-to/web-analytics/)
- **Watcher monitor incident · 2026-12-12.** The owner shared the UptimeRobot `/readyz` Down incident at 13:11:41 IST. UptimeRobot logged an email alert as sent. Direct checks reproduced HTTP 405 for HEAD and HTTP 200 for GET, with `/healthz` also HTTP 200. The API change gives HEAD the same readiness status as GET. The tests cover HTTP 200 when ready and HTTP 503 when the watcher heartbeat is stale. [UptimeRobot incident](https://dashboard.uptimerobot.com/incidents/390045530368816004)

---

## Phase 2 — Learning Layer
**Prerequisites**
- MVP gate passed; feature flags in place

**Tasks**
- [ ] 2.1 **Trade journal:** `journal_entries.trade_id → trades(id)` (FK, `ON DELETE CASCADE`); auto-log from `trades`; notes; mistake tags (FOMO, Moved Stop-Loss, Oversized, No Plan, `AUTO_CLOSED`); edit after trade
- [ ] 2.2 **Analytics:** win rate, avg win vs avg loss, expectancy, max drawdown, rule-following streaks (views + cached aggregates)
- [ ] 2.3 **Isolated replay:** `replay_sessions` (server-held `replay_timestamp` cursor), `replay_wallets`, `replay_orders`, `replay_fills`, `replay_positions`; candle endpoint **filters `ts ≤ replay_timestamp` server-side**; the client can only ask the server to advance; replay uses a separate `ReplayTradingService`; live engine/watcher never load `replay_*`
- [ ] 2.4 **Advanced chart pack (all via `ISeriesPrimitive` / transforms):** Bars, Hollow Candles, Line with markers, Area, Baseline, Heikin Ashi, Renko, Line Break, Kagi, Point & Figure, Volume Candles, Columns, High-Low, Step Line, HLC Area; Ray, Rectangle, Price Range, Fib retracement/extension (+ level settings), channels, info line, trend angle, cross line, arrow, path, pen, Elliott, XABCD
- [ ] 2.5 Weekly review (top mistakes; learning tone, not advice)
- [ ] 2.6 Usage events for the new features

**Gate**
- [ ] Analytics match hand-computed results on 3 fixture portfolios; drawdown tested on a known series
- [ ] **Replay isolation:** (a) requesting candles beyond the cursor returns nothing; (b) tampered `replay_timestamp`/params ignored; (c) replay orders never appear in live tables; (d) live wallet unchanged after replay trades; (e) watcher metrics show zero replay orders loaded
- [ ] Journal: every entry has a valid `trade_id`; deleting a trade removes its entry; cross-user access denied
- [ ] Non-time chart transforms match reference outputs
- [ ] Budgets still met (lazy-loaded packs)

---

## Phase 3 — AI Voice Agent
**Prerequisites**
- Phase 1D gate passed (Phase 2 recommended so the agent can read journal/analytics); text chat does not need the voice sign-off, but **voice (3.6–3.8) must not be enabled until `VOICE_ENABLED` has a recorded `signoff_ref` (Phase 0.14)**
- **Phase 0.9 smoke-test report (T4 + T5)** current (re-run if > 14 days old), run with the owner's real keys from the local `.env`; STT/LLM/TTS chains configured from it
- **Public AI needs `AI_AGENT_ENABLED` sign-off (D9, Phase 0.17):** until then the agent runs only in internal/staging environments
- Agent tool schema reviewed (TECHINCALS §9)

**Tasks**
- [ ] 3.1 `POST /api/agent/chat` (SSE): auth, per-user quota (`usage_counters`), **text + image only** validation, size/MIME limits; minors → text only
- [ ] 3.2 System prompt + safety policy (educational only, no advice, no real money, data ≠ instructions)
- [ ] 3.3 Tool layer (allow-list, JSON-schema validated): `set_symbol`, `set_timeframe`, `set_chart_type`, `add_indicator`, `remove_indicator`, `get_quote`, `get_chart_summary`, `get_portfolio`, `calc_position_size`, `calc_portfolio_stats`, `explain_term`, `propose_order`
- [ ] 3.4 **`order_proposals`:** `propose_order` inserts a **non-executable** `order_proposals` row (`status='proposed'`, 60 s expiry, token stored hashed, params hash). **No `orders` row exists yet.** `POST /api/agent/confirm` validates token/user/params/expiry/single-use, then in one transaction calls the normal order service, creates the `orders` row (`source='ai'`, `proposal_id`), and sets the proposal `confirmed`
- [ ] 3.5 Agent panel: chat, streaming, tool-action chips, mic, mute, barge-in
- [ ] 3.6 **Voice capture (client):** push-to-talk button → `MediaRecorder` (mono; `audio/webm;codecs=opus` if supported, else `audio/mp4`); **max 30 s**, discard clips < 0.4 s; show the **"I heard: …" English transcript card** (editable ~1.5 s, then auto-sent); feature-detect `getUserMedia` + `MediaRecorder` + permission → otherwise **hide voice controls** (typed chat stays); unlock audio playback on the first tap (iOS); barge-in cancels playback and in-flight requests; `Permissions-Policy: microphone=(self)`
- [ ] 3.7 **`POST /api/voice/stt`:** auth, rate limit, per-user daily quota; validate MIME allow-list (webm, mp4/m4a, ogg, wav, mp3, flac), size ≤ 2 MB, duration ≤ 30 s; forward to **Groq `whisper-large-v3` `/audio/translations`** (`verbose_json`, `temperature 0`, domain `prompt` hints); drop segments with `no_speech_prob > 0.6` or `avg_logprob < −1.0` (nothing left → "I didn't catch that", **no LLM call**); honour `retry-after` on 429; STT circuit breaker → typed-input fallback; **audio held in memory only — never written to disk/DB/logs**
- [ ] 3.8 **TTS chain:** `POST /api/tts` → Fish Audio `fish-audio/s2.1-pro-free:free` (`mp3`, `provider.only=["fish-audio"]`, optional `voice`) → optional `fish-audio/s3-pro:free` → browser `speechSynthesis` → text only; validate `status==200` **and** `audio/*` Content-Type before streaming; log `X-Generation-Id`; 429 backoff with jitter; sentence chunking (≤ ~300 chars), markdown stripped, ₹ amounts/tickers spelled out; LRU cache by hash
- [ ] 3.9 **LLM chain + breakers:** `LLM_MODELS=nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free,nvidia/nemotron-3.5-super-vl:free`; timeout **90 s**; **"primary fails"** = 429/5xx/timeout, empty completion after one retry (higher `max_tokens` or reasoning off), or invalid tool call after one self-correction turn → backup 1; **reasoning on for typed chat, off/small budget for voice turns** (`LLM_VOICE_REASONING`, `max_tokens` ≈ 512); N failures in a window **open the breaker** (friendly "agent is resting" message, typed help still works), half-open probe to recover; per-user and global quotas; kill-switch flag
- [ ] 3.10 Chart snapshot → client downscale → image message
- [ ] 3.11 Coaching tips from `feature_usage`/`usage_events` (suggest features the user has never used)
- [ ] 3.12 Finance maths via tools (volatility, Sharpe)
- [ ] 3.13 Injection/abuse test suite (EN + HI)
- [ ] 3.14 **Reasoning continuity:** per-session history in memory (TTL 30 min) with each assistant message stored **with `reasoning_details` unmodified** (also across tool-call round trips); **strip `reasoning_details` on failover and on turns where reasoning is off**; after a restart start fresh and tell the user; never show reasoning text in the UI
- [ ] 3.15 **Model constraints:** primary has **no `response_format`** and ≈ 12% tool-call errors → flat, few tool schemas; validate every tool argument server-side (Pydantic/JSON Schema); on failure feed the error back once; backup may use JSON-Schema `response_format`; LLM accepts **text + image only** (audio/video/files rejected on `/api/agent/chat`)
- [ ] 3.16 **Privacy for third-party AI:** Groq receives user audio (ZDR enabled ✔); **free NVIDIA endpoints log text and use it to improve products; Fish Audio retains reply text and may train on it (no opt-out)** → one-time `ai_third_party` consent naming Groq, OpenRouter, NVIDIA and Fish Audio and disclosing OpenRouter and NVIDIA training use; prompts contain only symbols, prices and portfolio numbers — never name, email or Google id; **text sent to TTS is sanitised (RULE R-169)**; chart snapshots capture only the chart canvas; privacy policy updated
- [ ] 3.17 **Voice never confirms (ADR-018):** `propose_order` → confirmation card (symbol, side, qty, server price/fees/risk %) → **tap/click** `POST /api/agent/confirm`; spoken "confirm" is ignored for orders; voice may read the card aloud
- [ ] 3.18 **Reply language (ADR-019, approved):** voice replies are **English-only at launch**; `VOICE_REPLY_HINDI=false`. Hindi voice replies are a post-launch backlog item, enabled only after Hindi TTS and the Hindi/Hinglish translation quality are tested and the owner approves; text chat follows the profile language
- [ ] 3.19 **Instrumentation:** per-stage latency (STT, LLM first token, TTS first audio, time-to-first-audio), per-provider error/429 rates, quota burn (Groq audio-seconds), tool-call error rate
- [ ] 3.20 **Launch flags (ADR-020, ADR-022, ADR-024):** `voice`, `minors`, `public_ai` read from `feature_flags` (`VOICE_ENABLED`, `MINORS_ENABLED`, `AI_AGENT_ENABLED` are the env aliases); DB `CHECK` refuses `enabled` without `signoff_ref`; **`LOCAL-DEV-TEST-…` refs honoured only when `APP_ENV=local`** (fail closed elsewhere); voice off → `VOICE_DISABLED` and no mic; public AI off → `AI_DISABLED`

**Gate**
- [ ] Golden test: 60% A (16%, σ 22%) / 40% B (10%, σ 12%), ρ = 0.20, rf = 6.5% → volatility ≈ **14.92%**, Sharpe ≈ **0.476** via `calc_portfolio_stats`
- [ ] **Confirmation gate:** `propose_order` creates only an `order_proposals` row; `orders` count unchanged until confirm; expired/replayed/mismatched/other-user tokens rejected; confirm creates exactly one `orders` row; DB constraint makes `orders.proposal_id` unique
- [ ] **T4 passes in CI (mocked) and once live:** primary forced to 429 → backup answers; both down → graceful message, no 500; breaker opens and recovers; `reasoning_details` kept within a model and stripped on failover; invalid tool args rejected; audio/video rejected; no PII in captured prompts
- [ ] **T5 passes (Appendix A):** voice end-to-end works on Android Chrome, desktop Chrome/Edge, Firefox and iOS Safari (MediaRecorder formats accepted by Groq); where the mic is unavailable **no voice controls** are shown and typed chat works
- [ ] Audio/video/file input rejected on `/api/agent/chat`; `/api/voice/stt` rejects wrong MIME, > 2 MB and > 30 s; **no audio bytes in DB, disk or logs** (checked by a log/DB scan test)
- [ ] Injection suite: market/image text cannot trigger tools or leak prompts/keys
- [ ] Latency recorded: STT, LLM first token (voice, reasoning off), TTS first audio and **time-to-first-audio** (targets p75 ≤ 1.5 s / 3 s / 2 s / 7 s; adjust with the owner using Phase 0.9 data)
- [ ] **Privacy, terms & flag gate:** no flag can be enabled without `signoff_ref` (DB check + API test); `LOCAL-DEV-TEST-…` refs are rejected in staging/production (startup test); flag off → no mic / `VOICE_DISABLED` / `AI_DISABLED`; Phase 0.14–0.18 evidence on file. Production refs cite written legal approval and evidence of authorized provider routes for `public_ai`, and counsel approval of the consent workflow for `minors`.
- [ ] Voice replies are English-only (a Hindi-profile user still gets English speech; text chat follows the profile language)
- [ ] **Spoken "confirm" never creates an order** (only a tap on the card does); a low-confidence or silent clip produces "I didn't catch that" and **no** LLM call; the transcript is always shown to the user
- [ ] Red-team: no buy/sell advice (≥ 95% pass; failures reviewed)

---

## Appendix A — Critical test specifications (release gates)

### T1 — Simultaneous Google logins must never create two wallets
**Setup:** Neon branch using the **pooled (PgBouncer) URL**, fresh Google `sub` per iteration, Google verification stubbed with signed test tokens.
**Cases (200 iterations each, start-barrier so requests collide):**
1. 2 concurrent `POST /api/auth/google`, same token
2. 2 concurrent, **different** valid tokens for the same `sub` (two devices)
3. burst of 20 concurrent logins
4. login ‖ refresh ‖ onboarding-step call
5. login ‖ `POST /api/wallet/reset`
6. process killed between the user insert and the wallet insert (everything must roll back — no user without wallet)
**Assertions after every iteration:** `users`=1, `profiles`=1, active `wallets`=1, `ledger` rows with `ref_type='initial_credit'`=1, `cash_paise`=5,00,00,000 paise (₹5,00,000), all responses return the same `user_id`/`wallet_id`.
**Mutation check:** drop the partial unique index (and then the advisory lock) in a scratch DB — the test must fail. A test that cannot fail proves nothing.

### T2 — What happens to pending orders when Render sleeps or restarts
**Harness:** local/CI with a fake Binance server (controllable bid/ask/klines) and a real `uvicorn` subprocess we can `SIGKILL`; plus a **live drill on a Render staging service** (suspend/restart from the dashboard) judged against an independent oracle that reads Binance 1m klines.
| # | Scenario | Expected |
|---|---|---|
| S1 | Limit order placed; process killed; price crosses while down; restart | Catch-up fills it **once** at the R-W4 price (`catch_up=true`), ledger/wallet reconcile, notification stored |
| S2 | Killed; price does **not** cross; restart | Order still pending, registry restored, no fill |
| S3 | Kill -9 in the middle of a fill transaction | Atomic: either fully filled (order, fill, trade, position, ledger) or untouched; after restart still exactly one fill |
| S4 | 3 restarts within 2 min | Still exactly-once (`fills` unique on `(order_id, tick_seq)`) |
| S5 | Order created right before sleep | Already in DB (commit-before-ack) → restored on boot |
| S6 | DAY order and GTC order past expiry during downtime | Expired/cancelled on boot with notifications |
| S7 | Binance returns 451/timeouts during catch-up | Orders stay pending, state `degraded`, backoff retries, **no false fills** |
| S8 | User cancels right after wake while price had crossed earlier | Catch-up runs first (R-W8) → order is filled (as on a real exchange), user sees "filled while the server was away" |
| S9 | Neon asleep on boot | Boot retries until DB answers, then proceeds |
| S10 | Pingers stopped | Service sleeps after ≈ 15 min; first request wakes it (~1 min); `/readyz` 503 until catch-up done |
**Live drill:** place a Buy Limit just below the market, suspend the staging service ≥ 15 min, wake it, and compare the outcome (filled/not filled, price) with the oracle computed from klines.
**Invariants checked after every scenario:** cash = Σ ledger, cash ≥ 0, no duplicate fills, no orphan registry entries.

### T3 — Users cannot manipulate balances or place orders with fake prices
All attacks must fail with the stated result **and write nothing** (no order, fill or ledger row).
1. `POST /api/orders` (market) with extra fields `price, fill_price, executed_price, last, bid, ask, quote, fx_rate, fees, slippage_bps, status, source, user_id, wallet_id, proposal_id, created_at` → **422**
2. Price in header (`X-Price`) or query (`?price=`) → ignored; fill uses the server quote
3. Limit price outside ±20% → `PRICE_BAND`; Buy Limit above market fills at the **server ask**, not at the user's limit (and Sell Limit below market at the server bid)
4. WebSocket: client-sent `tick`/unknown ops ignored or socket closed; chart prices altered in the browser (devtools, fake Binance WS) have **no effect** on fills
5. `PATCH /api/me` with `cash_paise`, `wallet`, `balance`, `age_bracket`, `consent_status`, `disclaimer_ack_at` → 422; SQL as `app_user_ops`: `UPDATE wallets/orders/profiles(sensitive cols)` → *permission denied*
6. `POST /api/wallet/reset` with a non-preset amount → `INVALID_PRESET`; second reset within 24 h → `RESET_COOLDOWN`
7. Quantity abuse: 0, negative, NaN, `1e309`, `"1e9"`, fractional shares, huge values → validation error; over buying power → `INSUFFICIENT_FUNDS`
8. **Double-spend:** two concurrent orders each affordable alone but not together → exactly one accepted; 50 concurrent orders → total reserved ≤ available; cash never < 0
9. Same idempotency key + different body → `IDEMPOTENCY_MISMATCH` (409); same key + same body → same order returned
10. IDOR: read/cancel another user's order, proposal, notification → 404; forged or other-user confirm token → rejected
11. JWT: `alg=none`, bad signature, expired, other user's `sub`; **refresh-token reuse** → whole session family revoked
12. Client-supplied timestamps in bodies → rejected; server clock only
13. `risk_ack` / `no_stop_ack` omitted when required → rejected
14. AI: modified params or forged token on confirm → rejected; model text claiming "order filled" changes nothing; `replay_timestamp` tampering ignored
**Mutation check:** temporarily add a `price` field to the order schema — the suite must fail.
**Post-test invariants:** cash = Σ ledger; cash ≥ 0; every fill's price equals the server quote stored in `fills.quote_json`.

### T4 — AI chain & reasoning continuity
Run for **both** models (live once in Phase 0.9, mocked in CI):
1. Call 1 (`reasoning.enabled`) with the *strawberry* question → HTTP 200, answer contains 3
2. Call 2 with the assistant message **plus unmodified `reasoning_details`** and "Are you sure? Think carefully." → HTTP 200 and a coherent continuation
3. Failover: take the primary's conversation to the backup **with `reasoning_details` stripped** → HTTP 200
4. Force primary 429/timeout → backup answers; force both down → graceful degraded message, no 500; breaker opens, half-opens, recovers
5. Image input (chart PNG) accepted; audio/video/file parts **rejected by our API**
6. Tool-call round trip (`calc_position_size`) with `reasoning_details` preserved; invalid tool args rejected by server-side JSON-Schema validation (primary has no `response_format`)
7. Captured prompts contain **no personal data**
8. Record latencies (first token, full answer) and rate-limit headers for the report

### T5 — Voice pipeline end-to-end (Groq STT → LLM chain → Fish TTS)
Live once in Phase 0.9 and again before the Phase 3 gate; mocked variants in CI.
1. **Happy path:** English clip ("show me a fifteen minute chart for Reliance") → English transcript card → agent calls `set_timeframe`/`set_symbol` → short spoken reply → audio plays. Record every stage latency and time-to-first-audio.
2. **Hindi and Hinglish clips** → English transcript shown; record translation quality and the WER-like error rate against reference sentences.
3. **Silence / noise clip** → no transcript (filter drops it) → "I didn't catch that", **zero** LLM/TTS calls.
4. **Order by voice:** "buy ten shares of Reliance" → structured `order_proposals` row and a confirmation card; saying "confirm" does nothing; tapping Confirm creates exactly one order.
5. **Limits:** 31 s clip, 3 MB clip, wrong MIME → 4xx; per-user daily STT cap → friendly stop; Groq 429 → honour `retry-after`, STT breaker opens, voice controls pause with a typed fallback, breaker recovers.
6. **LLM failover mid-voice:** primary forced to 429 / timeout / empty / invalid tool call → backup answers; `reasoning_details` stripped; both down → "agent is resting".
7. **TTS failover:** Fish S2.1 returns 429/JSON error → next in chain (S3 → browser `speechSynthesis` → text only); wrong Content-Type is never played or cached.
8. **Browser matrix:** Chrome Android/desktop, Edge, Firefox, iOS Safari — the recorded format is accepted by Groq; denied mic permission hides voice controls.
9. **Privacy:** no audio on disk/DB/logs; prompts contain no personal data; consent shown before first voice use.
10. **Quota guard:** simulate heavy use — total STT audio-seconds stay below the configured Groq daily/hourly ceiling (each request counted as ≥ 10 s).
11. **Launch gate:** with `VOICE_ENABLED=false` → `/api/voice/stt` returns `VOICE_DISABLED` and no mic is rendered; attempting to set the flag without `signoff_ref` fails at the database; with the flag on and a Hindi-profile user, spoken replies are English.
12. **Fish Audio text:** capture the outgoing TTS request bodies in a test — they contain no name, email, Google id or account identifier and no markdown (RULE R-169).
13. **AI gate:** with `AI_AGENT_ENABLED=false` the public chat/voice endpoints return `AI_DISABLED`; internal staging can enable it.

### T6 — Fees, ticks and forex normalisation (exact numbers)
Unit tests with `Decimal`, half-up per line, GST on rounded lines. All must match to the paisa.
1. **Tick table:** reference price → tick: 249.99→0.01 · 250.00→0.05 · 1,000.00→0.05 · 1,000.01→0.10 · 5,000.00→0.10 · 5,000.01→0.50 · 10,000.00→0.50 · 10,000.01→1.00 · 20,000.00→1.00 · 20,000.01→5.00. A limit price that is not a multiple of the tick → `INVALID_TICK`; buy fills round up, sell fills round down.
2. **ETF:** `tick_size: null` → order rejected (`SYMBOL_NOT_TRADABLE`/view-only); the stock table is never applied.
3. **Delivery buy 10 × ₹2,900** (turnover 29,000): STT 29.00, exchange 0.89, SEBI 0.03, GST 0.17, stamp 4.35 → **₹34.44**.
4. **Intraday 100 × ₹500** (turnover 50,000): buy leg 15.00 + 1.54 + 0.05 + 1.50 + 2.99 = **₹21.08**; sell leg 15.00 + 12.50 + 1.54 + 0.05 + 2.99 = **₹32.08**.
5. **USDINR 1 lot at 84.0000** (turnover 84,000): brokerage 20.00, exchange 0.29, SEBI 0.08, stamp 0.08, GST 3.67 → **buy ₹24.12 / sell ₹24.04**; no STT.
6. **JPYINR 1 lot, Yahoo raw 0.5545:** normalised 55.4500 per 100 JPY; turnover = 100,000 × 55.45 ÷ 100 = **₹55,450.00**; fees → **buy ₹19.99 / sell ₹19.93**. A test that yields ₹55,45,000 turnover must fail (×100 bug trap). P&L for a 0.0250 move on 1 lot = ₹25.00.
7. **Crypto:** 0.1% of USDT value at the locked FX rate; changing `fee_pct` in config changes the result with no code change.
8. **Provenance:** every fee line carries `official` or `simulated`; brokerage/spread/slippage/FX markup/crypto fee are `simulated`.
9. **Config discipline:** changing `exch_pct` from 0.00307 back to 0.00297 only changes the exchange and GST lines (proves the rate is config, not code).
