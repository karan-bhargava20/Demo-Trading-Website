# PLANS.md — Roadmap

Sizing: **S** ≈ days, **M** ≈ 1–2 weeks, **L** ≈ 3+ weeks (one developer, rough). Tasks, prerequisites and gates: `IMPLIMENTATION.md`. Trading behaviour: `RULE.md`.

## 1. Phase overview
| Phase | Goal | Size | Depends on | Gate (summary) |
|---|---|---|---|---|
| **0 — Foundation & Decisions** | Repo, CI, Neon + Render + Cloudflare, Google OAuth client, AI smoke tests, scope sign-off | S | — | Deployed hello-world incl. DB; D5 signed; AI chain verified |
| **1A — Google Login & Onboarding** | Google sign-in, **wallet created at first login**, onboarding gate, minors flow, least-privilege profile | M | 0 | New user reaches dashboard shell; privilege tests pass |
| **1B — Server Pricing & Charts** | `PriceService` (server-side prices), instruments, candles, live stream, **Candles + Line**, indicators, basic line drawings | M–L | 1A | Live charts; server prices only; scope lock respected |
| **1C — Trading Engine, Portfolio & Offline Watcher** | Orders, fees/slippage, positions, P&L, `tick_sequences`, **24/7 watcher with catch-up** | L | 1B | Ledger reconciles; offline fill + restart tests pass |
| **1D — Guardrails, Privacy Ops & MVP Release** | Position-size calc, R:R, risk acknowledgements, export/delete/backup runbook, hardening | M | 1C | MVP release checklist |
| **2 — Learning Layer** | Journal (trade FK), analytics, **isolated replay**, advanced chart pack | L | 1D | Replay isolation + analytics fixtures |
| **3 — AI Voice Agent** | Voice pipeline (Groq STT → Nemotron chain → Fish TTS), `order_proposals` → tap-confirm → `orders`, breakers for STT/LLM/TTS | L | 1D (2 rec.) | Confirmation gate unbypassable; voice E2E (T5); fallbacks proven |

On 2026-12-09 the owner approved implementing Phase 1D while the Phase 1C forex fill benchmark and live recovery drill were open. On 2026-12-16 the owner reported 15 verified USD/INR fills at 490 ms p95 with the wallet and ledger in agreement. The live drill follows when a fresh `BTCUSDT` server quote permits a pending order and both pingers can be paused safely. See [the Phase 1C and 1D evidence](IMPLIMENTATION.md).

