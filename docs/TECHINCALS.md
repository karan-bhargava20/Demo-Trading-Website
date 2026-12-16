# TECHINCALS.md — Technical Design

Trading behaviour (instruments, margin, shorting, FX, fees, watcher fill rules, risk rules) lives in **`RULE.md`**. This file covers architecture, schema, APIs, security and operations.

## 1. Architecture
```
 Browser (React PWA, Cloudflare Pages)
   ├─ Google Identity Services ──► ID token ─► POST /api/auth/google
   ├─ REST  ─────────────► FastAPI on Render free (Singapore)
   ├─ WS    ─────────────► FastAPI /ws/stream   (stocks/forex ticks, private order events)
   └─ WS    ─────────────► Binance public stream (crypto chart ticks only; never used for fills)

 FastAPI (single instance)
   ├─ Auth: verify Google ID token → app session
   ├─ PriceService      → Binance REST bookTicker (crypto) / yfinance cache (others)   [server-side prices ONLY]
   ├─ TradingService    → orders, fills, ledger, trades (one transaction per fill)
   ├─ PendingOrderRegistry (in memory) + OfflineWatcher loop (runs with zero browsers)
   ├─ Voice pipeline    → /api/voice/stt → Groq whisper-large-v3 (translations → English text)
   ├─ Agent service     → order_proposals, tools, LLM chain (Nemotron Nano Omni → Nemotron 3.5 Super VL)
   ├─ TTS service       → Fish Audio S2.1 Pro Free via OpenRouter (browser fallback)
   └─ Replay service    → replay_* tables, server-held replay_timestamp

 Neon Postgres (pooled URL at runtime; direct URL for migrations)
 External pinger → GET or HEAD /healthz every ≤ 10 min (keeps Render free awake)
```
No local models. Browser never touches the database.

## 2. Stack (free tier)
| Layer | Choice | Notes (verify limits before launch) |
|---|---|---|
| Web | React 18 + TS + Vite, Tailwind, Zustand, TanStack Query | Route-level code-split |
| Charts | TradingView **Lightweight Charts v5** | Drawings = **`ISeriesPrimitive` plugins**; Phase 1 = Candles + Line only (D5) |
| Web hosting | Cloudflare Pages | CDN; low TTFB |
| API | FastAPI + Uvicorn, SQLAlchemy 2 async + asyncpg, `httpx`, `slowapi`, `google-auth` | **Render free**: sleeps after 15 min without inbound traffic, ~1 min wake, restarts any time, 750 instance-h/month, ephemeral disk. Region **Singapore** (nearest to India; avoids Binance US-IP 451s) |
| DB | **Neon** Postgres | Free: 100 CU-h/month, scale-to-zero after 5 min (cannot be disabled), 6-hour instant-restore window, storage 0.5–1 GB (sources differ). Pooled endpoint = PgBouncer transaction mode → asyncpg `statement_cache_size=0`; Alembic uses the **direct** URL |
| Auth | **Google only** | No phone/OTP |
| Crypto data | Binance | Server REST for fills/watcher; browser WS for charts |
| STT (speech → English text) | **Groq `whisper-large-v3`** via `POST /openai/v1/audio/translations` | Browser records with `MediaRecorder`; no browser Web Speech API; no local Whisper. Free tier: 25 MB cap, audio-seconds quotas, ≥ 10 s counted per request (§9.2) |
| LLM | OpenRouter: primary `nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free` → backup 1 `nvidia/nemotron-3.5-super-vl:free` | Free endpoints are rate-limited and **logged by NVIDIA** (no personal data). Full catalogue in §9.2 |
| TTS | **Fish Audio S2.1 Pro Free** `fish-audio/s2.1-pro-free:free` via OpenRouter `/audio/speech` | Chain: S2.1 → verified S3 Pro free fallback → browser `speechSynthesis` → text only |
| Tests | Vitest, Playwright, pytest, Lighthouse CI | |

## 3. Repo layout
```
apps/web/src/{app,pages,features/{auth,onboarding,chart,trade,portfolio,journal,analytics,replay,agent},components,lib,store}
apps/api/app/{main.py,auth,pricing,market,stream,trading,watcher,journal,analytics,agent,replay,privacy,core}
config/{instruments.yaml,rules.yaml,holidays.yaml}
migrations/ (Alembic)
```

## 4. Auth & sessions (Google only)
1. Browser uses Google Identity Services (button / One Tap) → receives a Google **ID token**.
2. `POST /api/auth/google {credential}` → server verifies with `google.oauth2.id_token.verify_oauth2_token` (checks signature, `aud == GOOGLE_CLIENT_ID`, `iss`, `exp`) and requires `email_verified`.
3. **Race-proof first login — one DB transaction.** Phase 1A uses the API's existing Psycopg driver with both Neon transaction-pool endpoints. The server-only `fn_google_login` function takes the advisory lock before the upsert and returns the account and session IDs.
   ```sql
   SELECT pg_advisory_xact_lock(hashtext($1));              -- serialize logins of the same sub
   INSERT INTO users (google_sub, email) VALUES ($1,$2)
     ON CONFLICT (google_sub) DO UPDATE SET last_login = now() RETURNING id;
   INSERT INTO profiles (user_id, …) VALUES (…) ON CONFLICT (user_id) DO NOTHING;
   WITH w AS (
     INSERT INTO wallets (user_id, currency, initial_paise, cash_paise, status)
     VALUES ($uid,'INR',50000000,50000000,'active')
     ON CONFLICT (user_id) WHERE status='active' DO NOTHING RETURNING id)
   INSERT INTO ledger (wallet_id, ref_type, delta_paise, balance_after)
   SELECT id,'initial_credit',50000000,50000000 FROM w
   ON CONFLICT DO NOTHING;                                   -- partial unique idx (wallet_id) WHERE ref_type='initial_credit'
   ```
   Defence in depth: advisory lock + partial unique indexes mean two simultaneous logins (same or different tokens) can never create a second wallet; if the process dies mid-way the whole transaction rolls back. Proven by test **T1**. Age check follows: `under_15` / `15_17` with `MINORS_ENABLED=false` → `fn_purge_age_blocked` deletes the new rows.
4. Session: **access JWT** (15 min, memory only) + **refresh token** (random, stored hashed in `sessions`, rotating, 30-day idle expiry) in an HttpOnly `Secure` cookie. The deployed direct Render flow uses a cross-site `SameSite=None` cookie, which Safari can block.

   The Phase 1D test rollout routes Google sign-in, refresh, logout, and account deletion through the production Pages build's same-origin worker. The worker accepts the same-origin request, forwards it to Render, and returns the host-only refresh cookie with `SameSite=Lax; Secure; HttpOnly`. It serves those four paths with `Cache-Control: private, no-store`. Vite development continues to use the configured API base. A browser with a Render-hosted cookie needs one Google sign-in to get the new Pages-hosted cookie after rollout. [WebKit cookie policy](https://webkit.org/blog/10218/full-third-party-cookie-blocking-and-more/) · [Pages routing](https://developers.cloudflare.com/pages/functions/routing/)

   With `0009_refresh_reuse` applied, a session keeps consumed refresh hashes through their original expiry. A reused hash revokes the session and its access tokens. Other devices keep their independent sessions. The rotation function handles revocation and the API commits it before returning HTTP 401. Runtime roles have no direct access to the consumed hashes. The web app serializes cookie changes across same-origin tabs with the browser's Web Locks API. [Web Locks API](https://developer.mozilla.org/en-US/docs/Web/API/Web_Locks_API)

5. WebSocket auth: first message `{"op":"auth","token":<access JWT>}`.
6. Re-authentication (Google sign-in within the last 10 min) required for `DELETE /api/me` and `POST /api/me/export`.
7. **Guardian confirmation when the minors flag is enabled.** A 15–17 user remains on onboarding step 2 with `consent_status=pending`. `POST /api/onboarding/guardian` requests an email using Brevo's HTTPS transactional API. Only a keyed email hash and a hash of the 24-hour confirmation token are stored in Neon. The guardian page reads the token from the link fragment and sends it only after an explicit approval. Confirmation advances to step 3, consumes the token, and keeps the user in Simple mode. The `under 15` path remains blocked and purged. Configure `PARENTAL_EMAIL_API_KEY` and `PARENTAL_EMAIL_FROM` on the API for delivery. Keep the minors flag off until the sender and required sign-off are verified.

