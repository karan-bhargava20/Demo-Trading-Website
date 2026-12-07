# IDEA.md — RiskFree Desk

> Sources: `plan.docx`, `Teck_Stack_Guide_Line.docx`, plus owner decisions in the latest review (Neon + Google login, free access, Render, server-side pricing, offline order watcher).
> Items marked **[Assumption]**, **[Open]** or **[Risk]** are listed in §9.

## 1. One-line pitch
**RiskFree Desk** is a **free**, browser-based **paper-trading platform**: beginners practise trading with virtual money (₹5,00,000, created automatically at first login) on real market charts, with a voice-enabled AI assistant that teaches them the platform.

## 2. Problem
- Beginners lose real money while learning; most free simulators are cluttered, unrealistic (no fees/slippage) or built for experts.
- Pro charting tools are intimidating and desktop-only.
- Scammers misuse brand names to solicit "investments" — users need a clear, repeated warning that RiskFree Desk never takes money.

## 3. Target users
| Segment | Need |
|---|---|
| Absolute beginners (0 yrs – 6 mos) | Simple UI, guardrails, plain-language help, Hindi + English |
| Intermediate learners (1–3 yrs) | Realistic fees/slippage, journal, analytics |
| Experienced traders (3+ yrs) | Advanced mode, more order types and tools (Phase 2) |

**Age brackets (replaces the old ambiguous "15–25"):** `under 15` (not eligible) · **`15–17` (minor)** · `18–24` · `25–34` · `35–44` · `45–54` · `55+`.
We collect a bracket, not a date of birth (data minimisation). Minors follow the policy in §6.

## 4. Value proposition (clear within seconds)
1. **100% risk-free** — virtual money only; we never accept funds.
2. **Free** — free account, no trial clock, no card, no phone number.
3. **Realistic** — real prices, fees, spreads, slippage, stop-loss/target orders, and orders that keep working while you are offline.
4. **Learn while you trade** — risk guardrails, journal, analytics, glossary.
5. **Talk to it** — speak in Hindi, English or Hinglish; the agent replies by voice (English by default) and operates the dashboard. It only *proposes* trades; **you tap Confirm**.
6. **Fast** — loads in under 2.5 s, works on phone and desktop.

## 5. Core user journey
1. **Sign in with Google** (only login method; no phone number, no OTP).
2. **First login (server side, automatic):** user + profile created and a **wallet with ₹5,00,000 is created immediately** (idempotent). Everything downstream (navbar balance, order ticket) therefore always has a wallet to read.
3. **Onboarding gate** — same flow on desktop (modal) and mobile (full-screen), progress saved on the server so it syncs across devices:
   - **Step 1 — IMPORTANT badge (disclaimer, English + Hindi):** educational/anti-fraud notice, contact the in-app **Contact / Report** form (no support mailbox exists yet — `SUPPORT_EMAIL` is added only when a real one is created), button **"I Agree & Continue"** (acceptance stored server-side with a version; shown once per version on any device).
   - **Step 2 — Welcome, <Google name>:** "Your free account is ready." Collects experience (0, 3 mo, 6 mo, 1 yr, 3 yrs, 3+ yrs), preferred language, age bracket → **Continue**. (`under 15`, and `15–17` while minors are disabled, stop here and the new account is purged.)
   - **Step 3 — "VIRTUAL PAPER" badge:** *Choose Your Interface Layout*; ₹5,00,000 shown as already loaded. **Simple Mode** (recommended) vs **Advanced Mode** cards, ✓ top-right on the selected card, **Start trading** shown only after a selection. (Minors: Simple only.)
4. **Dashboard:** navbar (logo · user name · virtual money), sidebar (instrument list), body (chart + order ticket + portfolio).