Phase 1D is deployed for testing. Adults-only onboarding, export isolation, Google-confirmed soft deletion, the physical mobile sign-in and reload checks, and stored-backup recovery passed. The private alpha passed with 20 of 23 testers reaching the dashboard and zero P0 bugs. Scheduled staging backups ran successfully December 12–15. The 1D.6 security task passed. The 1D.11 monitoring task passed with the owner-approved GitHub quota alert substitute and the delivered UptimeRobot alert for the isolated stale-watcher drill. The MVP gate still needs the deferred BTCUSDT recovery drill and scheduled 30-day purge evidence. The reported mobile field TTFB p75 of 590 ms meets the Phase 1D limit approved by the owner on 2026-12-16. [Phase 1D release checklist](IMPLIMENTATION.md#phase-1d--guardrails-privacy-ops--mvp-release)

On 2026-12-15 the owner approved implementing Phase 2 in parallel with the open Phase 1D checks. Phase 2 work is verified on a development branch and disposable data before the MVP release gate. [Phase 2 checklist](IMPLIMENTATION.md#phase-2--learning-layer)

## 2. Scope by phase (traceability to `plan.docx`)
**1A** Google sign-in · session handling · first-login user + profile + **₹5,00,000 wallet** (race-proof, test T1) · onboarding gate (disclaimer EN+HI with "I Agree & Continue" → welcome/free account questions → Simple/Advanced cards) · age brackets; **15–17 and under-15 blocked and purged while `MINORS_ENABLED=false`** · column-level update restriction.

**1B** Navbar (logo, name, balance) · sidebar instruments · historical load + cache · **server-side price fetch for orders** · smart routing (Binance WS direct for crypto charts, FastAPI WS for others) · broadcaster · live candle rollover · **chart types: Candles, Line** · timeframes 1m–1D · indicators EMA/SMA/RSI/Volume · drawings: **Trend line, Horizontal line, Vertical line, R:R position overlay, Delete/Undo/Clear** (all via `ISeriesPrimitive`).

**1C** Wallet reset/presets · Market/Limit/SL/SL-M/TP · fees/spread/slippage · positions & P&L · `trades` lifecycle · `tick_sequences` idempotency · **offline watcher** (in-memory registry, 24/7 while ≥1 pending order, Binance bid/ask, catch-up via klines, notifications).

**1D** Position-size calculator (auto-cap 1% risk) · R:R tool on ticket · **risk acknowledgement rules** · tooltips/glossary · data export, deletion, backups, restore drill · security/perf/a11y pass.

**2** Trade journal (FK to `trades`) · analytics · **replay** (`replay_*` tables, server `replay_timestamp`) · **2.4 Advanced chart pack:** Bars, Hollow Candles, Line with markers, Area, Baseline, Heikin Ashi, Renko, Line Break, Kagi, Point & Figure, Volume Candles, Columns, High-Low, Step Line, HLC Area · all other drawing tools (Ray, Rectangle, Price Range, Fib retracement/extension, channels, info line, trend angle, cross line, arrow, path, pen, Elliott, XABCD).

**3** Voice: browser `MediaRecorder` → `/api/voice/stt` → **Groq whisper-large-v3 translations (English text)** → LLM chain (**primary Nemotron 3 Nano Omni → backup Nemotron 3.5 Super VL**) → **Fish Audio S2.1 Pro Free** TTS · text chat · tool control · `propose_order` → `order_proposals` → **tap to confirm** → `orders` · chart snapshot (images) · coaching tips · breakers for STT/LLM/TTS · "I heard: …" transcript card.

## 3. Cross-cutting tracks
| Track | Standard |
|---|---|
| Performance | TTFB < 200–300 ms, LCP < 2.5 s, CLS < 0.1; Lighthouse CI per PR |
| Adaptive UI | 360 px → 4K; touch/mouse/keyboard; Android/iOS/Windows/macOS/Linux |
| Security & privacy | TLS, encryption at rest (Neon), least-privilege roles, RLS, secrets in env, data minimisation, monthly updates |
| Free-tier budget | Neon ≤ 100 CU-h/month; Render ≤ 750 h/month (single service) — tracked in monitoring |
| Accessibility | WCAG 2.1 AA basics |
| Observability | Structured logs without PII, `/healthz`, error tracking, watcher heartbeat metric |

## 4. Risk register
| # | Risk | Impact | Mitigation |
|---|---|---|---|
| R1 | **Render free sleeps (15 min idle) / restarts any time** → watcher not truly 24/7 | Missed/late triggers | **Two** pingers ≤10 min apart (offset); recover registry from DB; **kline catch-up before serving requests**; chaos test T2; upgrade path to paid instance; document SLA honestly |
| R2 | **Neon free: 100 CU-h, scale-to-zero 5 min** → polling DB would exhaust compute and suspend the app | Outage | Watcher reads in-memory registry; DB touched on events + 15-min reconcile only; CU-h monitoring |
| R3 | `yfinance` rate-limit/breakage/terms | Data gaps | Cache, coalescing, backoff, fallback adapter, "delayed" label |
| R4 | Binance HTTP 451 from some cloud regions | Crypto pricing fails | Region **Singapore**, ordered base-URL fallback (`data-api.binance.vision`), verify from deploy region |
| R5 | Free STT/LLM/TTS quotas, latency, Hindi TTS unverified; Groq counts ≥ 10 s per request against daily audio quotas | Voice downtime / cost of quota | Smoke tests T4/T5, ordered chains, breakers for STT/LLM/TTS, per-user daily caps, typed fallback, browser TTS fallback |
| R6 | Prompt injection / unauthorised AI trades | Trust & safety | Tool allow-list, schema validation, `order_proposals` + token gate |
| R7 | Minors (15–17) & DPDP | Legal | Age brackets, restricted features, parental-consent workflow, legal review (D2) |
| R8 | Chart scope creep | Schedule | **SOW lock D5** with written sign-off; primitives for drawings |
| R9 | Session cookies across Cloudflare ↔ Render domains | Login friction (Safari) | Refresh cookie `SameSite=None; Secure`; fall back to silent Google re-login; custom domain later |
| R10 | Single-instance in-memory state | Scale limit | Acceptable for MVP; upgrade path: Redis pub/sub + worker |
| R11 | Replay contaminating live data / look-ahead | Integrity | Separate tables, server-held `replay_timestamp`, tests |
| R12 | **Privacy of free endpoints:** Groq receives audio; free NVIDIA endpoints log prompts and use them to improve products; availability figures disagree between sources (backup 87–99%); primary lacks `response_format` and has ≈ 12% tool errors | Privacy / reliability | Audio never stored, no PII in prompts, one `ai_third_party` consent, chain + breakers, server-side tool validation, tests T4/T5 |
| R13 | Race conditions (double wallet, double spend) and forged client prices | Financial integrity | Advisory lock + partial unique index, wallet row lock, `extra="forbid"`, server-only quotes, tests T1/T3 |
| R14 | **Mistranslation** (Hindi WER ≈ 27%, English-only output, hallucination on silence) → wrong intent | Wrong trade proposals / user confusion | "I heard: …" card, confidence filter, **orders only via structured proposal + tap-confirm**, test T5 |
| R15 | NVIDIA trial endpoints limit use to internal testing and evaluation and log inputs for improvement | Public AI launch compliance | The owner approved production model use and training use. Before launch, verify provider-authorized production routes and file the written sign-off. Omit `provider.zdr=true` on the trial routes. [NVIDIA API Trial Terms §1.4](https://assets.ngc.nvidia.com/products/api-catalog/legal/NVIDIA%20API%20Trial%20Terms%20of%20Service.pdf) |
| R16 | Fish Audio free TTS retains and trains on text, no opt-out | Privacy | **Owner accepted (2026-12-07)**; sanitised text only; consent names it |
| R17 | No support/grievance mailbox | Trust / legal | **Accepted — mailbox deferred**; in-app form; legal text must match reality |

## 5. Decision log
| ID | Decision | Status |
|---|---|---|
| ADR-001 | Frontend hosting: Cloudflare Pages | Decided |
| ADR-002 | API hosting: **Render free**, Singapore, **automatic keep-awake (two pingers) + catch-up** | **Decided — owner accepted** (risk R1) |
| ADR-003 | **DB = Neon; login = Google only; no OTP/phone** | Decided |
| ADR-004 | **STT = Groq `whisper-large-v3` translations endpoint (speech → English text)**; browser Web Speech API **dropped**; local Whisper excluded (no-local-model rule) | Decided (owner architecture) |
| ADR-005 | Money = `Decimal`/paise | Decided |
| ADR-006 | **No trial; free access** | Decided |
| ADR-007 | **Server-side pricing only** (no browser prices) | Decided |
| ADR-008 | **Wallet created at first login** | Decided |
| ADR-009 | **Offline watcher with in-memory registry + 15-min DB reconcile** (deviates from "poll DB every few seconds" to protect Neon free compute) | Decided |
| ADR-010 | **`order_proposals` vs `orders`** terminology and tables | Decided |
| ADR-011 | **Replay isolation:** `replay_*` tables + server `replay_timestamp` | Decided |
| ADR-012 | **Risk rule:** default qty capped at 1% risk; >1% needs logged acknowledgement; >10% hard block | Decided |
| ADR-013 | **Age brackets** with 15–17 split; minors' policy (IDEA §6). **Minors' access disabled (`MINORS_ENABLED=false`) until parental consent is implemented and legal review passed** | **Accepted default; gated** |
| ADR-014 | **Chart scope lock (D5):** Candlestick + Line, Trend/Horizontal/Vertical lines, R:R overlay; everything else Phase 2.4 | **Approved 2026-12-03** |
| ADR-015 | **AI pipeline:** Groq Whisper Large V3 (translate) → LLM chain (primary `nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free`, backup 1 `nvidia/nemotron-3.5-super-vl:free`) → Fish Audio `fish-audio/s2.1-pro-free:free`; reasoning on for chat, off/small for voice; `reasoning_details` kept within a model, stripped on failover; no PII to free endpoints | Decided |
| ADR-018 | **Voice never confirms orders** — tap/click on the confirmation card only; transcript is an English translation | **Approved by owner** |
| ADR-019 | **Reply language:** voice replies **English-only at launch**; Hindi voice replies only after Hindi TTS/STT are tested and approved (`VOICE_REPLY_HINDI`); text chat follows profile language | **Approved by owner** |
| ADR-020 | **Voice launch gate:** the `voice` flag needs a `signoff_ref`. **Privacy verification done (owner, 2026-12-07):** Groq ZDR on (screenshot), OpenRouter I/O logging off (screenshot), Fish Audio/NVIDIA/OpenRouter terms accepted, legal documents approved. **Remaining:** a *production* sign-off reference | **Approved; verification complete — production ref pending** |
| ADR-021 | **No support mailbox (owner will create later):** in-app Contact/Report form + `support_requests`; finalized legal text must not name a mailbox that doesn't exist | Decided; mailbox deferred |
| ADR-022 | **Public AI gate:** the owner approved OpenRouter model use in production and provider training use. Enabling `public_ai` requires a written production `signoff_ref` and provider-authorized routes. | Owner approved; production routes and sign-off pending |
| ADR-023 | **Fees/ticks/forex verified; NSE cash charge 0.00307% LOCKED** (NSE/FA/73061, 27 Feb 2026, effective 1 Mar 2026; ₹306.99 + ₹0.01 per crore each side) | Decided |
| ADR-024 | **Flag sign-offs:** flags `voice`, `minors`, `public_ai`; `LOCAL-DEV-TEST-…` refs valid only with `APP_ENV=local`; staging/production fail closed; `minors` needs consent workflow + counsel sign-off covering it | Decided |
| ADR-025 | **yfinance accepted by the owner (2026-12-07)** as the market-data source for NSE stocks/ETFs/forex (unofficial; labelled delayed/indicative) | Decided |
| ADR-016 | **Critical test suite T1–T4** (login race, Render sleep/restart, tamper, AI chain) is a release gate | Decided |
| ADR-017 | **Catch-up before serving** after boot (R-W8) | Decided |

## 6. Release plan
1. **Private alpha** on the deployed 1D test candidate (≤ 50 users). Record onboarding success and P0 defects for the MVP gate.
2. **Public MVP** after the Phase 1D gate, which includes the alpha results and D2 review.
3. **Phase 2** and **Phase 3** ship behind feature flags per cohort; **voice additionally needs `VOICE_ENABLED` (privacy sign-off, ADR-020)**.

## 7. Open-items register (as of 2026-12-07)
**Closed ✔**
| Item | Evidence |
|---|---|
| Chart scope (D5) | Owner approval 2026-12-03 |
| Keep-awake approach; tap-to-confirm; English-only voice at launch | Owner approval |
| Fee/tick/forex corrections; defaults confirmed | Owner 2026-12-05 |
| **NSE 0.00307% cash charge — LOCKED** | Circular NSE/FA/73061 (27 Feb 2026, effective 1 Mar 2026): ₹306.99 + ₹0.01 per crore each side = ₹307/crore — **I fetched and checked the PDF on 2026-12-07** |
| **Groq ZDR enabled** | Owner's Groq Data Controls screenshot (2026-12-07 16:03): Global ZDR on, Inference APIs ZDR on, Batch off, Fine-tuning off |
| **OpenRouter prompt/response logging OFF** | Owner's screenshot (Default Workspace → Observability, 2026-12-07 16:44): *Input & output logging* off; no trace destination shown enabled. [Screenshot](proofs/openrouter-privacy-2026-12-07.png) shows the switch grey with the knob on the left (OFF). SHA-256: fad55398aa88daed2db7de2c2b959b2a6434451ffabdc2ba6ef2cd4ea89b3e2d. The separate training setting still needs evidence. |
| **OpenRouter and NVIDIA training use approved; Fish Audio terms accepted** | Owner statement 2026-12-07 (D9, D10) |
| **yfinance accepted** (D4) | Owner statement 2026-12-07 |
| **Learning simulator notices** | Owner reviewed the English/Hindi disclaimer, privacy and AI/voice notices, and minors policy. [Learning simulator notices](phase-0-minors-consent-draft.md) |
| **Production model and training approval** | Owner approved OpenRouter models for production and accepted use of eligible data for model training. Consent disclosures and the rule against sending personal data still apply. |
| **Minors policy and monitoring** | Owner accepted the minors policy and reported that the monitoring services are working. The production minors consent workflow and counsel sign-off are still required. |
| Support mailbox deferred; API keys added manually to local `.env` | Owner statement |

**Open ⏳**
| # | Item | Blocks |
|---|---|---|
| 1 | **Production `voice` and `public_ai` flags** follow R-167, R-170 and R-171. `LOCAL-DEV-TEST-01/03` apply only to local tests. | Production launch of voice / AI |
| 2 | The configured NVIDIA trial routes are limited by §1.4. Production requires provider-authorized routes. | Production `public_ai` |
| 3 | **Minors access stays disabled.** R-131 and R-171 apply if the feature is enabled later. | `minors` in production |
| 4 | **OpenRouter Settings → Privacy:** document the account setting for later voice/AI sign-off. The owner accepted the Phase 0 evidence. | Voice/AI sign-off evidence |
| 5 | File provider screenshots and hashes for the later voice/AI gate. [Groq Services Agreement](https://console.groq.com/docs/legal/services-agreement) | Later voice/AI evidence |
| 6 | **T4/T5:** existing provider smoke report accepted for Phase 0. Full browser and production tests remain tied to Phase 3. | Phase 3 gate |
| 7 | **Binance from Render Singapore — passed.** Owner-provided startup logs show REST `bookTicker` and `klines` on `data-api.binance.vision` and a working Binance WebSocket. [Evidence](phase-0-verification.md#render-evidence-2026-12-08) | Phase 0 Binance gate satisfied |
| 8 | The owner accepted the existing pinger and Neon evidence for Phase 0 and waived the Phase 1C 24-hour Neon measurement on 2026-12-09. The live T2 pending-order drill remains open. [Phase 1C gate](IMPLIMENTATION.md#phase-1c--trading-engine-portfolio--offline-watcher) | Phase 1C gate |
| 9 | Per-ETF tick sizes in `instruments.yaml` | ETF trading |
| 10 | Support mailbox (owner, later); legal text must not name a mailbox that doesn't exist | Support channel |
| 11 | Hindi voice replies | Post-launch |

**Phase 1C sequencing (2026-12-09).** The owner approved continuing implementation while Phase 1B Render BTCUSDT history stays open. The owner will check that history when the live drill needs it. [Verification checklist](IMPLIMENTATION.md#phase-1c--trading-engine-portfolio--offline-watcher)

**Phase 0 follow-up evidence.** The live provider probes passed forced primary 429 → live backup with stripped reasoning history, and forced Fish S2.1 429 → live S3 playback bytes. A synthetic voice chain delivered first audio bytes in 1.62 s. Short Hinglish lost its action in both raw transcription and translation. A longer synthetic phrase passed with the existing intent validation. [Implementation evidence](IMPLIMENTATION.md) · [Verification runbook](phase-0-verification.md)

**Chrome and OAuth follow-up:** The Windows Chrome window is running, but the authenticated browser host returned no tab URLs. Dashboard checks remain blocked until the [official Chrome connection](https://help.openai.com/en/articles/20001277-using-the-built-in-browser-in-the-chatgpt-desktop-app) can attach an existing dashboard tab. GOOGLE_CLIENT_ID is now present in the private local environment; live OAuth verification remains pending.

## 8. Change log

**Phase 0 evidence update (2026-12-08).** Both approved models passed the live strawberry reasoning-continuation fixture. With reasoning off, the primary missed the expected answer on one trial. Local checks passed for one empty-reply retry followed by backup and for disabling flags through the environment. [Detailed results and gates](IMPLIMENTATION.md)

**Staging deployment.** Commit `730937f` passed CI, including Lighthouse and secret scanning. The deployed Pages OAuth probe uses the same client ID as local verification. Render serves the verifier route with the staging guard closed. The personal Google sign-in is pending. Fish free-tier speech returned audio and generation IDs for English and Hindi using the provider-selected voice. Passing an explicit `default` voice returned HTTP 400. [CI evidence](https://github.com/karan-bhargava20/Demo-Trading-Website/actions/runs/48038367521)

**Phase 0 coding follow-up.** The local voice harness records browser formats, checks expected intent, and reports provider and playback timing. Automated tests exercise privacy boundaries, silence and Fish fallback. The Neon load probe logs UTC window boundaries and CI checks the web bundle for credential material. [Phase 0 evidence checklist](IMPLIMENTATION.md#phase-0-evidence-checklist)

**Owner decision on Phase 0 evidence.** The owner accepted the monitoring, Neon and AI/voice evidence and approved the learning simulator notices and minors policy. [Phase 0 evidence checklist](IMPLIMENTATION.md#phase-0-evidence-checklist)

**Phase 0 completed on 2026-12-08.** The owner completed the Pages popup test and Chrome displayed **Google ID token verified.** Render returned HTTP 404 to the follow-up empty request, confirming the temporary verifier was closed. Layout and keyboard checks passed at 360 px and 1280 px on the live Pages site. [Phase 0 checklist](IMPLIMENTATION.md#phase-0-evidence-checklist)
- **v1:** IDEA, PLANS, IMPLIMENTATION, AGENTS, TECHINCALS from `plan.docx` + tech-stack guideline.
- **v2:** RULE.md; seven rule corrections.
- **v3:** Neon + Google login, free access, Render free, wallet at first login, server-side pricing, offline watcher, proposals, replay isolation, risk acks, privacy runbook.
- **v4:** minors disabled, chart scope approved, tests T1–T4, Nemotron chain.
- **v5:** voice architecture (Groq → Nemotron → Fish), tap-to-confirm, English-only, voice privacy gate.
- **v6 (2026-12-05):** verified fees/ticks/forex, defaults confirmed, Groq ZDR, support mailbox removed, AI/voice gates.
- **v7 (final, 2026-12-07):** NSE 0.00307% locked with circular; Groq/OpenRouter evidence screenshots; NVIDIA/OpenRouter/Fish Audio/yfinance accepted; legal documents reported approved; local-dev feature flags with fail-closed sign-off refs; mailbox deferred; open-items register reduced to production sign-off, minors consent, smoke tests and connectivity.
