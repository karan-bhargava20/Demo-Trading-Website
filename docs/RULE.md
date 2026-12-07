# RULE.md — RiskFree Desk Demo-Trading Rulebook

**Scope:** every rule the paper-trading engine must enforce. Data sources are **yfinance** (NSE stocks, ETFs, indices, INR forex, USD/INR rate) and **Binance** (crypto). All money is virtual. This file is the **single source of truth for trading behaviour** (the trading rulebook). Login is Google-only, the product is free (no trial), and the database is Neon.

**How to read this file**
- Rules have IDs (`R-xx`) so tests and error messages can reference them.
- Numbers marked **[config]** live in `config/rules.yaml` and can change without code changes.
- Numbers marked **[verify]** are values whose source check is still pending. **Verified/locked:** NSE equity tick-size table, forex lots/ticks/JPYINR normalisation, STT/SEBI/stamp/GST, currency-futures charges, crypto fee default, and the **NSE cash transaction charge 0.00307% — checked against the circular on 2026-12-07 (see §10.0)**. **Still pending:** per-ETF tick sizes, Binance reachability from the deployed Render region (stays `[verify]` until a runtime test passes). **Simulation assumptions** (brokerage, spread, slippage, FX markup, crypto fee default) are configurable and are *not* official rates. yfinance usage was accepted by the owner on 2026-12-07 (unofficial source → prices stay labelled "delayed/indicative"). These rates are for paper-trading simulation and are not legal or tax approval for a live brokerage service.
- Where the source docs were silent, the rule is a **default decision**; change it in one place (§19) if you disagree.

---

## 1. Account terms (used everywhere)
| Term | Definition |
|---|---|
| **Cash** | INR balance in the wallet (can never be below ₹0) |
| **Margin used** | INR blocked to hold leveraged positions (intraday equity, forex) |
| **Reserved** | INR blocked by pending buy orders (order value + estimated fees) |
| **Available funds** | `Cash − Margin used − Reserved` |
| **Unrealized P&L** | Open positions marked to the live price, in INR |
| **Equity** | `Cash + value of delivery/crypto holdings + Unrealized P&L of margin positions` |
| **Buying power** | Available funds × leverage (for margin products); = Available funds (for delivery/crypto) |

R-01 **Navbar shows Equity** as the headline "virtual money"; Available funds and Margin used appear in the hover/tap tooltip. **[default decision]**

---

## 2. Wallet & currency
- R-02 **One wallet per user, in INR only.** Every balance, P&L figure, fee and margin value is stored and shown in INR.
- R-03 **The wallet is created automatically at the user's first Google login with ₹5,00,000** — in the same transaction as the user/profile, idempotent (one active wallet per user), so every later screen always has a wallet. The presets (₹25,000 · ₹1,00,000 · ₹5,00,000 · ₹10,00,000 · ₹50,00,000) are offered **only when resetting** (R-04).
- R-04 **Reset:** the user picks one of the preset amounts above — **any other amount is rejected (`INVALID_PRESET`)**; the old wallet is archived (positions auto-closed at last price for the record, history kept for the journal) and a new one is created. Limit: **1 reset per 24 h [config]** (`RESET_COOLDOWN`). A client can never set `initial_paise` or any balance directly.
- R-05 **No negative balance.** If a gap or stop-out would push Cash below ₹0, Cash is set to ₹0, the event `WIPEOUT` is logged, and the user is offered a reset. No debt carries over.
- R-06 **Precision:** money is `Decimal`/integer paise. Rounding: **round half up to 1 paisa**, applied per line item (price × qty, each fee, each FX conversion), never on running totals.
- R-07 Prices are shown in the instrument's **native currency** (₹ for NSE, USDT for crypto, INR for INR pairs) with an **INR equivalent** shown on the order ticket for crypto.

---

## 3. Tradable universe

### 3.1 Summary table
| Class | Source | Symbols (examples) | Tradable? | Product | Long | Short | Leverage |
|---|---|---|---|---|---|---|---|
| NSE stocks | yfinance `.NS` | `RELIANCE.NS`, `TCS.NS`, `INFY.NS` | Yes | Delivery, Intraday | Yes | **Intraday only** | Delivery 1×, Intraday **5× [config]** |
| NSE ETFs | yfinance `.NS` | `NIFTYBEES.NS`, `BANKBEES.NS`, `GOLDBEES.NS` | **Only after the ETF's own tick size is verified** (R-14a); until then view-only | Delivery, Intraday | Yes | Intraday only | same as stocks |
| Indices | yfinance | `^NSEI`, `^NSEBANK`, `^BSESN` | **View only** (no orders) | — | — | — | — |
| INR forex pairs | yfinance | `USDINR=X`, `EURINR=X`, `GBPINR=X`, `JPYINR=X` | Yes (Advanced) | Forex margin | Yes | Yes | **10× [config]** |
| Crypto spot | Binance | `BTCUSDT`, `ETHUSDT`, `BNBUSDT`, `SOLUSDT`, `XRPUSDT` … | Yes | Spot | Yes | **No (MVP)** | **1× (no leverage)** |

R-10 **Only instruments listed in `config/instruments.yaml` can be viewed or traded.** The list is curated; users cannot type arbitrary tickers.

