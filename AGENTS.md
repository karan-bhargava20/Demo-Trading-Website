# AGENTS.md — Instructions for AI coding agents

You are building **RiskFree Desk**, a free paper-trading web app. Read this file first, then the files below.

## Read order
1. `IDEA.md` — what/why, journey, minors policy, assumptions (D1–D8)
2. `PLANS.md` — roadmap, risks, decision log (ADRs)
3. `RULE.md` — **the trading rulebook** (instruments, margin, shorting, FX, fees, watcher, risk). It is the single source of truth for trading behaviour. *(If a copy exists at `docs/trading_rulebook.md`, the two must stay identical.)*
4. `IMPLIMENTATION.md` — task list; **each phase has Prerequisites and a Gate**
5. `TECHINCALS.md` — architecture, schema, APIs, runbook

## Hard rules (never break)
1. **Free only.** Free-tier services and free API keys. **No local ML models.** No paid dependency without asking.
2. **Secrets only in env.** Never hard-code/log/ship keys (OpenRouter, Neon URL, Google client secret if used, JWT secret). Only `.env.example` is committed. The browser never talks to the database. Real keys (OpenRouter, Groq, Google, Neon) live only in the owner's local `.env`; never paste them into chat, issues or commits; rotate immediately if exposed.
3. **Never accept a market price from the browser.** Order requests carry no market price. For every order the **server fetches the live price itself at request time** (crypto: Binance REST bid/ask; others: server-side yfinance cache ≤ allowed age). If the server cannot get a fresh price, reject with `PRICE_UNAVAILABLE`. (User-entered limit/trigger prices are order *parameters*, validated against the server price.)
4. **Login is Google only.** Verify the Google ID token on the server; identify users by Google `sub`. **No phone numbers, no OTP.** There is **no trial** — the product is free.
5. **First login creates the wallet** (₹5,00,000) in the same transaction as the user/profile; the operation is idempotent.
6. **Least-privilege data access.** Clients may update only safe profile fields (`display_name`, `avatar_url`, `language`, `ui_mode`). Server-controlled fields (disclaimer acceptance, age bracket, minor/consent status, wallet, anything financial) change **only** through server-side functions/endpoints. Enforced by API schema (`extra="forbid"`) **and** DB column-level grants **and** RLS.
7. **Offline order watcher:** a background loop on the server (independent of any browser session) monitors prices while ≥ 1 pending live order exists and auto-executes triggered orders under `RULE.md`. When no pending orders exist it makes **zero** Binance/yfinance calls. It reads an **in-memory registry** (not the DB) every few seconds; DB reconcile only every `registry_reconcile_seconds` — Neon free compute is limited.
8. **AI never creates orders.** `propose_order` writes an **`order_proposals`** row (non-executable). Only `POST /api/agent/confirm` with a valid single-use token creates an **`orders`** row via the normal order service.
9. **Replay is isolated.** Replay uses `replay_*` tables and a server-held `replay_timestamp`; the live engine and watcher never read them; clients never receive candles after the cursor.
10. **AI voice pipeline & models (owner-approved, verified Dec 2026):** `user speech → Groq whisper-large-v3 /audio/translations (English text) → LLM chain → Fish Audio S2.1 Pro Free TTS → audio`. LLM chain = primary `nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free` → backup 1 `nvidia/nemotron-3.5-super-vl:free` (OpenRouter). "Primary fails" = 429/5xx/timeout (90 s), empty completion after one retry, or invalid tool call after one self-correction. Pass `reasoning_details` back **unmodified within the same model**; **strip** it on failover and when reasoning is off. The primary has **no `response_format`** and ≈ 12% tool-call errors → keep tool schemas flat and validate server-side. **LLM input = text + images only** (reject audio/video/files on chat). **No browser Web Speech API and no local Whisper.** Free NVIDIA endpoints log traffic and Groq receives user audio → **no personal data in prompts; audio only in memory, never stored or logged.** Hide voice controls when `MediaRecorder`/mic is unavailable.
11. **No investment advice, no real money.** The IMPORTANT disclaimer (EN + HI) is Step 1 of the onboarding gate on every platform and stays reachable in the footer/help.
12. **Performance budget:** static-shell TTFB ≤ 300 ms, LCP ≤ 2.5 s (mobile). Breaking it fails the gate.
13. **Stay in phase.** Do not start a phase until its Prerequisites are met; do not mark it done until every Gate item passes. **Phase 1 chart scope is approved and locked (D5):** Candlestick + Line charts, Trend/Horizontal/Vertical lines and the R:R overlay via `ISeriesPrimitive`. Nothing else until Phase 2.4.
14. **Minors are disabled in production.** The `minors` flag (`MINORS_ENABLED`) defaults off. It may be on **locally** with a `LOCAL-DEV-TEST-…` ref for development, but in staging/production it needs the parental-consent workflow built and tested **and** a counsel sign-off that explicitly covers minors. A user outside the allowed ages is told the service isn't open to them and the account is purged.
15. **Concurrency safety.** First login is one transaction with `ON CONFLICT` upserts, an advisory lock per Google `sub`, and a partial unique index (one active wallet per user). Balance checks/reservations run under a **row lock on the wallet** so concurrent orders cannot overspend. Same idempotency key + different body → `IDEMPOTENCY_MISMATCH`.
16. **Boot order after Render sleep/restart:** reload registry → run **catch-up** → only then serve order/cancel requests for affected orders (`RULE.md` R-W8).
17. **Critical tests T1–T4 (`IMPLIMENTATION.md` Appendix A) must stay green in CI:** T1 login race (no duplicate wallets), T2 Render sleep/restart (pending orders), T3 tamper (fake prices/balances), T4 AI chain. Never weaken or skip them to make a build pass.