## 5. Server-side pricing & market data
**Rule: the server never accepts a market price from the browser.** Order bodies (`extra="forbid"`) have no market-price field. User-entered Limit/SL/TP prices are order *parameters*, validated against the server's quote (price band, tick, trigger side).

`PriceService.get_execution_quote(symbol) → {bid, ask, last, ts, source, age_ms}`
| Asset | Source at request time | Failure |
|---|---|---|
| Crypto | Binance REST `GET /api/v3/ticker/bookTicker?symbol=…` through the ordered base list `[data-api.binance.vision, api.binance.com]` (451/403/timeout → next); timeout 2 s; require age ≤ 2 s | `PRICE_UNAVAILABLE` (no fallback to browser/stale cache) |
| Stocks/ETFs/forex | Server cache from the yfinance poller; if older than 5 s, one coalesced fresh fetch; staleness per `RULE.md` R-37 | `STALE_FEED` / `PRICE_UNAVAILABLE` |
| USD→INR | `USDINR=X` per `RULE.md` §5 (exempt from R-37; ≤ 5 days) | `FX_UNAVAILABLE` |

**Instrument metadata & ticks (`RULE.md` R-14, R-22):** `instruments.yaml` carries class, source, `tick_size` (ETFs/forex), lot, `quote_per_units`; `config/tick_sizes.yaml` holds NSE's price-based equity table (reference = previous month-end close, refreshed monthly). **JPYINR is normalised ×100 at the data boundary** (Yahoo per-1-JPY → NSE per-100-JPY) so charts, tickets, triggers and P&L all use one basis; turnover = `units × quote ÷ quote_per_units`. An ETF without a verified tick is view-only. yfinance history windows are approximate provider limits, not promises.

Charts load authenticated history at `GET /api/candles`, with server coalescing and backoff and a bounded browser session cache. Yahoo charts use `/ws/stream`; crypto charts use Binance's public kline WebSocket. Hiding the tab removes the chart and closes the subscription. Returning fetches history before reconnecting. The equity navbar reads `GET /api/portfolio`. Phase 1B's portfolio contains the existing cash wallet; positions and margin accounting arrive in Phase 1C.

Render builds from `apps/api`. Edit the canonical market files under `config/`, then use `uv run --locked python -m app.market_config_bundle` from `apps/api` to refresh the packaged copy. CI checks that the bundle matches the canonical files. Update the equity and currency holiday lists when NSE publishes the next calendar; an uncatalogued year displays market hours as unavailable.

WS protocol (JSON): `→ auth | sub | unsub | ping`, `← tick | status | order (private) | pong`.

## 6. Data model (Neon Postgres)
Money = integer paise / `NUMERIC`; timestamps UTC. All user tables carry `user_id` and RLS.

| Table | Key columns / notes |
|---|---|
| `users` | `id uuid`, `google_sub` UNIQUE, `email`, `created_at`, `last_login`, `deleted_at` (soft delete) |
| `profiles` | `user_id`, `display_name`, `avatar_url`, `language`, `ui_mode` *(client-editable)* · `age_bracket` (`under_15,15_17,18_24,25_34,35_44,45_54,55_plus`), `is_minor`, `consent_status` (`n/a,pending,active,revoked`), `experience`, `disclaimer_version`, `disclaimer_ack_at`, `onboarding_step` *(server-controlled)* |
| `sessions` | `id`, `user_id`, `refresh_hash`, `expires_at`, `revoked_at`, `ua_hash` |
| `consents` | `user_id`, `type` (`disclaimer`, `privacy`, `terms`, `ai_third_party`), `version`, `accepted_at` |
| `parental_consents` | `user_id`, `parent_email_hash`, `status`, `requested_at`, `verified_at`, `confirmation_hash`, `confirmation_expires_at` (confirmation fields cleared on approval) |
| `wallets` | `id`, `user_id`, `currency='INR'`, `initial_paise`, `cash_paise`, `status` (active/archived) · partial UNIQUE (`user_id`) WHERE active |
| `orders` | `id`, `user_id`, `wallet_id`, `symbol`, `side`, `type`, `product`, `qty`, `limit_price`, `trigger_price`, `validity`, `parent_id`, `oco_group`, `status` (`pending,filled,cancelled,cancelled_insufficient_funds,expired,rejected`), `source` (`manual,ai,system`), `proposal_id` UNIQUE NULL FK→`order_proposals`, `idem_key`, `idem_body_hash`, `catch_up bool`, `created_at` — **live only**. UNIQUE (`user_id`,`idem_key`); same key + different `idem_body_hash` → `IDEMPOTENCY_MISMATCH` |
| `order_proposals` | `id`, `user_id`, `params jsonb`, `params_hash`, `token_hash` UNIQUE, `status` (`proposed,confirmed,expired,cancelled,rejected`), `expires_at`, `order_id` NULL FK→`orders`, `created_at`, `confirmed_at` — **non-executable drafts** |
| `fills` | `id`, `order_id`, `trade_id`, `tick_seq`, `price`, `qty`, `fees_json`, `slippage_bps`, `fx_rate`, **`quote_json`** (the server quote used: bid/ask/source/age), `ts` · UNIQUE (`order_id`,`tick_seq`) |
| `tick_sequences` | PostgreSQL identity `id BIGINT`, `symbol`, `tick_key`, `source`, `bid`, `ask`, `last`, `observed_at` · unique (`symbol`,`tick_key`). Written on fills and stop-limit activation. Raw ticks older than 30 days are pruned during reconciliation. A fill retains its tick ID and the full execution quote. |
| `trades` | `id`, `user_id`, `wallet_id`, `symbol`, `product`, `side`, `opened_at`, `closed_at`, `qty`, `avg_entry`, `avg_exit`, `gross_pnl_paise`, `fees_paise`, `net_pnl_paise`, `status`, `close_reason` (`manual,sl,tp,auto_square_off,stop_out`) — one round trip per row |
| `positions` | `wallet_id`, `symbol`, `product`, `qty`, `avg_price`, `realized_paise` |
| `ledger` | append-only: `wallet_id`, `ref_type`, `ref_id`, `delta_paise`, `balance_after`, `ts` |
| `risk_acks` | `order_id`, `risk_pct`, `equity_paise`, `kind` (`over_1pct,no_stop`), `ack_at` |
| `notifications` | `id`, `user_id`, `type` (`order_filled`, `order_cancelled`…), `payload`, `created_at`, `read_at` |
| `watcher_state` | `key`, `value`, `updated_at` (heartbeat, last_ok_at) |
| `journal_entries` *(Phase 2)* | One entry per closed trade. `(trade_id,user_id)` references `trades(id,user_id)` with `ON DELETE CASCADE`. A trigger logs closures in the fill transaction. The scoped runtime role can edit only `notes` and mistake `tags`. The API derives the `AUTO_CLOSED` marker from the closing reason. |
| `replay_sessions` *(Phase 2)* | `id`, `user_id`, `symbol`, `start_ts`, `replay_timestamp` (cursor, **server-held**), `speed`, `status` |
| `replay_wallets`, `replay_orders`, `replay_fills`, `replay_positions` *(Phase 2)* | same shapes as live tables, keyed by `replay_session_id`; **never read by the live engine or watcher** |
| `usage_events` | append-only: `id`, `user_id`, `feature_key`, `event`, `meta jsonb`, `created_at` — raw interactions for coaching & abuse analysis; purged at 90 days |
| `usage_counters` | `user_id`, `day`, `metric` (`llm_calls,tts_chars,tokens,orders,…`), `count` · PK (`user_id`,`day`,`metric`) — metering / rate limits |
| `feature_usage` | `user_id`, `feature_key`, `first_used_at`, `last_used_at`, `use_count` — what the coach says the user hasn't tried yet |
| `data_requests` | `id`, `user_id`, `type` (export/delete), `status`, `requested_at`, `completed_at` |
| `feature_flags` | `key` (`voice` · `minors` · `public_ai`), `enabled`, `signoff_ref`, `signoff_kind` (`local-dev` | `production`), `changed_by`, `changed_at`. Env aliases: `VOICE_ENABLED`, `MINORS_ENABLED`, `AI_AGENT_ENABLED`. DB `CHECK`: `enabled` ⇒ `signoff_ref IS NOT NULL`. **App rule:** `LOCAL-DEV-TEST-…` refs are valid only when `APP_ENV=local`; in staging/production startup forces such flags off (fail closed) and alerts. `config/feature_flags.local.json` (local only): `{"voice":{"enabled":true,"signoff_ref":"LOCAL-DEV-TEST-01"},"minors":{"enabled":true,"signoff_ref":"LOCAL-DEV-TEST-02"},"public_ai":{"enabled":true,"signoff_ref":"LOCAL-DEV-TEST-03"}}` |
| `support_requests` | `id`, `user_id` NULL, `category`, `message`, `reply_email` NULL (only if the user volunteers it), `status`, `created_at` — in-app Contact/Report form (no support mailbox exists); purged at 12 months |
| `deletion_ledger` | `user_hash`, `deleted_at` — lets a restore re-apply deletions (kept 35 days) |