### 3.2 Stocks & ETFs (NSE cash segment)
- R-11 Universe (default): **NIFTY 50 constituents + NIFTY Next 50 [config]**, plus a few liquid index/gold ETFs. Maintained by hand in `instruments.yaml`; review each quarter.
- R-12 Inclusion test for any added stock: NSE-listed equity (`.NS`), high liquidity, yfinance returns consistent data. Excluded: SME board, penny/illiquid stocks, stocks under trading restrictions, futures & options, BSE-only listings.
- R-13 **Quantity:** whole shares only, minimum **1**.
- R-14 **Tick size = NSE's price-based tick-size table** (not a fixed ₹0.05). For NSE equity (cash segment) the tick comes from the security's **reference price** — the closing price of the last trading day of the previous month, reviewed monthly; new listings use the issue price (NSE circulars NSE/CMTR/67133 and NSE/FAOP/67134, in force since 15 Apr 2025):
  | Reference price (₹) | Tick (₹) |
  |---|---|
  | < 250 | 0.01 |
  | 250 – 1,000 (≥ 250, ≤ 1,000) | 0.05 |
  | > 1,000 – 5,000 | 0.10 |
  | > 5,000 – 10,000 | 0.50 |
  | > 10,000 – 20,000 | 1.00 |
  | > 20,000 | 5.00 |
  The table lives in `config/tick_sizes.yaml`. Our reference price is approximated from yfinance (previous month-end close, refreshed on the first trading day of each month) **[verify against NSE's security file]**. Limit/SL/TP prices must be multiples of the tick (`INVALID_TICK`); fills are rounded to the tick (buys up, sells down).
- R-14a **ETFs do not use the stock tick rule.** Each ETF carries its own `tick_size` in `instruments.yaml` (NSE documents ₹0.05 for Gold ETFs, but every ETF must be verified individually). An ETF with `tick_size: null` is **view-only** — order entry is disabled until its tick size is verified.
- R-15 **Price band:** a Limit/SL price more than **±20% from last price** is rejected (`PRICE_BAND`) **[config]**.
- R-16 **Corporate actions (splits, bonuses, dividends) are not simulated.** Use unadjusted prices (`auto_adjust=False`). A banner warns if an instrument's price jumps > 40% overnight (possible split); positions are not auto-adjusted in MVP.

### 3.3 Indices
- R-17 Indices are for charting only. Order buttons are disabled with a hint: *"Trade an index through an ETF, e.g. NIFTYBEES."* They still feed indicators and the sidebar.

### 3.4 INR forex pairs (simulated currency trading)
- R-18 Only INR pairs: **USDINR, EURINR, GBPINR, JPYINR** (mirrors what Indian residents can legally trade on exchanges). No EURUSD-style cross pairs.
- R-19 **Advanced mode only.** Treated as a **margin product** (same rules as intraday equity: leverage, auto square-off, stop-out).
- R-20 **Contract (lot) size = minimum and step:** USDINR 1,000 USD · EURINR 1,000 EUR · GBPINR 1,000 GBP · JPYINR 1,00,000 JPY **[owner-verified 2026-12-05; config]**. Order value follows R-22b.
- R-21 **Trading hours: 09:00–17:00 IST, Mon–Fri**, excluding holidays **[config]**. All forex positions are **auto-squared-off at 16:50 IST**.
- R-22 **Quotation basis and tick (NSE style, owner-verified):** all four INR pairs use a **₹0.0025 tick**. `USDINR`, `EURINR`, `GBPINR` are quoted **per 1 unit** of the foreign currency; **`JPYINR` is quoted per 100 JPY** (NSE convention). Prices are shown to 4 decimals and limit/trigger prices must be multiples of 0.0025 (`INVALID_TICK`).
- R-22a **JPYINR normalisation:** Yahoo Finance quotes `JPYINR=X` per **1 JPY** (≈ 0.5545). The server converts it once, at the data boundary: `quote_inr = yahoo_raw × 100` (→ 55.45 INR per 100 JPY). Everything the user sees or enters (chart, ticket, limit/stop prices, P&L per unit) uses the **normalised per-100-JPY quote**. `quote_multiplier = 100` and `quote_per_units = 100` for JPYINR; both are 1 for the other three pairs `[config forex_quote]`.
- R-22b **Turnover and P&L:** `turnover_INR = units × quote_inr ÷ quote_per_units`; `P&L_INR = units × (exit_quote − entry_quote) ÷ quote_per_units` (shorts reversed). **Never** compute JPYINR turnover as `100,000 × normalised quote` — that overstates it 100× (see the worked example in §10.2).

### 3.5 Crypto (Binance spot)
- R-23 Universe (default, max 20 **[config]**): top USDT pairs with Binance status `TRADING`, e.g. `BTCUSDT, ETHUSDT, BNBUSDT, SOLUSDT, XRPUSDT, ADAUSDT, DOGEUSDT`. Excluded: stablecoin-vs-stablecoin pairs, leveraged tokens (`UP/DOWN/BULL/BEAR`), delisted or monitored-risk pairs.
- R-24 **Quote currency is USDT only.** Converted to INR per §5.
- R-25 **Spot, long-only, no leverage, no shorting.** Sell only what you hold.
- R-26 **Quantity precision, tick size and minimum order value come from Binance `exchangeInfo`** (`LOT_SIZE.stepSize`, `PRICE_FILTER.tickSize`, `NOTIONAL/MIN_NOTIONAL`), cached for 24 h (fetched through the base-URL list in R-38). Orders that violate them are rejected (`QTY_STEP`, `INVALID_TICK`, `MIN_NOTIONAL`).
- R-27 Crypto trades **24/7**. No daily square-off.
- R-28 Taxes on crypto gains (e.g. TDS) are **not simulated**; the glossary explains them for education.

### 3.6 Not allowed (MVP)
Futures, options, commodity contracts, perpetuals, crypto margin/futures, short selling of delivery positions, short selling of crypto, margin funding (MTF), pledging, IPOs, mutual funds, bonds, cross-currency forex, BSE-only scrips, pre-open session orders.

---

## 4. Market data & hours
### 4.1 Source of truth
- R-30 **One source per symbol, never mixed:**
  - Stocks, ETFs, indices, INR forex, USD/INR → **yfinance** (history via `Ticker.history`, live price via `fast_info`).
  - Crypto → **Binance** (history via REST `klines`, live via public WebSocket). yfinance `BTC-USD` style symbols are *not* used, so chart, ticks and fills always agree.
- R-31 **Fills never use a price from the user's browser.** For every order the **server fetches the live quote itself at request time** (`PriceService`): crypto → Binance REST `bookTicker` bid/ask (age ≤ 2 s); yfinance assets → server cache, refreshed on demand if older than 5 s **[config]**. If no fresh server quote is available the order is rejected (`PRICE_UNAVAILABLE`); there is **no fallback to client data or an old cache**. Order requests carry no market-price field; user-entered limit/trigger prices are order *parameters* validated against the server price. Chart prices are display-only, so a fill can differ slightly from what the user saw (the ticket says "indicative").
- R-32 Prices are labelled **"Delayed / indicative"** in the UI. Synthetic micro-ticks between polls must stay inside the day's high-low and converge to the polled price.

### 4.2 Intervals
| UI timeframe | Stocks / forex (yfinance) | Crypto (Binance) |
|---|---|---|
| 1m | native (history ≈ last 7 days — *approximate provider limit, not guaranteed*) | native |
| 3m | **resample from 1m** (same ≈7-day limit) | native |
| 5m, 15m, 30m | native (history ≈ last 60 days — *approximate provider limit*) | native |
| 1h | native `60m` (history ≈ up to 730 days — *approximate provider limit*) | native |
| 1D | native (long history) | native |
- R-33 If the requested range exceeds what the source supports, the API returns the maximum available and the chart shows *"History limited to N days for this timeframe."* The yfinance windows above are **approximate data-provider limits, not guaranteed availability**; they can change without notice and are never promised to users.

### 4.3 Hours & holidays
| Class | Trading window (IST) |
|---|---|
| NSE stocks/ETFs | **09:15–15:30**, Mon–Fri, excluding NSE holidays |
| INR forex | **09:00–17:00**, Mon–Fri, excluding holidays |
| Crypto | 24/7 |
- R-34 Holidays come from `config/holidays.yaml` (maintained manually each year). Special sessions (e.g. Muhurat) are not simulated.
- R-35 **Orders outside trading hours are rejected** (`MARKET_CLOSED`) with the next open time and a suggestion to try Replay mode. No after-market (AMO) queue in MVP.
- R-36 Pending DAY orders expire at the window close.

### 4.4 Stale feed protection
- R-37 **Stale-feed halt (`STALE_FEED`)** stops new orders and trigger evaluation for a symbol. It measures **our own data pipeline**, not the exchange's trade timestamp:
  - **Stocks, ETFs, forex pairs (yfinance):** halt only if the backend poller has had **no successful HTTP response from yfinance for that symbol for > 30 s** **[config]** (checked during trading hours only). A quiet stock with no recent trade is **not** stale. The exchange "last traded at" time is shown for information and never triggers a halt.
  - **Crypto (Binance):** halt if **no stream message for that symbol for > 10 s** **[config]** (use `kline_1m`/`bookTicker` streams so quiet pairs still update **[verify]**), or the stream is disconnected.
  - **Exemption — USD/INR conversion rate:** `USDINR=X` **used as the conversion rate for crypto** is **not** subject to R-37. It is governed only by R-43 (valid up to 5 days), so crypto keeps trading on weekends when forex is closed. (When a user trades the **USDINR forex pair itself**, R-37 applies during forex hours.)
  - UI: "Feed delayed — trading paused for this symbol." Trading resumes automatically on the next successful poll/message.
- R-38 **Binance endpoints and geo-block fallback [config]:**
  - **Server REST** (`klines`, `exchangeInfo`, tickers) tries bases **in order**: `https://data-api.binance.vision` (Binance's *market-data-only* host, no API key needed) → `https://api.binance.com`. On **HTTP 451 / 403 / timeout** it moves to the next base and remembers the working one for 10 min.
  - **WebSocket** (browser and server): primary `wss://stream.binance.com:9443`; fallback `wss://data-stream.binance.vision:443` (same public market streams, e.g. `/ws/btcusdt@kline_1m`; no user-data streams).
  - Do **not** use the bare `https://binance.vision` domain as an API base; it is not a market-data host (`testnet.binance.vision` is the testnet).
  - Market-data-only hosts serve public data only. Binance's docs do not promise they are exempt from regional restrictions, so **verify from your actual deploy region [verify]** and keep the ordered fallback list.
  - A WebSocket disconnect triggers reconnect with backoff. If **all** bases fail, crypto stays halted (`STALE_FEED`).

---

## 5. Currency conversion (USD → INR)
R-40 **Rate source:** `USDINR=X` from yfinance (`fast_info` last price), cached 15 s. **USDT is treated as exactly 1 USD** (no depeg modelling).

R-41 **Conversion formula** for any USDT amount `A`:
- **Debit (buying crypto):** `INR = A × USDINR × (1 + fx_markup)`
- **Credit (selling crypto):** `INR = A × USDINR × (1 − fx_markup)`
- `fx_markup` default **0.10% (10 bps) [config]**, always against the user, to teach that currency conversion costs money.

R-42 **Rate lock:** the rate is captured **at fill time** and stored on the fill (`fx_rate`, `fx_markup`). It is never re-computed later.

R-43 **FX freshness** (age = now − the rate's **own market timestamp**, not the poll time, so a successful weekend poll still returns Friday's rate with its true age):
- Rate age ≤ 15 min → normal.
- 15 min < age ≤ 5 days (e.g. weekend) → trading allowed, ticket shows *"USD/INR rate is from <date/time>"*.
- Age > 5 days or unavailable → crypto orders rejected (`FX_UNAVAILABLE`).

R-44 **FX is part of P&L.** A crypto position's INR cost basis uses the buy-time rate; proceeds use the sell-time rate. P&L therefore includes both the coin's price move and the USD/INR move. The trade detail screen splits P&L into *price effect*, *FX effect*, *fees*.

R-45 Unrealized P&L on open crypto holdings is marked at the **current** `USDINR` (without markup) and current Binance price.

R-46 **Forex pairs are already in INR**, so no conversion applies.

### Worked example (illustrative prices)
Buy 0.01 BTC at 60,000 USDT with USDINR = 84.00:
- Value = 600 USDT. Buy rate = 84.00 × 1.001 = **84.084** → ₹50,450.40
- Trading fee 0.1% = 0.6 USDT × 84.084 = ₹50.45 → **total debit ₹50,500.85**

Sell at 63,000 USDT with USDINR = 85.00:
- Value = 630 USDT. Sell rate = 85.00 × 0.999 = **84.915** → ₹53,496.45
- Fee 0.63 USDT × 84.915 = ₹53.50 → **net credit ₹53,442.95**

**Net P&L = ₹53,442.95 − ₹50,500.85 = ₹2,942.10**

---

## 6. Products, margin & borrowing

R-50 **Borrowing is allowed only through margin products** and only as *leverage on the same trade* — there is no cash loan, no interest, no overdraft.

| Product | Applies to | Funding rule | Leverage | Overnight | Interest |
|---|---|---|---|---|---|
| **Delivery** | NSE stocks/ETFs | **Full cash** (`value + fees ≤ Available funds`) | 1× | Yes (holdings) | None |
| **Intraday** | NSE stocks/ETFs | **Margin = value ÷ leverage** | 5× **[config]** | **No** — auto square-off 15:20 IST | None |
| **Forex margin** | INR pairs | **Margin = value ÷ leverage** | 10× **[config]** | **No** — auto square-off 16:50 IST | None |
| **Crypto spot** | Binance pairs | **Full cash** (INR-equivalent + fees) | 1× | Yes | None |

R-51 **Margin required** = `order notional ÷ leverage`. **Blocking margin never touches Cash.** It only increases `Margin used` (or `Reserved` while the order is pending) and lowers `Available funds`; **no debit and no ledger row is written to Cash for margin**, and releasing margin on close writes no Cash credit either. Cash changes only on fills: fees, realized P&L, and full-cash purchases/sales (delivery, crypto).
R-52 **Buying power check:** an order is accepted only if `reservation ≤ Available funds`, where `reservation = margin required (margin products) or full order value (delivery, crypto) + estimated fees`, priced at the **reserve price**:
  - Market → ask incl. spread + slippage
  - Limit / SL (limit) → the limit price
  - **Buy SL-M → `trigger price × 1.05`** (+5% gap buffer **[config `sl_m_gap_buffer_pct`]**)
  - Buy-to-cover on a margin product → fees only (no new margin)
  - The reservation sits in `Reserved`, not in Cash (R-51).
R-52a **No overspending under concurrency:** every balance check, reservation, fill and reset runs in a transaction that holds a **row lock on the wallet** (`SELECT … FOR UPDATE`). Two orders that are each affordable alone but not together → exactly one is accepted. Cash can never go below ₹0 (R-05).
R-53 **No product conversion** (delivery ↔ intraday) in MVP. A user chooses the product on each order ticket (Simple mode: Delivery only).
R-54 **Sell proceeds** from delivery/crypto are credited to Cash **immediately** (no T+1 settlement simulation).
R-55 **Holdings are only sellable once bought** (no selling shares you don't own except via intraday short, §7). No lending, pledging or dividends.

### Margin worked example (intraday long)
Buy 100 shares at ₹500, intraday: notional ₹50,000; leverage 5× → **margin blocked ₹10,000**. Stock rises to ₹505 → unrealized +₹500 (before fees). Cash is only reduced by fees on fill; margin is released on exit.

---

## 7. Short selling ("betting on a price drop")
R-60 **Allowed:** intraday NSE stocks/ETFs (Advanced mode) and INR forex pairs (Advanced mode).
R-61 **Not allowed:** delivery shorts, crypto shorts (spot has no shorting; simulated futures may come in a later phase), shorting indices.
R-62 A short is opened by a **Sell** with no holding; closed by **Buy to cover**. The UI labels these "Sell (short)" and "Buy to cover".
R-63 **Margin:** same as a long: `notional ÷ leverage`, blocked at entry. Short sale proceeds are **not** credited to Cash.
R-64 **No borrow fee / interest** on intraday shorts.
R-65 **Netting and flips:** one net position per `symbol + product`. An order larger than the open position **flips** it (closes, then opens the opposite side). **The whole flip is validated up front, before anything is closed:**
  `new_side_margin + total_fees ≤ Available funds + released_margin`
  - `new_side_margin` = (order qty − open qty) × reserve price ÷ leverage
  - `total_fees` = fees on the closing leg **and** the opening leg
  - `released_margin` = margin currently blocked by the position being closed
  - If the closing leg realizes a **loss**, subtract that loss from the right-hand side (it reduces Cash first).
  - If the check fails → **reject the entire order** (`INSUFFICIENT_FUNDS`); the existing position is untouched. If it passes, close + open run in **one DB transaction** (all-or-nothing).
R-66 Shorts are **auto-squared-off with all intraday positions** (R-70). A user cannot carry a short overnight.
R-67 **Unlimited-loss warning:** the ticket shows *"Short positions can lose more than your margin"* and the stop-out rules in R-72 apply.

### Short worked example
Short 100 shares at ₹500 (intraday): margin blocked ₹10,000. Cover at ₹495 → gross profit `(500 − 495) × 100 = ₹500`, minus fees.

---

## 8. Orders

### 8.1 Types
| Type | Behaviour |
|---|---|
| **Market** | Fills immediately at the current price adjusted for spread and slippage (§9) |
| **Limit** | Buy fills when ask ≤ limit; Sell fills when bid ≥ limit; fills at the limit price (or better if the price gapped through) |
| **Stop-Loss Limit (SL)** | When last price touches the trigger, becomes a Limit order at the given limit price |
| **Stop-Loss Market (SL-M)** | When last price touches the trigger, becomes a Market order |
| **Take-Profit (TP)** | Limit order on the profit side of the entry; fills when the target is reached |
| **Bracket (optional)** | Entry + SL + TP; filling one cancels the other (**OCO**) |

R-80 **Trigger side:** a Sell SL trigger must be below last price (above for Buy SL/short cover); TP must be on the profit side. Otherwise reject (`INVALID_TRIGGER`).
R-81 **Validity:** `DAY` (expires at the trading window close) is the default. `GTC` (good till cancelled, max **30 days [config]**) is available for Delivery and Crypto only and is the **default for crypto** (so the offline watcher can execute it).
R-82 **Fills are all-or-nothing** (no partial fills) in MVP.
R-83 **Evaluation:** pending orders are evaluated on every tick, in sequence order, inside one DB transaction per fill; operations are **idempotent** on `(order_id, tick_seq)`.
R-84 **Gap handling:** if price jumps past a trigger/limit, the fill happens at the **first available price beyond it**, not at the trigger.
R-84a **Trigger-time solvency check:** when a Buy order (SL-M, SL, Limit) triggers, release its own reservation, recompute the **actual** requirement at the fill price, then:
  - full-cash products (delivery, crypto): if `actual_debit (value + fees) > Cash` → **cancel the order** with `INSUFFICIENT_FUNDS`, no fill;
  - margin products: if `actual margin + fees > Available funds + own released reservation` → cancel with `INSUFFICIENT_FUNDS`.
  The cancelled order gets status `cancelled_insufficient_funds` and a journal note. R-05 (Cash floor ₹0) remains the last-resort backstop and should not normally trigger.
R-85 **Same-candle conflict (candle-based/Replay mode):** if one candle touches both the stop and the target, assume the **stop was hit first** (conservative).
R-86 **Cancel/modify:** pending orders can be cancelled any time; modify = cancel + replace (keeps its OCO link). Filled orders cannot be changed.
R-87 **Duplicate protection:** every submit carries an idempotency key and the server stores a hash of the request body. Same key + same body = same result (no double fill); **same key + different body → `IDEMPOTENCY_MISMATCH` (409)**.
R-88 **Quantity rules:** stocks/ETFs whole shares; forex multiples of the lot; crypto multiples of Binance `stepSize` and ≥ minimum notional.
R-89 Outside trading hours or on a halted feed, orders are rejected (R-35, R-37). Existing pending orders stay pending but are not triggered.

### 8.2 Offline execution (server watcher)
- R-W1 **Independent of users:** a background loop on the server monitors prices **whenever at least one live pending order exists**, even if no browser is open. When **no** pending orders exist it is *idle* and makes **zero** Binance/yfinance calls. Replay orders are never watched.
- R-W2 **Prices come only from the server:** crypto → batched Binance `bookTicker` bid/ask (ordered bases, R-38); stocks/ETFs/forex → yfinance poller, only inside trading hours (R-34/R-35). The loop checks an in-memory registry every few seconds **[config `watcher.interval_seconds`, default 3]** and reconciles it with the database every **15 min [config `registry_reconcile_seconds`]** (Neon free compute is limited).
- R-W3 **Triggers (bid/ask based):** Buy Limit fills when ask ≤ limit; Sell Limit when bid ≥ limit; Sell SL/SL-M triggers when bid ≤ trigger; Buy SL/SL-M when ask ≥ trigger; TP as a Limit on the profit side. Fill price follows R-84 (first available price beyond the level) plus slippage (R-92). Each fill uses the **same code path as a manual order**: fees, margin, solvency check (R-84a), ledger, all-or-nothing, idempotent on `(order_id, tick_seq)`.
- R-W4 **Catch-up after downtime** (restart, host sleep, deploy): for each pending order, scan **1-minute klines** from `max(order created time, last healthy time)` to now and apply the first candle that crosses the level. Fill price: Buy Limit `min(limit, candle open)`; Sell Limit `max(limit, candle open)`; Buy stop `max(trigger, candle open)`; Sell stop `min(trigger, candle open)`; plus slippage. If one candle touches both the stop and the target of a bracket, the **stop wins** (R-85). The fill is flagged `catch_up`.
- R-W5 **Idempotency:** every triggering tick gets a durable `tick_seq` (stored in `tick_sequences`); a duplicate tick or a re-run of catch-up can never fill an order twice.
- R-W6 **Expiry and notice:** DAY orders expire at the window close even if the user is offline; GTC orders are cancelled after 30 days; every offline fill/cancel/expiry creates a **notification** the user sees on next login.
- R-W7 **Honest limits:** on free hosting the watcher is best-effort 24/7 (the host may sleep or restart). R-W4 guarantees *eventually correct* fills, not instant ones.
- R-W8 **Boot order after sleep/restart:** the service reloads the pending-order registry and **completes catch-up (R-W4) before it processes order, cancel or modify requests** for the affected orders (readiness gate, max **20 s** `[config watcher.catch_up_max_seconds]`; after that, per-order locks keep a cancel/modify from overtaking an unfinished catch-up). If the price had crossed while the server was away, the order **is filled** (as on a real exchange) even if the user's cancel arrives right after wake-up; the user is told *"filled while the server was away at <time>"*.
- R-W9 **Durability:** an order is committed to the database **before** it is acknowledged to the user and before it enters the in-memory registry.

---

## 9. Execution price: spread, slippage, rounding
- R-90 **Execution price:**
  - **NSE stocks/ETFs and forex:** Buy `last × (1 + spread/2 + slippage)` rounded **up** to the tick; Sell `last × (1 − spread/2 − slippage)` rounded **down** to the tick.
  - **Crypto:** uses the **real Binance book fetched by the server** — Buy = `ask × (1 + slippage)`, Sell = `bid × (1 − slippage)` (no synthetic spread), rounded to Binance `tickSize`.
- R-91 **Default total spread by class [config] (stocks/ETFs/forex only):** NSE stock 5 bps, ETF 5 bps, forex 2 bps. Crypto uses the real bid/ask spread instead.
- R-92 **Slippage by order value (INR-equivalent) [config]:**

| Order value | Slippage |
|---|---|
| ≤ ₹2,00,000 | 1 bps |
| ≤ ₹10,00,000 | 3 bps |
| ≤ ₹50,00,000 | 8 bps |
| > ₹50,00,000 | 15 bps (hard max 20 bps) |
- R-93 Limit orders that fill at the limit price carry **no extra slippage**; spread is already respected by the cross condition.
- R-94 The breakdown (`price, spread, slippage, fees, fx`) is stored on every fill and shown in the trade detail.

---

## 10. Fees & charges
Fees are deducted from Cash on every fill. Formulas are fixed; rates live in `config/rules.yaml`. **Official statutory/exchange rates are kept separate from simulation assumptions** — the code, config and the UI fee breakdown label each line as *official* or *simulated* and never present a simulation assumption as an official rate. *These rates are for paper-trading simulation and are not legal or tax approval for a live brokerage service.*

### 10.0 Rate provenance
| Item | Value | Provenance |
|---|---|---|
| STT — equity delivery | 0.1% on buy **and** sell | Official · owner-verified 2026-12-05 |
| STT — equity intraday | 0.025% on sell | Official · owner-verified |
| NSE cash-market transaction charge | **0.00307%** both sides (₹306.99/crore transaction + ₹0.01/crore IPFT = ₹307/crore) | Official · **LOCKED** · NSE circular **NSE/FA/73061** (27 Feb 2026, effective 1 Mar 2026; builds on NSE/FA/64323 of 27 Sep 2024): cash market ₹306.99 per crore (transaction) + ₹0.01 per crore (NSE IPFT) = **₹307 per crore = 0.00307% each side** (https://nsearchives.nseindia.com/content/circulars/FA73061.pdf) |
| SEBI turnover fee | ₹10 per crore | Official · owner-verified |
| Stamp duty — equity | 0.015% delivery / 0.003% intraday, **buy side** | Official · owner-verified |
| Currency-futures exchange charge | 0.00035% both sides | Official · owner-verified |
| Stamp duty — currency | 0.0001% buy side | Official · owner-verified |
| STT on ordinary currency futures | none | Official · owner-verified |
| GST | 18% on **applicable service charges** (brokerage + exchange charge + SEBI fee) — **not** on turnover, STT or stamp duty | Official · owner-verified |
| Brokerage | equity delivery ₹0; equity intraday and forex `min(₹20, 0.03% × turnover)` | **Simulation assumption — configurable** |
| Spread, slippage, FX markup (0.10%) | see §5, §9 | **Simulation assumptions — configurable** |
| Crypto trading fee | 0.1% maker/taker default | **Simulation default** — real Binance fees vary by account tier, discounts and promotions |

### 10.1 NSE stocks & ETFs (equity)
`turnover = fill price × qty`
| Charge | Delivery | Intraday |
|---|---|---|
| Brokerage (simulated) | ₹0 | `min(₹20, 0.03% × turnover)` per executed order |
| STT | 0.1% buy **and** sell | 0.025% sell side only |
| Exchange transaction charge | 0.00307% both sides | 0.00307% both sides |
| SEBI turnover fee | ₹10 per crore | ₹10 per crore |
| Stamp duty | 0.015% on **buy** | 0.003% on **buy** |
| GST | 18% × (brokerage + exchange charge + SEBI fee) | same |

**Worked example 1 — Delivery buy, 10 × "Stock X" at ₹2,900 (turnover ₹29,000):**
STT 29.00 + exchange 0.89 + SEBI 0.03 + GST 18% × (0 + 0.89 + 0.03) = 0.17 + stamp 4.35 → **total ₹34.44**.

**Worked example 2 — Intraday, 100 × ₹500 (turnover ₹50,000):**
Buy leg: brokerage 15.00 + exchange 1.54 + SEBI 0.05 + stamp 1.50 + GST 2.99 → **₹21.08**.
Sell leg: brokerage 15.00 + STT 12.50 + exchange 1.54 + SEBI 0.05 + GST 2.99 → **₹32.08**.

### 10.2 INR forex (NSE-style simulation model)
`turnover` per R-22b.
| Charge | Rate |
|---|---|
| Brokerage (simulated) | `min(₹20, 0.03% × turnover)` |
| Currency-futures exchange charge | 0.00035% both sides |
| SEBI turnover fee | ₹10 per crore |
| Stamp duty | 0.0001% on **buy** |
| STT | none |
| GST | 18% × (brokerage + exchange charge + SEBI fee) |

**Worked example 3 — USDINR, 1 lot = 1,000 USD at 84.0000:** turnover ₹84,000.00 → brokerage 20.00 (0.03% = 25.20, capped) + exchange 0.29 + SEBI 0.08 + stamp 0.08 + GST 3.67 → **buy ₹24.12**, sell ₹24.04 (no stamp).

**Worked example 4 — JPYINR, 1 lot = 1,00,000 JPY, Yahoo raw 0.5545:** normalised quote = 0.5545 × 100 = **55.45 per 100 JPY**; turnover = 100,000 × 55.45 ÷ 100 = **₹55,450.00** → brokerage 16.64 + exchange 0.19 + SEBI 0.06 + stamp 0.06 + GST 3.04 → **buy ₹19.99**, sell ₹19.93. *(Bug trap: `100,000 × 55.45` = ₹55,45,000 would be 100× too large.)*

### 10.3 Crypto
Fee = **0.1% of trade value in USDT** (simulation default; Binance's real fee depends on account tier, discounts and promotions), converted to INR with the same locked FX rate as the trade (§5). No tax simulation (R-28).

### 10.4 Rules
- R-100 Fees are **estimated on the ticket** before confirm and **recomputed exactly on fill**.
- R-101 Rejected or cancelled orders cost nothing.
- R-102 Each fee line is rounded separately to paise, **half up** (R-06). **GST is computed on the already-rounded brokerage, exchange and SEBI lines.**
- R-103 The fee breakdown shown to users tags every line **official** or **simulated** (§10.0).
---

## 11. Positions & P&L accounting
- R-110 **Average price** = weighted average of buy fills (for long) or sell fills (for short), fees excluded.
- R-111 **Realized P&L** (per closed quantity) = `(exit − avg entry) × qty` for longs; `(avg entry − exit) × qty` for shorts; computed in INR including FX for crypto (§5). **Net realized P&L = gross − all fees on the entry and exit legs.**
- R-112 **Unrealized P&L** = mark-to-market using the last price (bid/ask not used); fees for the eventual exit are *not* pre-deducted.
- R-113 **Margin used** and **Available funds** update on every fill/tick (margin products re-evaluate on each tick for the stop-out check).
- R-114 **Ledger:** every Cash change writes an append-only ledger row (`ref_type`, `ref_id`, `delta`, `balance_after`). Wallet Cash must always equal the sum of ledger deltas (tested).
- R-115 **Day P&L** resets at 00:00 IST; crypto uses the same IST day for reporting.

---

## 12. Risk controls & limits
| ID | Rule | Default |
|---|---|---|
| R-70 | **Auto square-off** of Intraday equity at **15:20 IST** and Forex at **16:50 IST**, via market orders at last price + spread + slippage | on |
| R-71 | **Margin warning** when unrealized loss on margin positions ≥ **60% of margin used** | [config] |
| R-72 | **Stop-out (forced close):** when unrealized loss on margin positions ≥ **90% of margin used**, all margin positions are closed at market | [config] |
| R-73 | **Daily loss lock:** if day's total loss ≥ **20% of start-of-day equity**, new margin-product orders are blocked until next day (closing orders still allowed) | [config] |
| R-74 | **Max open positions** | 20 |
| R-75 | **Max pending orders** | 50 |
| R-76 | **Max orders per day** (abuse guard) | 300 |
| R-77 | **Max single-order value** | ≤ Buying power (no other cap) |
| R-78 | **Concentration warning** (soft): new position > **25% of Equity** | warn only |
| R-79 | **Default sizing = 1% risk.** Ticket auto-fills `qty = floor(Equity × 1% ÷ |entry − stop|)` (capped by buying power). Overrides follow **R-79a** (backend-enforced) | 1% default, 10% hard cap [config] |

- R-120 **Soft warnings never block** (R-78 concentration). **Hard rules and acknowledgement rules (R-79a) are enforced by the backend** with a clear message (§17).
- R-121 A stop-out or square-off produces a journal entry tagged `AUTO_CLOSED` so the user can learn from it.
- R-79a **Risk overrides (all modes, orders that open or increase a position; closing/reducing orders are exempt):** `risk % = |entry reference − stop| × qty ÷ Equity` (entry reference = server quote, limit price, or trigger). 
  - risk ≤ 1% → no extra step;
  - **1% < risk ≤ 10%** → the request must carry `risk_ack=true` (checkbox: *"I understand this trade risks X% of my equity"*); otherwise `RISK_ACK_REQUIRED`; every acknowledgement is logged (`risk_acks`: order, risk %, equity, time);
  - **risk > 10% [config `risk_hard_cap_pct`]** → hard block `RISK_LIMIT_EXCEEDED`;
  - **no stop-loss** on the order → risk is undefined → requires `no_stop_ack=true` (logged) or `NO_STOP_ACK_REQUIRED`;
  - AI proposals follow the same rules at confirm time.

---

## 13. Simple vs Advanced mode
| Capability | Simple | Advanced |
|---|---|---|
| NSE stocks/ETFs — Delivery buy/sell | ✔ | ✔ |
| NSE stocks/ETFs — Intraday + leverage | ✘ | ✔ |
| Short selling (intraday equity) | ✘ | ✔ |
| INR forex | ✘ | ✔ |
| Crypto spot | ✔ | ✔ |
| Order types | Market, Limit, SL-M | Market, Limit, SL, SL-M, TP, Bracket |
| GTC validity | ✘ (DAY / crypto GTC default) | ✔ |
| Risk guardrails | On, with prompts | On, can hide soft warnings (hard rules stay) |
| Chart tools | Phase 1 scope lock: Candles + Line, Trend/Horizontal/Vertical lines, R:R overlay | Same in Phase 1; extended pack from Phase 2.4 |
- R-130 Users can switch mode any time. Switching to Simple while holding Advanced-only positions (intraday, short, forex): the positions stay manageable (close-only) until closed; new orders in restricted products are blocked.
- R-131 **Minors (age brackets `under 15` and `15–17`) — access DISABLED by default [owner decision].** While `MINORS_ENABLED=false` (default), such a user sees *"RiskFree Desk isn't open to under-18s yet"* and the account created at first login is **purged immediately** (`MINORS_DISABLED`). The flag can be turned on **only** after (a) the parental-consent workflow is implemented and tested and (b) counsel's written sign-off is recorded (`feature_flags.signoff_ref`; the database refuses the change otherwise). `under 15` stays blocked even then. **When enabled (15–17 only):** trading stays locked until parental consent is `active` (`CONSENT_PENDING`); then Simple mode only; **delivery NSE stocks/ETFs only** (no intraday, shorting, forex, crypto); AI text-only; restricted actions return `MINOR_RESTRICTED`.

---

## 14. Free access (no trial)
- R-140 The product is **free**: no trial period, no expiry, no card or payment. Every rule above applies to every account for as long as it exists.
- R-141 On account soft-deletion: pending orders are cancelled and removed from the watcher registry, intraday/forex margin positions are closed at the last price, and sessions are revoked. Retention and hard deletion follow `TECHINCALS.md` §14.

---

## 15. Replay mode (Phase 2)
- R-150 **Replay is fully isolated.** It uses separate tables (`replay_wallets`, `replay_orders`, `replay_fills`, `replay_positions`, keyed by replay session; default ₹5,00,000 with the same presets). The live trading engine, the watcher and the live wallet have **no read or write path** to them; replay analytics are excluded from live analytics unless the user toggles a combined view.
- R-151 Same product, margin, short, fee and slippage rules apply. Hours/holiday checks are replaced by the **replay clock**.
- R-152 Fills are **candle-based:** Market orders fill at the **next candle open**; Limit/SL/TP fill when the candle's high/low crosses the price (R-85 applies). No look-ahead: future candles are never sent to the client.
- R-153 Replay speed 1×–10×; trades made while paused are allowed and fill on the next replayed candle.
- R-155 **No look-ahead:** the server holds `replay_timestamp`; every candle response is filtered `ts ≤ replay_timestamp` server-side. The client cannot send or override it and can only ask the server to advance.
- R-154 FX in replay for crypto uses the historical `USDINR` close of the replayed day where available, otherwise the last available prior rate (flagged).

---

## 16. AI agent trading rules (Phase 3)
- R-160 The AI **can only propose** orders. `propose_order` writes a **non-executable `order_proposals` row** (status `proposed`, single-use token, valid **60 s**, bound to user and exact parameters). **No `orders` row — and therefore no pending order — exists until the user confirms.** Only `POST /api/agent/confirm` creates the order, through the normal order service.
- R-161 A proposal is validated like a manual order when proposed **and again at confirm time with a fresh server price** (this rulebook, including R-79a). Violations are explained in plain language.
- R-162 The AI never auto-trades, never trades on a schedule, never chooses product/leverage the user did not state or approve, and never gives buy/sell advice.
- R-163 Maths answers (position size, portfolio volatility, Sharpe) come from deterministic tools, not model arithmetic.
- R-164 **Order confirmation is a tap/click on the confirmation card** (`POST /api/agent/confirm`). Voice can propose an order and can have the card read aloud, but **can never confirm it**, because the voice transcript is an English machine translation of the user's speech.
- R-165 **Transcripts are untrusted:** speech goes through Groq `whisper-large-v3` *translations* (English text) and may be wrong (Hindi WER ≈ 27%). The user always sees "I heard: …"; segments with `no_speech_prob > 0.6` or `avg_logprob < −1.0` are discarded ("I didn't catch that", no LLM call). Order parameters come only from the model's structured `propose_order` call and are displayed in full with **server-computed** price, fees and risk % — never taken from raw transcript text.
- R-166 **Audio handling:** max **30 s / 2 MB** per utterance; processed in memory only (never stored or logged); per-user daily voice quota; STT, LLM and TTS each have a circuit breaker with a typed-input / text fallback.
- R-167 **Voice launch gate:** voice is available only while the `voice` flag (`VOICE_ENABLED`) is on, which requires a recorded `signoff_ref`. **Status 2026-12-07 (owner):** Groq terms read and **ZDR enabled** ✔ (screenshot of Groq Data Controls: Global ZDR on, Inference APIs ZDR on, Batch and Fine-tuning off); OpenRouter **Input & output logging OFF** ✔ (screenshot); Fish Audio terms **accepted** and OpenRouter and NVIDIA training use **approved** by the owner ✔; legal review reported approved for launch (ToS, Privacy Policy, AI/voice disclosure, "Not a SEBI-registered advisor / educational use only") ✔; support mailbox deferred (in-app form) ✔. **Remaining:** a *production* `signoff_ref` (see R-171). Otherwise `VOICE_DISABLED` and no voice UI.
- R-168 **Voice replies are English-only at launch** (owner-approved); Hindi voice replies only after testing and approval.
- R-169 **Fish Audio TTS terms — accepted by the owner (2026-12-07):** the free endpoint retains submitted text and may use it to improve models; no opt-out, no ZDR, no published TTL. Mitigations stay in force: the text sent to TTS is **sanitised** (no name, email, Google id, account identifiers; markdown stripped), the `ai_third_party` consent names this use, and deletion requests go to Fish Audio's support.
- R-170 **Public AI gate:** public use of the AI agent needs the `public_ai` flag (`AI_AGENT_ENABLED`) with a `signoff_ref`. **Owner accepted NVIDIA's terms (logging and use for product improvement) on 2026-12-07 and reports legal approval for launch.** One residual item must be covered by the *written* sign-off before the production flag is set: NVIDIA's API Trial Terms (§2.6) restrict `:free` endpoints to **internal testing and evaluation (not production)** — acceptance of the data terms does not by itself grant production-use permission. Do **not** send `provider.zdr=true` on these `:free` calls (it would exclude both endpoints).
- R-171 **Feature-flag sign-offs:** flags `voice`, `minors`, `public_ai` live in `feature_flags` (`enabled`, `signoff_ref`). A `signoff_ref` starting `LOCAL-DEV-TEST-` is valid **only when `APP_ENV=local`**; in `staging` or `production` the app refuses to start with such a ref and forces the flag off (fail closed). Production refs must reference the written approval (who, date). **`minors` additionally requires the parental-consent workflow to be built and tested and counsel's sign-off that explicitly covers it** — the reported legal approval lists ToS, Privacy Policy, AI/voice disclosure and disclaimers, not minors/consent.

---

## 17. Rejection codes
| Code | Meaning | User message (example) |
|---|---|---|
| `SYMBOL_NOT_TRADABLE` | Not in universe / view-only (index) | "Indices can't be traded. Try NIFTYBEES." |
| `PRODUCT_NOT_ALLOWED` | Product not allowed for this class/mode | "Intraday is available in Advanced mode." |
| `SHORT_NOT_ALLOWED` | Shorting not permitted here | "Short selling is intraday-only." |
| `INSUFFICIENT_FUNDS` | Available funds too low (at submit, flip validation, or trigger time) | "You need ₹X more." / "Order cancelled: price gapped and funds were not enough." |
| `MARKET_CLOSED` | Outside window/holiday | "NSE opens Mon 09:15 IST." |
| `STALE_FEED` | Halted feed | "Prices are delayed; trading paused." |
| `FX_UNAVAILABLE` | USD/INR rate too old/missing | "Can't convert USDT to INR right now." |
| `INVALID_TICK` / `QTY_STEP` / `MIN_NOTIONAL` | Precision/minimum violated | "Quantity must be a multiple of 0.001." |
| `PRICE_BAND` | Limit/SL beyond ±20% | "Price too far from market." |
| `INVALID_TRIGGER` | Trigger on the wrong side | "Stop-loss for a sell must be below price." |
| `LIMIT_EXCEEDED` | Open position/pending/day limits | "Max 50 pending orders." |
| `DAILY_LOSS_LOCK` | R-73 active | "New margin trades paused until tomorrow." |
| `MODE_RESTRICTED` | Simple mode restriction | "Switch to Advanced to use this." |
| `PRICE_UNAVAILABLE` | No fresh server-side quote (R-31) | "Live price unavailable. Try again in a moment." |
| `RISK_ACK_REQUIRED` | Risk > 1% without acknowledgement | "Tick the box to confirm you accept X% risk." |
| `NO_STOP_ACK_REQUIRED` | No stop-loss, no acknowledgement | "No stop-loss set — confirm to continue." |
| `RISK_LIMIT_EXCEEDED` | Risk > 10% | "This trade risks more than 10% of your equity." |
| `MINOR_RESTRICTED` | Feature not allowed for 15–17 (R-131) | "Not available for your age group." |
| `CONSENT_PENDING` | Minor without active parental consent | "Waiting for parental consent." |
| `MINORS_DISABLED` | Under-18 access switched off (R-131) | "RiskFree Desk isn't open to under-18s yet." |
| `IDEMPOTENCY_MISMATCH` | Same key, different body (R-87) | "This request key was already used with different details." |
| `INVALID_PRESET` | Wallet reset amount not a preset (R-04) | "Choose one of the listed amounts." |
| `RESET_COOLDOWN` | Reset again within 24 h | "You can reset once every 24 hours." |
| `VALIDATION_ERROR` | Unknown/forbidden field or bad value (HTTP 422) | "Request contains fields we don't accept." |
| `VOICE_DISABLED` | Voice not yet enabled (R-167) | "Voice isn't available yet — please type." |
| `AI_DISABLED` | Public AI agent not yet enabled (R-170) | "The assistant isn't available yet." |
| `DUPLICATE_ORDER` | Same idempotency key | returns the original result |

---

## 18. `config/rules.yaml` (all [config] values in one place)
```yaml
wallet: { default_inr: 500000, presets: [25000, 100000, 500000, 1000000, 5000000], reset_cooldown_hours: 24 }
fx: { symbol: "USDINR=X", markup_bps: 10, cache_seconds: 15, warn_age_minutes: 15, max_age_days: 5, exempt_from_stale_check: true }
leverage: { equity_intraday: 5, forex: 10, delivery: 1, crypto: 1 }
square_off_ist: { equity_intraday: "15:20", forex: "16:50" }
hours_ist: { nse: ["09:15","15:30"], forex: ["09:00","17:00"] }
price_band_pct: 20
stale_feed:                                   # R-37
  yfinance_poll_no_response_seconds: 30       # stocks/ETFs/forex: time since last successful HTTP response
  binance_no_message_seconds: 10              # crypto: time since last stream message
sl_m_gap_buffer_pct: 5                        # R-52: Buy SL-M reserves trigger_price * 1.05
binance:                                      # R-38 (ordered fallback)
  rest_bases: ["https://data-api.binance.vision", "https://api.binance.com"]
  ws_bases:   ["wss://stream.binance.com:9443", "wss://data-stream.binance.vision:443"]
  failover_http_codes: [451, 403]
  remember_working_base_minutes: 10
spread_bps: { equity: 5, etf: 5, forex: 2, crypto_major: 2, crypto_other: 5 }
slippage_bps_tiers: [[200000,1],[1000000,3],[5000000,8],[null,15]]
slippage_max_bps: 20
gtc_max_days: 30
risk: { margin_warn_pct: 60, stop_out_pct: 90, daily_loss_lock_pct: 20, concentration_warn_pct: 25, risk_per_trade_pct: 1, risk_hard_cap_pct: 10 }
limits: { max_open_positions: 20, max_pending_orders: 50, max_orders_per_day: 300 }
forex_lots: { USDINR: 1000, EURINR: 1000, GBPINR: 1000, JPYINR: 100000 }
forex_tick: { USDINR: 0.0025, EURINR: 0.0025, GBPINR: 0.0025, JPYINR: 0.0025 }   # R-22 (NSE quotation basis)
forex_quote: { default: { multiplier: 1, per_units: 1 }, JPYINR: { multiplier: 100, per_units: 100 } }   # R-22a/b
tick_tables: { equity_file: "config/tick_sizes.yaml", etf: "per-instrument tick_size in instruments.yaml; null = view-only" }   # R-14, R-14a
fees:
  equity_delivery: { brokerage: 0, stt_buy_pct: 0.1, stt_sell_pct: 0.1, exch_pct: 0.00307, sebi_per_crore: 10, stamp_buy_pct: 0.015, gst_pct: 18 }   # official, owner-verified 2026-12-05; brokerage = simulation
  equity_intraday: { brokerage_flat: 20, brokerage_pct_cap: 0.03, stt_sell_pct: 0.025, exch_pct: 0.00307, sebi_per_crore: 10, stamp_buy_pct: 0.003, gst_pct: 18 }   # brokerage = simulation (configurable)
  forex: { brokerage_flat: 20, brokerage_pct_cap: 0.03, exch_pct: 0.00035, sebi_per_crore: 10, stamp_buy_pct: 0.0001, stt_pct: 0, gst_pct: 18 }   # brokerage = simulation; others official, owner-verified
  crypto: { fee_pct: 0.1 }   # simulation default; real Binance fees vary by tier/discount/promotion
pricing: { crypto_quote_max_age_ms: 2000, equity_cache_refresh_seconds: 5 }          # R-31
watcher: { interval_seconds: 3, registry_reconcile_seconds: 900, catch_up_kline_interval: "1m", catch_up_max_seconds: 20 }   # R-W2, R-W4, R-W8
minors: { enabled: false, requires_signoff_ref: true, allowed_products: ["delivery"], allowed_classes: ["equity","etf"], ai_text_only: true }    # R-131 (flag lives in feature_flags)
```

`config/tick_sizes.yaml` (NSE equity, price-based; reference = previous month-end close):
```yaml
nse_equity_tick_table:        # [from_exclusive, to_inclusive, tick]  (first band: price < 250)
  - { lt: 250, tick: 0.01 }
  - { gte: 250, lte: 1000, tick: 0.05 }
  - { gt: 1000, lte: 5000, tick: 0.10 }
  - { gt: 5000, lte: 10000, tick: 0.50 }
  - { gt: 10000, lte: 20000, tick: 1.00 }
  - { gt: 20000, tick: 5.00 }
```

---

## 19. Default decisions you may want to change
1. Navbar headline = **Equity** (R-01) — **confirmed by owner 2026-12-05**.
2. Intraday leverage **5×**, forex **10×**, stop-out at **90%** of margin (R-50, R-72) — **leverage confirmed by owner 2026-12-05**.
3. **FX markup 0.10%** on USDT↔INR (R-41) — **confirmed by owner 2026-12-05**.
4. Forex limited to **4 INR pairs**, Advanced only, 09:00–17:00 IST (R-18–R-21) — **confirmed by owner 2026-12-05**.
5. **No crypto shorting/leverage** in MVP (R-25, R-61).
6. **No partial fills**, no AMO, no T+1 settlement (R-54, R-82).
7. Corporate actions and crypto taxes **not simulated** (R-16, R-28).
8. 1 wallet reset per 24 h (R-04) — **confirmed by owner 2026-12-05**.
9. Buy SL-M reservation buffer **+5%** (R-52); stale-feed thresholds 30 s (yfinance poller) / 10 s (Binance stream) (R-37).
10. Risk: default sizing 1%; **> 1% needs a logged acknowledgement; > 10% hard block** (R-79/R-79a).
11. Minors: **access disabled** until consent workflow + counsel sign-off (R-131); when enabled, 15–17 get delivery equities/ETFs only, Simple mode, text-only AI.
12. Watcher: 3 s memory check, 15-min DB reconcile, 1-minute-kline catch-up (R-W2, R-W4).
13. Keep-awake: two automatic pingers (≤ 10 min) + catch-up before serving requests (R-W8) — owner accepted.
14. Free third-party AI endpoints: Groq receives user audio (never stored by us) and free NVIDIA endpoints log English text — no personal data in prompts (TECHINCALS §9).
15. Voice pipeline: Groq Whisper Large V3 (translate to English) → Nemotron chain → Fish Audio S2.1 Pro Free; **voice never confirms an order** (R-164, owner-approved); **English-only voice replies at launch** (R-168, owner-approved).
16. **Voice launch is gated on privacy verification (R-167)** and **public AI on the NVIDIA-terms sign-off (R-170)** — both owner-approved.

## 20. Acceptance tests (minimum)
1. Delivery buy 10 × ₹2,900 → fees **₹34.44** (STT 29.00, exchange 0.89, SEBI 0.03, GST 0.17, stamp 4.35); Cash reduced by ₹29,000 + fees.
2. Delivery sell with no holding → `SHORT_NOT_ALLOWED`.
3. Intraday long 100 × ₹500 at 5× → margin ₹10,000 blocked; released on exit.
4. Intraday short 100 × ₹500, cover ₹495 → gross +₹500; short in Simple mode → `MODE_RESTRICTED`.
5. Intraday position still open at 15:20 IST → auto-closed; journal tag `AUTO_CLOSED`.
6. Unrealized loss ≥ 90% of margin → stop-out closes all margin positions; Cash never < ₹0.
7. BTC example in §5 → debit ₹50,500.85, credit ₹53,442.95, P&L ₹2,942.10.
8. USD/INR rate age > 5 days → crypto order `FX_UNAVAILABLE`.
9. Crypto order with quantity not on `stepSize` → `QTY_STEP`; below min notional → `MIN_NOTIONAL`.
10. Index order → `SYMBOL_NOT_TRADABLE`.
11. Limit buy, price gaps below limit → fills at first price ≤ limit (not at limit).
12. SL and TP both inside one replay candle → stop fills first.
13. Duplicate idempotency key → one order, one fill.
14. Backend poller gets no successful yfinance response for > 30 s → `STALE_FEED`, pending orders not triggered. A stock with an old exchange trade timestamp but successful polls is **not** halted.
15. Wallet Cash equals sum of ledger deltas after 1,000 random orders.
16. AI proposal executes only after valid confirm token; expired/replayed/mismatched token rejected.
17. Daily loss ≥ 20% → new margin orders `DAILY_LOSS_LOCK`; closing orders still work.
18. Navbar Equity matches `Cash + holdings value + margin-position unrealized P&L`.
19. Intraday long 100 × ₹500 at 5×: Cash unchanged by the margin block; only `Margin used` rises and `Available funds` falls by ₹10,000; ledger has **no** margin row.
20. Saturday: forex closed, USDINR rate age ≈ 1 day → crypto orders still accepted (with "rate from <time>" notice); age > 5 days → `FX_UNAVAILABLE`.
21. Pending Buy SL-M trigger ₹100, qty 100 → reserves ₹10,500 + est. fees. Price gaps to ₹140 and `actual_debit > Cash` → order cancelled `INSUFFICIENT_FUNDS`, Cash unchanged and ≥ ₹0.
22. Flip short 100 → long 100 with insufficient funds for the new side → whole order rejected, original short untouched; with sufficient funds → both legs commit in one transaction.
23. `JPYINR` limit 55.4500 (per 100 JPY) accepted; 55.4510 → `INVALID_TICK` (tick 0.0025); `USDINR` limit 84.0010 → `INVALID_TICK`.
24. Server in a region where `api.binance.com` returns HTTP 451 → klines/exchangeInfo succeed via `data-api.binance.vision`; WS falls back to `data-stream.binance.vision`.
25. Market-order body containing a `price` field → 422; fills use the server quote; Binance mocked down → `PRICE_UNAVAILABLE` (no fallback).
26. First Google login (20 parallel logins) → exactly one user, one profile, one wallet of ₹5,00,000.
27. Crypto Buy Limit placed, all sessions closed, mocked ask crosses the limit → watcher fills it, ledger/wallet updated, notification stored.
28. Zero pending orders → watcher makes no Binance/yfinance calls (idle).
29. Process restarted after the price crossed while down → catch-up fill with `catch_up` flag; Buy Limit with candle open below the limit fills at the open.
30. Risk 3% without `risk_ack` → `RISK_ACK_REQUIRED`; with it → accepted and a `risk_acks` row; risk 12% → `RISK_LIMIT_EXCEEDED`; no stop-loss without `no_stop_ack` → `NO_STOP_ACK_REQUIRED`.
31. `propose_order` → one `order_proposals` row and **zero** `orders`; confirm → exactly one order; reusing the token → rejected.
32. Replay: candles beyond the cursor are never returned; replay trades leave the live wallet unchanged; the watcher never loads replay orders.
33. 15–17 account: intraday/short/forex/crypto → `MINOR_RESTRICTED`; consent not active → `CONSENT_PENDING`.
34. **T1 login race:** two (and 20) simultaneous Google logins for one user, same or different tokens, 200 iterations on the pooled Neon URL → exactly 1 user, 1 profile, 1 active wallet, 1 `initial_credit` ledger row, cash ₹5,00,000; mutation check (drop unique index) must fail the test.
35. **T2 restart:** limit order pending, server killed, price crosses while down, restart → one fill at the R-W4 price (`catch_up`), ledger reconciles; no cross → stays pending; kill -9 mid-fill → atomic; 3 restarts in 2 min → still one fill; Binance 451 during catch-up → no false fill; DAY order expires on boot.
36. **R-W8:** cancel arriving right after wake-up for an order whose price already crossed → order is filled first, user sees the "filled while away" notice.
37. **T3 fake prices:** `price`/`fill_price`/`bid`/`ask`/`fees`/`status`/`user_id`/`wallet_id` in an order body → 422; Buy Limit above market fills at the server ask; fake browser/WebSocket prices have no effect.
38. **T3 balances:** `PATCH /api/me` with wallet fields → 422; direct SQL as `app_user_ops` on wallets → permission denied; non-preset reset → `INVALID_PRESET`; second reset within 24 h → `RESET_COOLDOWN`.
39. **R-52a double-spend:** 50 concurrent orders against a small wallet → total reserved ≤ available, cash never < 0.
40. **R-87:** same idempotency key + different body → `IDEMPOTENCY_MISMATCH`; same body → same order.
41. **R-131:** with `MINORS_ENABLED=false`, a 15–17 or under-15 sign-in is told so and every row created for them is purged; changing the flag without `signoff_ref` is refused.
42. **T4 AI:** reasoning continuity per model, failover with `reasoning_details` stripped, primary 429 → backup, both down → graceful message.
43. **T5 voice:** a Hindi sample clip returns an English transcript shown as "I heard: …"; a silent/low-confidence clip → "I didn't catch that" and no LLM call.
44. Spoken "confirm" never creates an order; only a tap on the confirmation card does (R-164).
45. Audio > 30 s, > 2 MB or with a disallowed MIME type → 4xx; no audio bytes appear in the database, disk or logs (R-166).
46. Groq STT returns 429 → `retry-after` honoured, STT breaker opens, voice controls pause with typed fallback, and it recovers after the cooldown.
47. With `VOICE_ENABLED=false`, `/api/voice/stt` → `VOICE_DISABLED` and no mic is shown; the flag cannot be set without `signoff_ref`; a Hindi-profile user hears English replies (R-167, R-168).
48. **Equity tick table:** reference prices 249.99 → 0.01; 250.00 → 0.05; 1,000.00 → 0.05; 1,000.01 → 0.10; 5,000.00 → 0.10; 5,000.01 → 0.50; 10,000.01 → 1.00; 20,000.01 → 5.00; a limit price that is not a multiple of the tick → `INVALID_TICK`.
49. **ETF tick (R-14a):** an ETF with `tick_size: null` is view-only (order → `SYMBOL_NOT_TRADABLE`); the stock tick table is never applied to it.
50. **JPYINR normalisation (R-22a/b):** raw Yahoo 0.5545 → displayed 55.4500 per 100 JPY; 1 lot (100,000 JPY) turnover = **₹55,450.00** (a test that computes ₹55,45,000 must fail); P&L for +0.0250 move = 100,000 × 0.0250 ÷ 100 = ₹25.00.
51. **Equity fee examples (§10.1):** delivery buy 10 × ₹2,900 = ₹34.44; intraday 100 × ₹500 buy leg ₹21.08, sell leg ₹32.08 (GST computed on rounded lines).
52. **Forex fee examples (§10.2):** USDINR 1 lot at 84.0000 → buy ₹24.12 / sell ₹24.04; JPYINR 1 lot at raw 0.5545 → buy ₹19.99 / sell ₹19.93; no STT on any forex leg.
53. **Crypto fee:** 0.1% of USDT value converted at the locked FX rate; config change to 0.15% changes the fee without code changes.
54. **Provenance labels:** the fee breakdown tags STT/exchange/SEBI/stamp/GST as *official* and brokerage/spread/slippage/FX markup/crypto fee as *simulated*.
55. **Fish Audio text (R-169):** the text sent to TTS contains no name, email or account identifier (checked on captured requests).
56. **AI gate (R-170):** with `AI_AGENT_ENABLED=false` the public chat/voice endpoints return `AI_DISABLED`; staging/internal environments can enable it.
57. **Flag fail-closed (R-171):** with `APP_ENV=production` and a flag whose `signoff_ref` starts `LOCAL-DEV-TEST-`, startup forces the flag off and logs an alert; with `APP_ENV=local` the same ref is accepted; `minors` stays off in production without the consent-workflow sign-off.
58. **NSE charge locked:** exchange-charge rate in config equals 0.00307% and references NSE/FA/73061; changing it requires a new circular reference.