## 6. Age-gating & minors policy (accepted default — **minors' access stays disabled until parental consent is implemented AND legal review has passed**, D2)
| Bracket | Access |
|---|---|
| under 15 | Not eligible; no account kept |
| **15–17 (minor)** | **Access disabled** by feature flag `MINORS_ENABLED=false` (default). A 15–17 user reaches the age question and then sees *"RiskFree Desk isn't open to under-18s yet"*; the account that first login created is **purged immediately** (no data kept, only an anonymous counter). The flag may be switched on **only when both are true and recorded**: (a) the parental-consent workflow is built and tested, (b) counsel's written sign-off. When enabled: access stays *consent pending* until the parent confirms; then **Simple mode only; delivery equities/ETFs only** (no intraday, shorting, forex or crypto); AI agent **text-only**; no behavioural profiling or marketing; minimal data. |
| 18+ | Full access per mode rules in `RULE.md` |
Age is self-declared; the policy and wording are for legal review before public launch.

## 7. Product pillars → phases
| Pillar | Phase |
|---|---|
| Google login, first-login wallet, onboarding gate, minors flow | 1A |
| Server-side pricing, charts (Candles + Line), indicators, basic line drawings | 1B |
| Order engine, fees/slippage, portfolio & P&L, **offline order watcher** | 1C |
| Position-size calculator, R:R tool, risk acknowledgements, privacy ops, hardening | 1D |
| Journal, analytics, isolated historical replay, advanced chart pack | 2 |
| AI voice agent: **speech → Groq Whisper Large V3 (English text) → Nemotron LLM chain → Fish Audio TTS**, chart snapshot, tool control, order proposals | 3 |

## 8. Principles
- **Free to build and run;** free-tier services and free API keys only. **No local model hosting.**
- **Never trust the browser for prices.** Fill prices are fetched by the server at request time; the watcher uses server-fetched prices.
- **Adaptive UI;** mobile/desktop optimised, works across OSes.
- **Speed:** TTFB < 200–300 ms, LCP < 2.5 s.
- **Secure by default:** encryption, least-privilege DB access, regular maintenance, privacy-first collection.
- **Non-goals:** real-money trading, deposits/withdrawals, broker integration, payments, investment advice, local/self-hosted models (incl. local Whisper), native apps (PWA only), phone/OTP login, **voice-only order confirmation**.