**Terminology:** an *order proposal* is a non-executable AI draft; a *pending order* is a live resting row in `orders` with `status='pending'`. An AI action can never produce a pending order before the user confirms.

## 7. DB roles, privileges and RLS (least privilege)
The browser has **no** DB access. Defence in depth inside the API:
| Role | Used for | Rights |
|---|---|---|
| `app_owner` | Alembic migrations (direct URL), owns SECURITY DEFINER functions | DDL |
| `app_user_ops` | user-scoped endpoints (`PATCH /api/me`, reads) | `SELECT` on own rows (RLS); **column-level `UPDATE (display_name, avatar_url, language, ui_mode)` on `profiles` only** |
| `app_server_ops` | trading, watcher, auth, privacy jobs, sensitive flags | broader DML; sensitive profile changes **only via functions** |
```sql
REVOKE ALL ON profiles FROM app_user_ops;
GRANT SELECT ON profiles TO app_user_ops;
GRANT UPDATE (display_name, avatar_url, language, ui_mode) ON profiles TO app_user_ops;
ALTER TABLE profiles ENABLE ROW LEVEL SECURITY;
CREATE POLICY profiles_self ON profiles
  USING (user_id = current_setting('app.user_id')::uuid)
  WITH CHECK (user_id = current_setting('app.user_id')::uuid);
-- sensitive, server-controlled changes:
CREATE FUNCTION fn_ack_disclaimer(p_user uuid, p_version text) RETURNS void
  LANGUAGE sql SECURITY DEFINER SET search_path = public AS $$ ... $$;
GRANT EXECUTE ON FUNCTION fn_ack_disclaimer, fn_complete_onboarding,
  fn_set_age_bracket, fn_set_consent_status TO app_server_ops;
```
Every request opens a transaction with `SET LOCAL app.user_id = '<uuid>'` (works with transaction-mode pooling). API bodies use `extra="forbid"`, so a request that tries `age_bracket`, `disclaimer_ack_at`, `consent_status`, wallet fields etc. gets **422** before reaching SQL; if code were ever wrong, the DB would still answer *permission denied*. Age bracket is set once; changes require a server function with audit (stops minors flipping to adult).

## 8. Offline order watcher (24/7 while orders exist)
**Goal:** auto-execute pending orders (crypto first) with no user online, without wasting Neon/Render free-tier resources.

**Components**
- `PendingOrderRegistry` — in-memory `symbol → [order snapshots]`, **live orders only** (never replay). Loaded from DB at boot; updated synchronously on create/cancel/expire/fill.
- `OfflineWatcher` — an asyncio task started at app startup, independent of WebSockets/sessions.

**Loop (every `watcher_interval_seconds`, default 3)**
1. Read the registry (memory — **no DB query**). If **empty → state `idle`, make no Binance/yfinance call**, sleep.
2. Else group symbols: crypto → **one batched** Binance REST `bookTicker?symbols=[…]` (ordered bases, 451-aware); equities/forex → yfinance only inside market hours at a gentler interval (`RULE.md` §4).
3. Evaluate each order against server-fetched bid/ask (`RULE.md` §8, R-W1–W6). On trigger: assign `tick_seq`, insert the `tick_sequences` row, run `TradingService.fill()` (same code as manual orders; one transaction; idempotent on `(order_id, tick_seq)`; trigger-time solvency check R-84a).
4. After a fill: update registry, insert `notifications`, push a WS event if the user is connected.

**DB touch policy (Neon):** DB is used on order create/cancel/fill and by a **reconcile + heartbeat every `registry_reconcile_seconds` (default 900)**, and only while the registry is non-empty. 100 CU-h ≈ 400 h at 0.25 CU, so continuous per-second DB polling would suspend the project mid-month; the in-memory registry avoids that. *(This deliberately replaces "poll the DB every few seconds"; the memory check is as frequent but free.)*

The margin monitor uses a separate in-memory view of open leveraged positions for warning, stop-out and square-off. It polls only during market hours and uses the shared quote cache. It opens a trading transaction only when a margin rule requires action. The pending-order watcher remains idle with an empty order registry.

**Boot sequence & request gating (R-W8):** 1) connect to Neon (retry with backoff while it wakes) → 2) reload the registry from DB → 3) run **catch-up** for every pending order (klines from `max(created_at, last_ok_at)`) → 4) mark `ready`. `/healthz` (liveness, no DB) answers immediately; `/readyz` returns 503 until step 4 finishes or `catch_up_max_seconds` (20 s) elapses, after which the service serves with **per-order locks** so a cancel/modify cannot overtake an unfinished catch-up for the same order. Rationale: if the price crossed while the server slept, the order is treated as filled before any later cancel (as on a real exchange); the UI says "filled while the server was away".
**Durability:** an order row is committed **before** the API acknowledges it and before it enters the registry; a crash between the two is repaired by the next boot/reconcile.

**Render free-tier survival**
- `/healthz` is cheap (no DB) and reports `{watcher, pending, last_tick_age_s}`; **two independent automatic pingers** (offset by 5 min, each ≤ 10 min apart; pick services whose free terms allow it) call it so the service never idles for 15 min (owner-accepted approach). One service uses ≈ 744 of 750 free hours — **do not add a second free service to the same workspace.** Test **T2** proves behaviour when both pingers fail (service sleeps, wakes on request, recovers).
- Render may restart the instance at any time: on boot the registry reloads from DB and **catch-up** runs: for each pending order, scan Binance 1m klines (paged) from `max(order.created_at, watcher_state.last_ok_at)` to now and apply `RULE.md` R-W4 prices, flagging `catch_up=true`.
- Outbound polling is small (one batched call per interval). Keep it that way; Render can suspend free services with uncommonly high outbound traffic.
- Honest SLA: free hosting gives best-effort 24/7; catch-up guarantees *eventual* correct fills, not instant ones. Upgrade path: paid always-on instance (no spin-down).

## 9. AI voice agent (Phase 3)

### 9.1 Core architecture (owner-approved)
```
User speaks  (Hindi / English / Hinglish / other languages)
   │  browser: MediaRecorder, push-to-talk, ≤ 30 s, webm/opus or mp4/aac
   ▼
POST /api/voice/stt ─ FastAPI ─►  Groq · Whisper Large V3
                                   POST /openai/v1/audio/translations   (speech → English text)
   ▼
English text   (shown to the user as "I heard: …")
   ▼
LLM routing  (FastAPI: ordered chain + circuit breaker)
   Primary  : nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free
   Backup 1 : nvidia/nemotron-3.5-super-vl:free        ← if primary fails
   ▼
LLM response text  (+ tool calls → UI actions / order_proposals)
   ▼
Fish Audio S2.1 Pro Free   POST /api/v1/audio/speech  (text → speech)
   ▼
Generated voice output → audio returned to the user
```
Consequences of this design: **(a)** only *English text* reaches the LLM — user audio goes to Groq and nowhere else (never to NVIDIA); **(b)** no browser Web Speech API and no locally hosted Whisper (no-local-model rule); **(c)** voice works in any browser with `MediaRecorder`; **(d)** replies are English by default (see §9.4).

### 9.2 Model catalogue