## Stack (details in TECHINCALS.md)
- Web: React + TypeScript + Vite, Tailwind, TradingView **Lightweight Charts** (v5 plugin API), Zustand, TanStack Query → **Cloudflare Pages**
- API: **FastAPI** on **Render free** (region: Singapore) kept awake by two automatic pingers, SQLAlchemy async + asyncpg, `google-auth`, `httpx`, `yfinance` in a threadpool
- DB: **Neon** Postgres (pooled URL for runtime, direct URL for migrations via Alembic in CI)
- Auth: **Google Identity Services** → server-verified ID token → app session (short-lived access JWT + rotating refresh cookie)
- Crypto data: Binance (browser WS for charts; server REST for fills and the watcher)
- AI: **STT** Groq `whisper-large-v3` (translations → English) · **LLM** OpenRouter primary `nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free`, backup 1 `nvidia/nemotron-3.5-super-vl:free` · **TTS** Fish Audio S2.1 Pro Free (`fish-audio/s2.1-pro-free:free`) → optional S3 Pro free → browser `speechSynthesis` → text

## Repo layout
```
apps/web   apps/api   config/{instruments,rules,holidays}.yaml   migrations/   docs/
.env.example
```

## Commands (update when scaffolding lands)
```
pnpm -C apps/web dev | build | test | lint | typecheck
cd apps/api && uvicorn app.main:app --reload
cd apps/api && pytest -q && ruff check . && mypy .
alembic -c apps/api/alembic.ini upgrade head     # uses DATABASE_URL_DIRECT
pnpm lhci autorun
```

## Conventions
- TypeScript `strict`; Python typed; `pydantic` models at every boundary with `extra="forbid"`.
- Money = `Decimal`/integer paise. Round half up per line item (`RULE.md` R-06).
- DB timestamps UTC; display IST.
- Every endpoint: auth, validation, rate limit, test. Every user-scoped query filters by the authenticated `user_id` and runs with `SET LOCAL app.user_id`.
- Every UI feature: 360 px+, keyboard accessible, touch targets ≥ 44 px; heavy modules lazy-loaded.
- Commit message: `<task-id>: <summary>` (e.g. `1C.7: offline watcher`).

## Definition of done (per task)
- [ ] Code + tests pass; lint/typecheck clean
- [ ] Mobile + desktop verified
- [ ] No secrets in diff or client bundle
- [ ] `IMPLIMENTATION.md` checkbox ticked with gate evidence

## When unsure
Check `IDEA.md §9` and `PLANS.md` decision log. If a decision blocks you, stop and ask the human.
18. **Voice cannot confirm orders (owner-approved).** The transcript is an English machine translation (Hindi WER ≈ 27%). Orders come only from a structured `propose_order` tool call, are shown on a confirmation card with server-computed price/fees/risk, and are created only by an explicit **tap/click** on that card. Always show "I heard: …" to the user.
19. **Voice is English-only at launch (owner-approved).** Voice replies are English; Hindi voice replies (`VOICE_REPLY_HINDI`) stay off until Hindi TTS/STT are tested and the owner approves.
20. **Voice is gated on a recorded sign-off (owner-approved).** Privacy verification is done per the owner (2026-12-07): Groq ZDR enabled (screenshot), OpenRouter I/O logging off (screenshot), Fish Audio/NVIDIA/OpenRouter terms accepted, OpenRouter and NVIDIA training use approved by the owner, legal documents approved, mailbox deferred. The `voice` flag still needs a `signoff_ref`: `LOCAL-DEV-TEST-01` works only when `APP_ENV=local`; production needs a real reference. While off: `/api/voice/stt` → `VOICE_DISABLED`, no mic. Text sent to TTS stays sanitised (no PII).
21. **Public AI is gated on a sign-off (owner-approved).** The `public_ai` flag (`AI_AGENT_ENABLED`) needs a `signoff_ref`. Local dev uses `LOCAL-DEV-TEST-03`. The owner approved the OpenRouter models for production and approved provider training use. Before enabling public AI, record the written sign-off and verify that each production route is authorized by its provider. Both configured NVIDIA free endpoints link to the NVIDIA API Trial Terms. §1.4 limits trial use to internal testing and evaluation and requires a separate subscription for production. Never send `provider.zdr=true` on `:free` NVIDIA calls.
22. **No support email exists.** Never display or hard-code `support@RiskFreeDesk.com`. Use the in-app Contact/Report form; add `SUPPORT_EMAIL` only when a real mailbox exists.
23. **Fees, ticks and forex follow `RULE.md` exactly:** NSE price-based tick table (not a fixed ₹0.05); ETFs view-only until their own tick is verified; JPYINR normalised ×100 and turnover = `units × quote ÷ 100`; GST only on brokerage + exchange + SEBI; rates labelled *official* vs *simulated*. Test T6 must stay green.
24. **Fail closed on sign-off refs.** A `signoff_ref` that starts `LOCAL-DEV-TEST-` is accepted only when `APP_ENV=local`. On startup in staging/production, if any enabled flag carries such a ref, force the flag off and alert. Flag names: `voice` = `VOICE_ENABLED`, `minors` = `MINORS_ENABLED`, `public_ai` = `AI_AGENT_ENABLED`.
25. **Locked fee input:** the NSE cash transaction charge is **0.00307% per side** (NSE/FA/73061, effective 1 Mar 2026); do not change it without a new circular reference.
26. **Local dependencies only.** Install packages in the project-local environment. Use `uv` to install Python packages into the project virtual environment. Never install packages globally.