## 9. Assumptions, risks & open questions
| # | Item | Status |
|---|---|---|
| D1 | **Hosting reality.** Render's free web service sleeps after 15 min without inbound traffic and "might restart at any time" (750 free hrs/month). **Owner accepted (Dec 3, 2026):** use an automatic keep-awake service instead of paid hosting. Mitigation stack: **two independent pingers** (offset 5 min) hitting `/healthz` every ≤ 10 min (pick services whose free terms allow it), restart recovery from DB, and **kline catch-up** for missed price moves. Upgrade path: paid always-on instance. | **[Risk, accepted]** |
| D2 | **Minors & privacy law** (India DPDP Act: verifiable parental consent for under-18s). **Owner accepted the §6 policy as the default, with minors' access disabled until consent is implemented and legal review has passed.** | **[Accepted default; gated]** |
| D3 | Wallet is INR-only; USD/USDT instruments converted via USDINR (see `RULE.md` §5). | **[Assumption]** |
| D4 | `yfinance` is unofficial (rate limits, delays, terms-of-use risk). **Owner accepted using it (2026-12-07).** Prices stay labelled "delayed/indicative"; history windows are approximate provider limits. | **[Accepted risk]** |
| D5 | **Chart scope lock — APPROVED (Dec 3, 2026).** Phase 1 = **Candlestick + Line charts**, Trend / Horizontal / Vertical lines and the **Risk/Reward overlay** (via `ISeriesPrimitive`), plus indicators. All other chart features = Phase 2.4. | **[Approved]** |
| D6 | **Voice/AI stack (owner-approved):** Groq `whisper-large-v3` translations → LLM primary `nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free`, backup `nvidia/nemotron-3.5-super-vl:free` → Fish Audio `fish-audio/s2.1-pro-free:free`. Tap-to-confirm; English-only voice at launch. **Evidence 2026-12-07:** Groq Data Controls screenshot — Global ZDR on, Inference APIs ZDR on, Batch/Fine-tuning off ✔; OpenRouter Default Workspace → Observability: **Input & output logging OFF** ✔ (screenshot). **Owner approved OpenRouter and NVIDIA use of inputs and outputs for AI training** and accepted Fish Audio terms. API keys are added manually to the owner's local `.env`; **Phase 0.9 smoke tests are run locally by the owner/dev** (not yet reported). Hindi WER ≈ 27% → "I heard: …" card. | **[Risk; privacy gate cleared pending production sign-off ref]** |
| D7 | Neon free plan: 100 CU-hours/month, scale-to-zero after 5 min, 6-hour restore window, 0.5–1 GB storage (sources differ) — design keeps DB traffic low; own nightly backup. | **[Risk, verify]** |
| D8 | Source typos read as intended ("free trail" → now simply **free**); experience list read as 0, 3 mo, 6 mo, 1 yr, 3 yrs, 3+ yrs. | **[Assumption]** |
| D9 | **NVIDIA free-endpoint terms:** both Nemotron `:free` endpoints log inputs/outputs and use them to improve NVIDIA products; no ZDR. **Owner accepted these terms and reports legal approval for launch (2026-12-07).** Residual: NVIDIA's Trial Terms (§2.6) restrict `:free` use to *internal testing and evaluation (not production)* — the written legal sign-off should expressly cover this before the **production** `public_ai` flag is set. Do not use `provider.zdr=true` on these endpoints. | **[Accepted by owner; residual to confirm in sign-off]** |
| D10 | **Fish Audio free TTS:** retains submitted text and may train on it (no opt-out, no ZDR, no TTL). **Owner accepted (2026-12-07).** Text sent to TTS stays sanitised (no PII) and the consent names it. | **[Accepted by owner]** |
| D11 | **No support mailbox exists.** Owner will create one later; for now the in-app Contact/Report form is the channel. Legal approval of the Privacy Policy/ToS is reported — the finalized UI text must not list a mailbox that does not exist. | **[Accepted; mailbox deferred]** |
| D12 | **Feature-flag sign-offs:** owner supplied local test flags (`voice`, `minors`, `public_ai` = enabled with `LOCAL-DEV-TEST-01/02/03`). These are valid **only for local development**; staging/production fail closed. Production needs real sign-off references; **`minors` also needs the consent workflow built and a counsel sign-off covering it** (the reported legal approval does not mention minors). | **[Local OK; production pending refs]** |

**Resolved by owner:** database = **Neon**; login = **Google only**; OTP/phone removed; free access; API host = **Render free with automatic keep-awake**; wallet at first login; server-side pricing; offline watcher; chart scope approved; voice pipeline = Groq → Nemotron chain → Fish Audio; tap-to-confirm; English-only voice at launch; fee/tick/forex corrections verified; defaults confirmed; **Groq ZDR enabled (screenshot)**; **OpenRouter I/O logging off (screenshot)**; **NVIDIA, OpenRouter and Fish Audio terms accepted**; **yfinance accepted**; **NSE 0.00307% charge locked (NSE/FA/73061)**; **legal review reported approved (ToS, Privacy Policy, AI/voice disclosure, "Not a SEBI-registered advisor / educational use only")**; support mailbox deferred; API keys placed manually in local `.env`.

## 10. Success metrics
- Activation: ≥ 60% of Google sign-ins reach "Start trading".
- Performance: LCP < 2.5 s (p75 mobile), TTFB < 300 ms (p75, static shell).
- Engagement: ≥ 3 paper trades in first session; ≥ 30% use the AI agent in week 1.
- Reliability: ≥ 99% of pending crypto orders trigger within 10 s of the price crossing while the watcher is awake; 100% eventually fill via catch-up after a restart.
- Safety: 0 exposed secrets, 0 cross-user data access, 0 orders created from unconfirmed AI proposals, **0 duplicate wallets, 0 forged-price fills** (guaranteed by critical tests T1–T4 in `IMPLIMENTATION.md` Appendix A).