**① Speech-to-English: Groq `whisper-large-v3`** (the only Groq model that supports translation; `whisper-large-v3-turbo` is transcription-only, so it is *not* used on this path)
| Item | Detail |
|---|---|
| Endpoint | `POST https://api.groq.com/openai/v1/audio/translations` — "translate audio to English text". The `language` field accepts only `en`. (`/audio/transcriptions` exists but is not on the core path.) |
| Architecture | Transformer encoder–decoder, 1,550 M parameters, 128 Mel bins, 99+ languages; trained on 1 M h weakly + 4 M h pseudo-labelled audio |
| Audio | 30-second window; min 10 s counted per request on Groq; formats flac, mp3, mp4/m4a, mpeg, mpga, ogg, wav, webm; only the first track is used |
| Free-tier limits | 25 MB upload cap (100 MB on paid); quotas in requests/min, requests/day, audio-seconds/hour, audio-seconds/day (see Groq console; free tier has daily audio limits). Each request counts **≥ 10 audio-seconds** against audio quotas |
| Speed / accuracy | ≈ 189× real time; WER ≈ 8–10% overall (model card 8.4% short-form, Groq 10.3%); **Hindi WER ≈ 26.8%** (Vaani benchmark) → expect mistakes on Hindi/Hinglish |
| Request config | `model=whisper-large-v3`, `response_format=verbose_json`, `temperature=0`, `prompt` = domain spelling hints (≤ 224 tokens: NIFTY, BANKNIFTY, stop-loss, limit order, ticker names…) — hints, not instructions |
| Quality filter | Drop segments with `no_speech_prob > 0.6` or `avg_logprob < −1.0`; nothing left → "I didn't catch that" (no LLM call). Known failure modes: hallucination on silence/noise, repetition loops |
| Errors | 400 corrupt/empty → fix client; 413 > 25 MB (cannot happen with our caps); **429 → honour `retry-after`**, open the STT breaker, fall back to typed input; 5xx/connection → backoff 2 s, 4 s, 8 s (max 3) |
| Privacy | Audio is sent to Groq; kept **in memory only** (never written to disk/DB/logs); covered by `ai_third_party` consent. **Evidence (owner, 2026-12-07 16:03): Groq Data Controls shows Global ZDR enabled, Inference APIs ZDR enabled, Batch and Fine-tuning off; Groq may not train on inputs/outputs.** Legal documents (ToS, Privacy Policy, AI/voice disclosure) reported approved. Voice still needs a *production* `signoff_ref` (the `LOCAL-DEV-TEST-01` ref is local-only). |
| Out of scope | Hugging Face self-hosting / Colab (violates the no-local-model rule) |

**② Primary LLM: `nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free`**
| Item | Detail |
|---|---|
| Architecture | 30 B-parameter MoE hybrid Transformer-Mamba, **3 B active** per token (+ Conv3D video layers, EVS) |
| Modalities | In: text, image, video, audio · Out: text. **We send text + image only** |
| Limits | Context 256 K; max completion 65,536; reasoning budget up to 16,384 (`reasoning.enabled`) |
| Provider / price | NVIDIA only (no routing fallback), $0 in/out |
| Performance (P50) | ~83–87 tok/s; TTFT ~0.6 s; end-to-end ~6 s (P90–P99 can reach 37 s–300 s+); availability ≈ 99.38% (3-day) |
| Tools | `tools`/`tool_choice` supported, **tool-call error rate ≈ 12.2%** → keep schemas flat; validate; self-correct once |
| **No `response_format`** | Cannot enforce JSON → ask for a fenced JSON block, strip fences, `json.loads`, JSON-Schema validate; one repair retry |
| Reasoning | Enable for complex analysis; disable for fast replies. Empty completion usually means reasoning consumed `max_tokens` → retry with higher `max_tokens` or reasoning off |
| Privacy and production | The free NVIDIA endpoints log prompts, images and outputs for product improvement. Keep personal data, faces and voices out of prompts. The owner approved production model use and training use. The configured NVIDIA free routes link to trial terms. §1.4 requires separate production authorization before these routes can be used for public AI. Omit `provider.zdr=true` on the current free calls. OpenRouter workspace input/output logging is off. The account Privacy setting has its own evidence. [NVIDIA trial terms](https://assets.ngc.nvidia.com/products/api-catalog/legal/NVIDIA%20API%20Trial%20Terms%20of%20Service.pdf) · [Observability screenshot](proofs/openrouter-privacy-2026-12-07.png) |

**③ Backup 1 LLM: `nvidia/nemotron-3.5-super-vl:free`**
| Item | Detail |
|---|---|
| Architecture | Hybrid Mamba-Transformer MoE with multi-token prediction, **120 B total / 12 B active** |
| Modalities | In: text, images, documents, GUI screenshots, video · Out: text. **We send text + image only** |
| Limits | Context **1 M**; max completion 131,072 |
| Provider / price | NVIDIA only, $0 |
| Performance | P50 TTFT ~1.24 s, ~80 tok/s, availability ≈ 99.87% (3-day); **P95 TTFT 6.8 s and end-to-end up to ~59 s** with long reasoning |
| Tools / structure | `tools` + **`response_format` JSON Schema supported** (structured-output error ≈ 0.03%); tool-call error rate ≈ 3.2% |
| Reasoning | On by default; control with `reasoning` effort/`max_tokens` budget (none/0 for fast OCR-style answers) |
| Weak spots | Autonomous terminal/CLI and multi-step SaaS automation — irrelevant to this app |
| Privacy | Same free-endpoint logging, training use and trial-terms restriction as ②; the same PII rules |
*Availability numbers differ by page/date (an earlier check of the backup's page showed ≈ 87–90%); treat all as indicative and measure them in T4/T5.*

**④ TTS: Fish Audio S2.1 Pro Free — `fish-audio/s2.1-pro-free:free`**
| Item | Detail |
|---|---|
| Endpoint | `POST https://openrouter.ai/api/v1/audio/speech`. Regular speech requests return raw audio. A request with `timestamp_granularities: ["word"]` returned JSON with base64 audio and word timings for both tested models. |
| Request | Send the model, sanitized text, format (`mp3` or `pcm`), optional `instructions`, and `provider: {"only":["fish-audio"]}`. Both models accepted `speed: 1.0`. Omit `voice` for the provider-selected voice. A literal `default` returned HTTP 400 on both endpoints. Only set `TTS_VOICE_ID` to a verified Fish voice reference. [Live settings evidence](phase-0-verification.md#fish-audio-settings) |
| Performance | P50 ≈ 0.83 s to start playback; uptime ≈ 99.89%, 3-day availability ≈ 99.77%; **no production SLA**; single provider; strict free rate limits; no EU routing |
| Handling | Check `status==200` **and** an `audio/*` `Content-Type` before streaming/saving; log `X-Generation-Id`; 429 → backoff with jitter; chunk long text by sentence |
| Fallback chain | S2.1 Pro Free → `fish-audio/s3-pro:free` (verified) → browser `speechSynthesis` → text only |
| Language | Hindi quality **unverified** (Phase 0.9) |
| Privacy / terms (owner's review) | Submitted text is "User Content": **retained, may be used to improve models, no opt-out, no ZDR, no TTL**; deletion by emailing Fish Audio support (already-trained content stays). **Owner accepted (2026-12-07)** → keep sending **sanitised text only** (R-169); the `ai_third_party` consent names it |

### 9.3 Routing & failure rules
- **"Primary fails"** = HTTP 429/5xx or timeout (**90 s**, because P90–P95 end-to-end latency is 37–75 s), an **empty completion** after one retry (larger `max_tokens`, or reasoning off), **or an invalid tool call after one self-correction turn** (feed the validation error back to the model). Then call Backup 1. Both failing → breaker opens → "agent is resting" message; typed help still works.
- **Breaker** per provider (LLM models, STT, TTS): after `N` failures in `W` s → open for `cooldown`; one half-open probe to recover.
- **Reasoning policy:** typed chat → reasoning on (primary `reasoning.enabled=true`; backup `reasoning.max_tokens` budget). **Voice turns → reasoning off or a small budget** (`LLM_VOICE_REASONING`) and `max_tokens` ≈ 512 so spoken answers start fast; long analysis is shown in chat with a short spoken summary. When reasoning is off for a turn, send the history **without** `reasoning_details`.
- **Structured output:** Backup 1 may use `response_format` JSON Schema; the primary never does. **Tool schemas stay flat and few** (primary tool error ≈ 12%); every call is validated server-side (Pydantic/JSON Schema).
- **Images:** client downsizes to ≤ 1536 px long edge (JPEG/WebP q≈85), base64 data URI.
- We do **not** use OpenRouter's `models` fallback array: we need per-model `reasoning_details` handling, our own breaker, and per-provider metrics.

### 9.4 Voice pipeline details
**Client**
- Push-to-talk button → `MediaRecorder` (mono). `mimeType` = `audio/webm;codecs=opus` if supported, else `audio/mp4`. Max **30 s**; clips < 0.4 s are discarded (each request counts ≥ 10 s of Groq quota).
- Feature detection: show the mic only if `navigator.mediaDevices.getUserMedia` and `MediaRecorder` exist and permission is granted; otherwise **hide voice controls** and keep typed chat. `Permissions-Policy: microphone=(self)`.
- Show the English transcript card **"I heard: …"** (editable for ~1.5 s, then auto-sent). Audio playback is unlocked by the first user tap (iOS autoplay rules). Barge-in cancels playback and in-flight LLM/TTS requests.

**Server**
- `POST /api/voice/stt` (multipart): auth → rate limit → daily STT quota → validate MIME allow-list (webm, mp4/m4a, ogg, wav, mp3, flac), size ≤ 2 MB, duration ≤ 30 s → Groq translations → quality filter → `{text, dropped_segments, request_id}`. **Audio is never persisted or logged.** The client then calls `/api/agent/chat` with the text.
- TTS: `POST /api/tts` splits the reply into sentences (≈ ≤ 300 chars each), strips markdown, spells out ₹ amounts and tickers, calls the TTS chain, streams chunks; in-memory LRU cache keyed by hash(text, voice, speed).
- **Reply language (owner-approved):** voice replies are **English-only at launch**. Text chat replies follow the profile language. Hindi voice replies (`VOICE_REPLY_HINDI`) come later, only after Hindi TTS and Hindi/Hinglish translation quality are tested and approved.

**Latency targets (verify in T5):** STT p75 ≤ 1.5 s · LLM first token p75 ≤ 3 s (voice, reasoning off) · TTS first audio p75 ≤ 2 s → **time to first audio p75 ≤ 7 s**; long tails accepted and handled by a "still thinking" state at 8 s.

**Quotas:** per user per day — STT requests, LLM calls, TTS characters (`usage_counters`); a global guard keeps total STT audio-seconds under Groq's free daily/hourly limits (each request counts ≥ 10 s).

### 9.5 Voice-specific safety
- The transcript is an **English machine translation** of what the user said (Hindi WER ≈ 27%). Therefore **an order is never built from transcript text alone and can never be confirmed by voice.** `propose_order` returns structured parameters; the UI shows a confirmation card with symbol, side, qty, **server-computed** price/fees/risk %, and the order exists only after an explicit **tap/click** on that card. Voice may read the card aloud.
- "I heard: …" makes mistranslations visible; the hallucination filter and client-side silence trimming reduce phantom commands.
- Privacy: audio → Groq only; English text → NVIDIA free endpoints (logged) and, for replies, Fish Audio (text only). One consent (`ai_third_party`) names Groq, OpenRouter, NVIDIA and Fish Audio and discloses OpenRouter and NVIDIA training use. No PII in prompts. Minors are disabled.

### 9.6 Request skeletons (server, async)
```python
LLM_HEADERS = {"Authorization": f"Bearer {OPENROUTER_API_KEY}", "Content-Type": "application/json"}  # on EVERY call

async def call_llm(model, messages, tools=None, reasoning=True, max_tokens=4096):
    body = {"model": model, "messages": messages, "max_tokens": max_tokens, "temperature": 0.2}
    body["reasoning"] = {"enabled": True} if reasoning else {"enabled": False}
    if tools: body["tools"] = tools
    r = await client.post("https://openrouter.ai/api/v1/chat/completions", headers=LLM_HEADERS, json=body, timeout=90)
    r.raise_for_status(); msg = r.json()["choices"][0]["message"]       # check shape before use
    return msg                                                          # content, tool_calls, reasoning_details

async def stt_to_english(audio: bytes, filename: str, mime: str):
    r = await client.post("https://api.groq.com/openai/v1/audio/translations",
        headers={"Authorization": f"Bearer {GROQ_API_KEY}"},
        files={"file": (filename, audio, mime)},
        data={"model": "whisper-large-v3", "response_format": "verbose_json",
              "temperature": "0", "prompt": DOMAIN_HINTS},
        timeout=30)
    ...  # 429 → honour retry-after; filter segments by no_speech_prob / avg_logprob

async def tts(text: str, voice: str | None = None):
    body = {"model": TTS_MODEL, "input": text, "response_format": "mp3", "speed": 1.0,
            "provider": {"only": ["fish-audio"]}}
    if voice: body["voice"] = voice
    r = await client.post("https://openrouter.ai/api/v1/audio/speech", headers=LLM_HEADERS, json=body, timeout=30)
    if r.status_code != 200 or "audio" not in r.headers.get("content-type", ""):
        raise TtsError(r.text)                                          # JSON error, not audio
    return r.content, r.headers.get("X-Generation-Id")
```

### 9.7 Reasoning continuity
Store each assistant message exactly as returned — `{"role":"assistant","content":…,"tool_calls":…,"reasoning_details":…}` — and pass it back **unmodified** on the next turn (including after tool results). History lives in memory per session (TTL 30 min); a restart starts a fresh conversation and tells the user. **When failing over to a different model, or when reasoning is off for the turn, strip `reasoning_details`.** Reasoning text is never shown in the UI.

### 9.8 Input policy, tools, proposals
**LLM input policy:** text + images only (PNG/JPEG/WebP, ≤ ~1.5 MB after downscale). Audio/video/files are rejected on `/api/agent/chat` (voice goes only through `/api/voice/stt`). Minors (if ever enabled): text only.

**Tools (schema-validated, allow-listed):** `set_symbol`, `set_timeframe`, `set_chart_type`, `add_indicator`, `remove_indicator` (UI actions) · `get_quote`, `get_chart_summary`, `get_portfolio`, `explain_term` (read-only, compact stats) · `calc_position_size`, `calc_portfolio_stats` (deterministic maths) · **`propose_order`**.

**Tool contract review · 2026-12-16**

| Tool group | Contract for implementation |
|---|---|
| Chart controls | Validate instruments, timeframes, chart types and indicators against the existing catalogue and the current workspace's mode and feature access. |
| Quote, chart summary, portfolio and glossary | Use the server's market data, the authenticated user's scoped portfolio and the project glossary. Pass compact results to the model without account identifiers. |
| Position size and portfolio statistics | Use the trading service's risk-size preview for lot sizes, available funds and server pricing. Apply the deterministic volatility and Sharpe calculations below. |
| `propose_order` | Validate the terms against the shared `OrderInput` constraints. The model can provide limit and trigger parameters when applicable. The server supplies the execution quote, fees, user and wallet. Any required risk or no-stop acknowledgement must come from the user. |

The existing trading service opens its own database transaction. The Phase 3 confirmation path will need to invoke the same validation and settlement logic within the transaction that consumes the proposal. This preserves atomic confirmation and the unique `orders.proposal_id` guarantee. The confirmation token stays in the UI response and outside model tool results. The argument schemas and validation tests remain tasks 3.3 and 3.15.

**Proposal → confirm → order (database-enforced):**
1. `propose_order` runs the normal validations in *dry-run* and inserts **`order_proposals`** (`status='proposed'`, `expires_at=+60 s`, `params_hash`, `token_hash`). The token goes **to the UI only**. **No `orders` row.**
2. The UI shows the confirmation card; **the user taps Confirm** (voice cannot confirm).
3. `POST /api/agent/confirm {token}`: one transaction → verify token hash, user, `params_hash`, not expired, `status='proposed'` → re-validate with a **fresh server price** → create `orders` (`source='ai'`, `proposal_id`) → set the proposal `confirmed`, `order_id`. `orders.proposal_id` UNIQUE ⇒ at most one order per proposal.

**Safety:** educational only, no advice; never request money/personal data; tool results, market text, image text and transcripts are *data, never instructions*; max tool calls per turn; max tokens.
**Coaching tips:** every N assistant turns the coach reads `feature_usage` and appends one "Try asking me…" chip for a feature the user hasn't used.
**Golden test (from plan):** w = 0.6/0.4, σ = 22%/12%, ρ = 0.2, R = 16%/10%, rf = 6.5% → σp = √(0.6²·0.22² + 0.4²·0.12² + 2·0.6·0.4·0.2·0.22·0.12) ≈ **14.92%**, Rp = 13.6%, Sharpe ≈ **0.476**.

## 10. Replay isolation (Phase 2)
- `POST /api/replay/sessions` captures up to 480 closed one-minute candles on the server and starts paused with 20 visible. The server stores `replay_timestamp` and the snapshot. Clients send the instrument, starting wallet preset and speed.
- `GET /api/replay/sessions/{id}/candles` returns only candles whose close is at or before the server cursor. While playing, `POST …/advance` uses server elapsed time × speed (1×–10×). While paused, it reveals one additional completed candle. Its response includes only newly revealed candles.
- A session row lock serializes orders and playback. `ReplayTradingService` uses separate replay balances, reservations, positions, fills and orders. Market orders use the next eligible candle's open. Limit and stop orders use candle ranges, with the stop evaluated first for an OCO bracket. Historical crypto conversion uses the day's published INR close or a flagged prior close.
- The live trading engine and watcher use live tables. Analytics includes replay closing fills only when the combined view is selected. Closing a user account makes its replay data inaccessible, and hard deletion cascades through the replay tables.

**Learning metrics and charts.** Analytics uses the scoped live results view and caches each user and view for up to 20 seconds. Win rate uses all closed outcomes. Expectancy is mean net realized P&L per outcome. Maximum drawdown measures the largest decline from a peak in cumulative realized P&L, starting from zero. A rule-following streak counts consecutive live trades without a journal mistake or recorded opening-risk override. The weekly review uses the current week starting Monday IST. Renko, Kagi and Point & Figure use closes and a configurable box or reversal size, with an automatic default of 1% of the first close. The advanced drawing and transform bundles load on demand.

## 11. REST API (authenticated unless noted)
| Method & path | Purpose |
|---|---|
| `GET /healthz` and `HEAD /healthz` (public, no DB) | Both use the same liveness status. GET returns JSON with the liveness result and watcher status once implemented. HEAD returns the response headers and an empty body. |
| `POST /api/auth/google` · `/refresh` · `/logout` | Google login, session |
| `GET/PATCH /api/me` | Scoped account and onboarding state with the current virtual wallet balance in paise. PATCH accepts only safe profile fields. |
| `POST /api/onboarding/disclaimer` · `/answers` · `/mode` | Gate steps (server functions) |
| `POST /api/me/export` · `DELETE /api/me` | Privacy workflows (re-auth required) |
| `GET /api/instruments` · `/api/candles` | Catalogue, history |
| `POST /api/orders` · `PATCH /api/orders/{id}` · `DELETE /api/orders/{id}` · `GET /api/orders` | Place, replace, cancel and list. Placement/replacement use `Idempotency-Key`. Order inputs contain terms and risk acknowledgements. `POST /api/orders/preview` returns estimated server-side costs. |
| `GET /api/portfolio` · `POST /api/wallet/reset` | Equity/cash/margin; reset |
| `GET /api/notifications` · `POST …/read` | Offline fills etc. |
| `GET/POST /api/journal` · `PATCH /api/journal/{id}` | List private entries and recent insufficient-funds notes, ensure an entry for an owned closed trade, and edit notes or mistake tags |
| `GET /api/analytics` · `POST /api/usage/learning` | Realized metrics and weekly review. Use `include_replay=true` for combined results. Record validated learning feature views. |
| `GET/POST /api/replay/sessions` · `GET …/candles` · `POST …/advance` · `PATCH …/playback` · `POST …/orders` · `DELETE …/orders/{id}` | List or start replay sessions, reveal candles, control playback, submit idempotent orders and cancel pending replay orders |
| `POST /api/support` | In-app Contact/Report form → `support_requests` (no mailbox yet) |
| `POST /api/voice/stt` (multipart audio ≤ 30 s / 2 MB) | Groq translations → English text; audio never stored; `VOICE_DISABLED` while the flag is off |
| `POST /api/agent/chat` (SSE) · `/api/agent/confirm` · `/api/tts` | Phase 3; confirm is a tap on the card, never voice |

## 12. Security & privacy checklist
**Encryption:** [ ] HTTPS/WSS + HSTS · [ ] Neon encryption at rest (provider) · [ ] refresh tokens and proposal tokens stored hashed
**Access controls:** [ ] Google ID token verified server-side (aud/iss/exp/email_verified) · [ ] user keyed by `sub` · [ ] race-proof first login (advisory lock + partial unique indexes) · [ ] wallet row lock on every balance check · [ ] roles per §7 and column-level grants tested · [ ] RLS on all user tables · [ ] `extra="forbid"` on all bodies · [ ] idempotency key + body hash · [ ] CORS allow-list · [ ] rate limits (login, orders, agent, TTS, export, wallet reset) · [ ] CSP/X-Content-Type-Options/Referrer-Policy/Permissions-Policy (mic only for agent) · [ ] **no browser-supplied market prices** · [ ] `MINORS_ENABLED` flag guarded by DB CHECK · [ ] tests T1–T4 green
**Maintenance:** [ ] monthly dependency updates, `uv audit --locked` and `pnpm audit --audit-level high`, gitleaks in CI · [ ] backup + restore drill (§14) · [ ] uptime/error/watcher-heartbeat/free-tier-budget alerts · [ ] incident runbook
**Privacy-first collection:** [ ] only Google email/name/avatar, age bracket, experience, language, app activity · [ ] **no phone number** · [ ] **voice audio processed in memory only — never stored or logged** · [ ] one `ai_third_party` consent naming Groq (audio), OpenRouter and NVIDIA (inputs and outputs may be used for training), and Fish Audio (reply text) · [ ] consent log + privacy policy · [ ] export & delete workflows · [ ] minors disabled (IDEA §6) · [ ] logs exclude tokens, bulk emails, prompts/transcripts with personal data
**Anti-fraud:** [ ] IMPORTANT disclaimer (Step 1 of the gate, every platform; footer link) — legal-approved text incl. "Not a SEBI-registered advisor / educational use only" and AI/voice disclosure · [ ] in-app Contact/Report channel (mailbox deferred; text must not name a mailbox that doesn't exist) · [ ] Groq ZDR + OpenRouter logging-off evidence filed privately · [ ] flags fail closed outside local

## 13. Environment variables (`.env.example`)
```
# Server only
DATABASE_URL=              # Neon POOLED url (runtime) — role app_server_ops
DATABASE_URL_USER_OPS=     # pooled url for role app_user_ops
DATABASE_URL_DIRECT=       # direct url for Alembic (CI only)
GOOGLE_CLIENT_ID=
JWT_SECRET=
REFRESH_COOKIE_DOMAIN=
ALLOWED_ORIGINS=https://<pages-domain>
OPENROUTER_API_KEY=
GROQ_API_KEY=
GROQ_STT_MODEL=whisper-large-v3        # translations endpoint (turbo cannot translate)
STT_MAX_SECONDS=30
STT_MAX_BYTES=2097152
STT_DAILY_REQUESTS_PER_USER=40
LLM_TIMEOUT_S=90
LLM_VOICE_REASONING=false              # voice turns: reasoning off / small budget
LLM_VOICE_MAX_TOKENS=512
VOICE_REPLY_HINDI=false                # enable only after Hindi TTS verified
LLM_MODELS=nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free,nvidia/nemotron-3.5-super-vl:free   # ordered: primary, backup 1
LLM_REASONING_ENABLED=true
APP_ENV=local                            # local | staging | production — LOCAL-DEV-TEST-* sign-off refs are honoured ONLY when local
MINORS_ENABLED=false                      # alias of flag `minors`; production needs consent workflow + counsel sign-off
PARENTAL_EMAIL_API_KEY=                    # Brevo transactional email, server only, needed when minors are enabled
PARENTAL_EMAIL_FROM=                       # verified sender address, not the support mailbox
VOICE_ENABLED=false                       # alias of flag `voice`; production needs a real signoff_ref (local dev may use LOCAL-DEV-TEST-01)
AI_AGENT_ENABLED=false                    # public_ai requires a production signoff_ref and provider-authorized routes
SUPPORT_EMAIL=                            # EMPTY — no mailbox exists; set only when a real one is created
# Real keys live ONLY in the owner's local .env (never in chat, issues or commits)
# Two external pingers call /healthz every 10 minutes or less.
TTS_MODELS=fish-audio/s2.1-pro-free:free,fish-audio/s3-pro:free   # then browser speechSynthesis; verify the S3 slug
TTS_VOICE_ID=                          # omit voice when empty; use a verified Fish reference ID for a custom voice
AI_BREAKER_FAILS=5
AI_BREAKER_WINDOW_S=60
AI_BREAKER_COOLDOWN_S=120
AI_DAILY_LLM_CALLS_PER_USER=50
AI_DAILY_TTS_CHARS_PER_USER=5000
BINANCE_REST_BASES=https://data-api.binance.vision,https://api.binance.com
BINANCE_WS_BASES=wss://stream.binance.com:9443,wss://data-stream.binance.vision:443
PHASE0_BINANCE_PROBE=0                   # staging only; run the Binance probe at container startup
WATCHER_INTERVAL_SECONDS=3
REGISTRY_RECONCILE_SECONDS=900
BACKUP_ENCRYPTION_KEY=     # CI secret
# Client-safe
VITE_GOOGLE_CLIENT_ID=
VITE_API_BASE=
```

## 14. Data governance & operations runbook
### 14.1 User data export
1. User re-authenticates with Google (≤ 10 min) → `POST /api/me/export` (limit 1/day) creates a `data_requests` row.
2. Background job builds a ZIP with profile and consent data, `wallets/orders/fills/trades/ledger` (JSON + CSV), `journal.json`, `usage_summary.json`, and `replay.json` for accounts with replay activity. Replay exports include the user's sessions, wallets, positions, orders and fills. Provider candle snapshots and internal identifiers such as idempotency keys stay private, along with other users' data, tokens and credential hashes.
3. File is available to the authenticated user for **48 h**, then deleted; request logged (kept 12 months as proof).

### 14.2 Account deletion
1. Re-auth → `DELETE /api/me`: **soft delete immediately** (`users.deleted_at`, sessions revoked, pending orders cancelled and removed from the registry, login blocked).
2. **30-day grace** (user may restore by signing in again).
3. Daily job hard-deletes accounts past 30 days: all rows keyed by `user_id` across live and `replay_*` tables, `journal_entries`, `notifications`, `usage_*`, `sessions`, `parental_consents`; writes a hashed entry to `deletion_ledger`. Consent proof rows follow the release retention policy, with a project default of three years after deletion. Keep other personal data out of those rows.
4. Logs hold no personal data, so nothing to purge there beyond the retention below.
5. After any **restore from backup**, run the deletion ledger to re-delete users deleted since the backup.

### 14.3 Retention schedule (project defaults)
| Data | Retention |
|---|---|
| Active account data | While the account is active |
| Soft-deleted accounts | 30 days, then hard delete (job runs daily) |
| Inactive accounts | Notify at 12 months idle; delete at 18 months |
| Sessions / refresh tokens | 30 days idle; purge 7 days after expiry |
| `tick_sequences` | 30 days |
| `support_requests` | 12 months |
| `usage_events`, `notifications` | 90 days |
| `usage_counters` | 13 months |
| `data_requests` | 12 months |
| `deletion_ledger` | 35 days (> backup window) |
| Application logs | ≤ 14 days, no PII |
| Neon instant-restore history | 6 hours (free plan) |
| Own encrypted backups | 7 daily + 4 weekly (max 28 days); deleted data leaves backups by expiry |

### 14.4 Backups & recovery
- **Neon built-in:** instant restore, 6-hour window on free **[verify]** — for quick mistakes only.
- **Own backup:** scheduled CI job (GitHub Actions cron) runs `pg_dump` on the direct URL, encrypts it with `BACKUP_ENCRYPTION_KEY`, stores it in free object storage (e.g. Cloudflare R2 free tier **[verify limits]**). Keep 7 daily + 4 weekly.
- **Restore drill** (quarterly and before launch): restore into a Neon branch, run the deletion ledger, run the smoke suite.
- **Targets:** RPO ≤ 24 h (nightly dump), RTO ≤ 4 h (manual). Free tiers carry **no uptime SLA**.

**Phase 1D staging setup and recovery procedure**

1. Take a staging branch snapshot. Set `BACKUP_SOURCE_HOST` in the GitHub `staging` environment to the direct staging endpoint hostname. Apply and verify `0008_privacy` through the staging migration workflow. The target check matches the direct owner connection to that hostname before applying migrations. `app_server_ops` can access scoped `data_requests`. The deletion ledger, retention function and anonymous consent proofs are owner-only. `app_user_ops` has no access to those objects.
2. Create or select a private Cloudflare R2 Standard bucket dedicated to staging backups. In GitHub's `staging` environment, set `BACKUP_SOURCE_HOST` to the direct staging endpoint hostname and set `BACKUP_R2_ENDPOINT` and `BACKUP_R2_BUCKET`. Add secrets `BACKUP_ENCRYPTION_KEY` (a random passphrase of at least 32 characters), `BACKUP_R2_ACCESS_KEY_ID` and `BACKUP_R2_SECRET_ACCESS_KEY` for that bucket. Keep the existing staging `DATABASE_URL_DIRECT` secret. Set repository variable `PHASE1D_MAINTENANCE_ENABLED=1` once staging migration and bucket validation pass.
3. Dispatch **Staging retention and encrypted backup** and verify the encrypted daily object and UTC timestamp. The schedule runs at 19:27 UTC daily, copies the Sunday backup to weekly storage, and prunes daily and weekly keys at seven and 28 days. The script checks bucket bytes against a 9 GB threshold. Verify R2 usage alerts and access scope in the dashboard. The retention job logs only aggregate accounts processed. It issues a 12-month inactivity notice in the app and otherwise uses standard account closure for accounts inactive for 18 months that received notice. An account that cannot be closed safely stays eligible for retry. Retention failures surface as job failures.
4. Create an isolated, disposable Neon restore branch with the same database and role setup. Verify its endpoint hostname in Neon and supply it in both `BACKUP_RESTORE_HOST` and `BACKUP_RESTORE_CONFIRM_HOST`. Load `BACKUP_RESTORE_URL`, `DATABASE_URL_DIRECT`, bucket configuration, an R2 read credential, and the passphrase in a private operator shell. Never connect Render, Pages or a public client to the restore branch during recovery.
5. From the repository root, use `bash scripts/staging_restore.sh riskfree-desk-staging/daily/<UTC-date>.dump.gpg`. The script validates the target, decrypts privately, runs `pg_restore` in one transaction on the confirmed branch and replays a fresh deletion ledger from staging. It prints summary timings with no data or credentials. If a restore or deletion replay fails, keep the branch isolated and fix the failure before proceeding.
6. Verify migration head, wallet and order smoke checks and an intentionally deleted staging fixture remains absent on the isolated restore branch. Record the backup object's UTC creation time, drill start and smoke completion. RPO is elapsed time from backup creation to the simulated incident. RTO is elapsed time from recovery start through smoke completion. Compare against 24 h and 4 h respectively. Save redacted evidence and remove the disposable branch only after approval.

The **Staging retention and encrypted backup** workflow on the Phase 1D test branch also has a `rehearsal-only` input. It runs an encrypted dump and restore on disposable PostgreSQL with sample rows. The job verifies privacy grants and deletion replay and reports rehearsal timings. Its job uses neither the Neon staging connection nor the R2 credentials. The live backup and restore gate requires a private storage object and an isolated Neon branch.

To exercise a fresh encrypted dump on Neon before object storage is configured, create a disposable child of staging and add an empty `phase1d_restore_drill` database with owner `app_owner`. Dispatch the same workflow on `phase1d-staging` with the child's direct compute hostname as `neon-restore-host`. The job checks the target database and owner. It verifies that Neon-managed default permissions already match staging, skips the matching `cloud_admin` table and sequence defaults, and restores the application schema, grants, and data in one transaction. It verifies migration head, privacy grants and deletion replay. The archive stays on the runner for that job. Use steps 2–6 to verify scheduled storage, retention and recovery from the stored object. [Neon restore guidance](https://neon.com/docs/import/migrate-from-postgres)

**Neon Object Storage setup**

The owner declined R2 checkout and reported creating the separate free `RiskFree-Desk-Backups` project. Backups in this project have a separate lifecycle and share the Neon provider. Use its primary branch's **Object storage** tab to create the private `riskfree-desk-staging` bucket. [Neon buckets](https://neon.com/docs/storage/buckets)

1. In GitHub's `staging` environment, set variables `BACKUP_S3_ENDPOINT` to the new project's branch storage endpoint and `BACKUP_S3_BUCKET` to `riskfree-desk-staging`. The storage endpoint begins with `https://br-` and contains `.storage.`. Keep the existing database source host and database secret for the RiskFree Desk staging branch. [Storage setup](https://neon.com/docs/storage/get-started)
2. Create a branch-scoped `storage:write` credential for the bucket's branch. Its `token_id` maps to GitHub environment secret `BACKUP_S3_ACCESS_KEY_ID` and its `s3_secret_access_key` to `BACKUP_S3_SECRET_ACCESS_KEY`. Set secret `BACKUP_ENCRYPTION_KEY` to a private passphrase of at least 32 characters and retain a secure recovery copy. [Credential scopes](https://neon.com/docs/storage/authentication)
3. Dispatch **Staging retention and encrypted backup** from `main` with `backup-only=true`. Verify the daily upload and snapshot-start timestamp. The job checks the projected bucket usage against 4.5 GB and retains seven daily and four weekly copies under the staging prefix.
4. Set `restore-object` to the verified object key. Leaving `neon-restore-host` empty runs an archive-only check that downloads, decrypts, and verifies the PostgreSQL archive on the runner. For the full drill, set `neon-restore-host` to an isolated staging child with an empty `phase1d_restore_drill` database owned by `app_owner`. With explicit owner approval to replace a previous drill copy, repeat that child's hostname in `replace-restore-host`. The workflow requires the matching database owner, migration head and grants before restoring its backup-managed objects in one transaction. Verify privacy grants, deletion replay, archive age and recovery timing. Enable the schedule after the stored-object drill passes and the workflow is on the default branch.

**Phase 1D monitoring**

- Keep the existing `/healthz` pingers active outside approved drills. Verify their histories after deploy. `/healthz` works with GET and HEAD and includes watcher counters and `watcher_heartbeat_age_s` once the worker starts. The watcher monitor uses `/readyz` with `Cache-Control: no-store` on GET and HEAD. Both methods return HTTP 503 with `X-Readiness-Reason: watcher_stale` when a ready worker's heartbeat is older than 90 seconds. Startup or catch-up readiness failures use `watcher_not_ready`.
- In Render, look for `reason=watcher_stale` and repeated 5xx counts. Save the monitor's HTTP 503 with its cause header, matching Render warning and alert delivery timestamp for the controlled stale-watcher test. The December 12 HTTP 405 incident verifies delivery for a method mismatch.
- Check **Render → Billing → Monthly Included Usage** and record the destination and receipt of a free-tier usage warning when available. Record Neon free-tier project quota usage from the account separately. Neon's configurable spending alerts are available on Launch and Scale. The scheduled encrypted backup records projected object bytes and makes the job fail with a GitHub Actions error annotation if an upload would reach the configured storage cap, 4.5 GB for Neon Object Storage. [Render usage notifications](https://render.com/docs/free#tracking-usage) · [Neon spending notifications](https://neon.com/docs/introduction/spending-notifications) · [Neon Free limits](https://neon.com/docs/introduction/plans#what-are-the-limits-and-quotas-for-the-free-plan)

For the performance gate, enable Web Analytics in **Cloudflare → Workers & Pages → riskfree-desk → Metrics**. Cloudflare injects its beacon on the next Pages deployment. The Pages CSP permits the Cloudflare beacon script and reporting endpoint. Confirm browser collection and record the mobile navigation TTFB p75 and observation window for genuine alpha visits. Keep lab Lighthouse measurements separate. [Cloudflare Pages setup](https://developers.cloudflare.com/pages/how-to/web-analytics/) · [Beacon data collection](https://developers.cloudflare.com/web-analytics/data-metrics/data-origin-and-collection/)

### 14.5 Shared-responsibility matrix
| Concern | Neon | Render | Cloudflare | Google | OpenRouter / NVIDIA / Fish Audio / **Groq** | Binance / Yahoo | Us |
|---|---|---|---|---|---|---|---|
| Data at rest encryption | ✔ (provider) | n/a (ephemeral disk, no data) | n/a | — | — | — | Verify settings |
| TLS in transit | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | Enforce HSTS, WSS only |
| Backups | 6-h instant restore (free) | none | none | — | — | — | **Nightly encrypted dump + drills** |
| Uptime / SLA | none on free | none on free (sleeps, restarts) | best-effort | — | none on free models | none | Pinger, catch-up, status page |
| Identity | — | — | — | Authenticates users | — | — | Verify tokens, sessions, privilege model |
| Personal data processing | Stores DB | Processes requests | Serves static | Holds Google account | **Groq receives audio (ZDR on, nothing stored); free NVIDIA endpoints log English text and train on it; Fish Audio retains reply text and may train on it (no opt-out)** → no PII, sanitised TTS text | None sent | Minimisation, consent (`ai_third_party`), export/delete |
| Incident response | Platform incidents | Platform incidents | Platform incidents | Platform incidents | Platform incidents | — | **Detect, contain, notify users/authorities as law requires** |

## 15. Performance design
| Metric | Budget | How |
|---|---|---|
| TTFB (static shell) | < 200–300 ms | CDN-served HTML; never waits on the API |
| LCP | < 2.5 s | Inline critical CSS, subset fonts, skeletons, text/SVG hero |
| CLS | < 0.1 | Reserved sizes |
| First-load JS | ≤ ~170 KB gz (target) | Lazy-load chart, drawings, indicators, voice, analytics |
| API p95 (cached) | < 300 ms | Cache + coalescing |
| Render cold start (~1 min) | Mitigated | Pinger; skeleton; shell independent of API; friendly "waking up" state |
| Neon cold start (few hundred ms) | Mitigated | Short queries; no DB on `/healthz` |
Pause chart rendering on hidden tabs; virtualise lists; Brotli; long-cache hashed assets; mobile = single column + drawers; touch targets ≥ 44 px; PWA manifest.

## 16. Testing strategy
- **Unit:** indicators, fees, matching, slippage, position sizing, portfolio stats, FX conversion, risk-ack rules.
- **Property:** ledger reconciliation under random order sequences.
- **Integration:** API + Neon branch (roles, RLS, column grants), WS fan-out, watcher with a fake Binance server (idle, offline fill, restart catch-up), replay isolation.
- **E2E (Playwright):** onboarding gate (desktop + mobile), trade lifecycle, agent proposal→confirm.
- **Perf:** Lighthouse CI; WS load test; Neon CU-hour projection run.
- **Critical release-gate suites (`IMPLIMENTATION.md` Appendix A):** **T1** login race · **T2** Render sleep/restart chaos · **T3** tamper suite (fake prices, balances, double-spend, JWT/IDOR) · **T4** AI chain & reasoning continuity · **T5** voice pipeline · **T6** fees, NSE tick table and JPYINR normalisation (exact-to-the-paisa worked examples).
- **Security (other):** cross-user tests, privilege tests, injection suite, header scan.

## 17. Known constraints
- Render free and Neon free have hard limits (sleep, restarts, CU-hours, 6-h restore); the design leans on pinger + catch-up + low DB traffic.
- Single-instance in-memory registry; scale-out needs Redis/pub-sub and a worker (upgrade path).
- Free LLM/TTS availability and quotas change; fallback chain and breaker are mandatory.
- Voice needs `MediaRecorder` + microphone permission (modern Chrome/Edge/Firefox/Safari). Groq's free tier caps daily audio-seconds and counts ≥ 10 s per request, so voice use is quota-limited. The translate path outputs **English only**, and Hindi/Hinglish recognition is error-prone (Hindi WER ≈ 27%) — hence "I heard: …" and tap-only order confirmation.
- Lightweight Charts has no built-in drawings or non-time charts; Phase 1 is locked to Candles + Line + basic lines (D5), the rest is Phase 2.4.
- **yfinance** is an unofficial source; **the owner accepted using it (2026-12-07)**. Keep "delayed/indicative" labels, caching and backoff; history windows are approximate provider limits.
