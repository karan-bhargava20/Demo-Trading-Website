"""Offline processing driven by an in-memory registry and trusted market feeds."""

import asyncio
import logging
from collections import defaultdict
from contextlib import AsyncExitStack
from datetime import UTC, date, datetime, time, timedelta
from time import monotonic
from typing import Any
from uuid import UUID

import psycopg
from fastapi import HTTPException
from psycopg.rows import DictRow
from starlette.concurrency import run_in_threadpool

from app.accounts import connect, set_account_scope
from app.market_feeds import Candle, FeedUnavailable, Observation
from app.market_stream import Queue, offer
from app.markets import IST, instruments, market_session
from app.pricing import Quote
from app.trading import TradingService, live_match
from app.trading_market import TradingMarket
from app.trading_rules import (
    Cost,
    ExecutionMarket,
    OrderInput,
    TradingError,
    cost,
    dec,
    paise,
    rules,
)
from app.trading_store import Db

logger = logging.getLogger(__name__)


def observed_quote(observation: Observation, source: str) -> Quote:
    return Quote.model_validate({"bid": observation.bid, "ask": observation.ask, "last": observation.last,
                                 "ts": observation.at, "source": source,
                                 "age_ms": int((datetime.now(UTC) - observation.at).total_seconds() * 1000)})


def recovery_match(order: OrderInput, market: ExecutionMarket, bar: Candle,
                   activated: bool) -> tuple[Cost | None, bool]:
    opened, low, high = map(dec, (bar.open, bar.low, bar.high))
    trigger = order.trigger_price
    crossed = trigger is not None and (high >= trigger if order.side == "buy" else low <= trigger)
    if crossed and trigger is not None and order.type == "sl_m":
        first = max(trigger, opened) if order.side == "buy" else min(trigger, opened)
        return cost(order, market, base=first), True
    limit = order.limit_price
    if limit is None or (order.type == "sl" and not (activated or crossed)):
        return None, activated
    # A newly activated stop-limit can fill in this candle only when the open itself crossed
    # the stop, or the stop execution price already satisfies the limit.
    reference = opened
    if order.type == "sl" and not activated and trigger is not None:
        reference = max(trigger, opened) if order.side == "buy" else min(trigger, opened)
        if (reference > limit if order.side == "buy" else reference < limit):
            return None, True
    if (low <= limit if order.side == "buy" else high >= limit):
        first = min(limit, reference) if order.side == "buy" else max(limit, reference)
        return cost(order, market, base=first, spread=False, limit=limit), activated or crossed
    return None, activated or crossed


REGISTRY_COLUMNS = """
 id AS order_id,user_id,wallet_id,symbol,product,body,created_at,expires_at,evaluated_at,triggered,oco_group,source
"""


def load_registry() -> tuple[list[DictRow], list[DictRow]]:
    with connect() as db:
        orders = db.execute("SELECT * FROM public.fn_live_watcher_registry()").fetchall()
        owners = db.execute("SELECT DISTINCT user_id FROM public.fn_live_margin_registry()").fetchall()
        margins = []
        for owner in owners:
            user = owner["user_id"]
            set_account_scope(db, user)
            margins.extend(margin_positions(db, user))
        return orders, margins


def margin_positions(db: Db, user: UUID) -> list[DictRow]:
    return db.execute("""
        SELECT p.user_id,p.wallet_id,p.symbol,p.product,p.average_price,p.quantity,p.margin_paise,t.opened_at
        FROM public.positions p JOIN public.trades t ON t.id=p.trade_id AND t.user_id=p.user_id
        WHERE p.user_id=%s AND p.product IN ('intraday','forex')
        """, (user,)).fetchall()


def load_user(user: UUID) -> tuple[list[DictRow], list[DictRow]]:
    with connect() as db:
        set_account_scope(db, user)
        rows = db.execute(
            f"SELECT {REGISTRY_COLUMNS} FROM public.orders WHERE user_id=%s AND status='pending' ORDER BY created_at,id",
            (user,),
        ).fetchall()
        return rows, margin_positions(db, user)


def save_checkpoints(checkpoints: list[tuple[UUID, UUID, datetime]], now: datetime) -> None:
    with connect() as db:
        for user, order_id, at in checkpoints:
            set_account_scope(db, user)
            db.execute("""
                UPDATE public.orders SET evaluated_at=greatest(evaluated_at,%s)
                WHERE id=%s AND user_id=%s AND status='pending'
                """, (at, order_id, user))
        db.execute("""
            INSERT INTO public.watcher_state (id,last_ok_at) VALUES (true,%s)
            ON CONFLICT (id) DO UPDATE SET last_ok_at=excluded.last_ok_at
            """, (now,))
        db.execute("SELECT public.fn_prune_live_ticks()")


class OrderWatcher:
    def __init__(self, market: TradingMarket, trading: TradingService) -> None:
        self.market = market
        self.trading = trading
        self.registry: dict[str, dict[UUID, DictRow]] = defaultdict(dict)
        self.margin: dict[UUID, list[DictRow]] = {}
        self.locks: dict[str, asyncio.Lock] = {symbol: asyncio.Lock() for symbol in instruments()}
        self.listeners: dict[UUID, set[Queue]] = defaultdict(set)
        self.registry_lock = asyncio.Lock()
        self.dirty_users: set[UUID] = set()
        self.recovering: set[UUID] = set()
        self.last_tick: datetime | None = None
        self.last_cycle_at: float | None = None
        self.checked_at: dict[UUID, datetime] = {}
        self.last_yahoo = 0.0
        self.last_reconcile = monotonic()
        self.started = monotonic()
        self.loaded = False
        self.task: asyncio.Task[None] | None = None
        self.margin_task: asyncio.Task[None] | None = None
        self.warned_on: dict[UUID, date] = {}
        self.statuses: dict[str, str] = {}
        self.yahoo_seen: dict[str, datetime] = {}
        self.recovery_retry: dict[str, tuple[int, float]] = {}

    @property
    def ready(self) -> bool:
        return self.loaded and (not self.recovering or monotonic() - self.started >= rules()["watcher"]["catch_up_max_seconds"])

    def health(self) -> dict[str, str | int | float | None]:
        pending = sum(map(len, self.registry.values()))
        result: dict[str, str | int | float | None] = {
            "status": "ok", "watcher": "running" if pending else "idle", "pending": pending,
            "last_tick_age_s": (datetime.now(UTC) - self.last_tick).total_seconds() if self.last_tick else None,
        }
        if self.last_cycle_at is not None:
            result["watcher_heartbeat_age_s"] = round(monotonic() - self.last_cycle_at, 1)
            result["watcher_heartbeat"] = "ok" if self.heartbeat_healthy() else "stale"
        return result

    def heartbeat_healthy(self) -> bool:
        return monotonic() - (self.last_cycle_at if self.last_cycle_at is not None else self.started) <= 90

    def require_ready(self, symbol: str | None = None) -> None:
        if not self.ready or (symbol is not None and any(
            order_id in self.recovering for order_id in self.registry.get(symbol, {})
        )):
            raise TradingError("CATCH_UP_PENDING", 503, retry_after=3)

    def _replace(self, rows: list[DictRow], margins: list[DictRow], user: UUID | None = None) -> None:
        previous = {order_id for group in self.registry.values() for order_id in group}
        if user is None:
            self.registry.clear()
            self.margin.clear()
        else:
            for symbol, group in list(self.registry.items()):
                self.registry[symbol] = {key: row for key, row in group.items() if row["user_id"] != user}
            self.margin.pop(user, None)
        for row in rows:
            self.registry[row["symbol"]][row["order_id"]] = row
        for row in margins:
            self.margin.setdefault(row["user_id"], []).append(row)
        self.warned_on = {user: day for user, day in self.warned_on.items() if user in self.margin}
        self.registry = defaultdict(dict, {symbol: group for symbol, group in self.registry.items() if group})
        current = {order_id for group in self.registry.values() for order_id in group}
        self.recovering.intersection_update(current)
        for removed in previous - current:
            self.checked_at.pop(removed, None)

    async def update(self, user: UUID, result: dict[str, Any] | None = None) -> None:
        async with self.registry_lock:
            self.dirty_users.add(user)
            rows, margins = await run_in_threadpool(load_user, user)
            self._replace(rows, margins, user)
            self.dirty_users.discard(user)
        if result is not None and result["status"] != "pending":
            for queue in self.listeners.get(user, ()):
                offer(queue, {"type": "order", "order": result})

    async def start(self) -> None:
        self.started = monotonic()
        self.task = asyncio.create_task(self.run())
        self.margin_task = asyncio.create_task(self.watch_margin())
        await asyncio.sleep(0)

    async def close(self) -> None:
        tasks = [task for task in (self.task, self.margin_task) if task is not None]
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        await self.market.rates.close()
        await self.market.marks.close()
        await self.market.opening_marks.close()
        await self.market.prices.binance.close_streams()

    async def run(self) -> None:
        delay = rules()["watcher"]["interval_seconds"]
        while True:
            try:
                if not self.loaded:
                    rows, margins = await run_in_threadpool(load_registry)
                    self._replace(rows, margins)
                    self.recovering.update(row["order_id"] for row in rows)
                    self.loaded = True
                    self.last_reconcile = monotonic()
                for user in list(self.dirty_users):
                    await self.update(user)
                await self.cycle(datetime.now(UTC))
                self.last_cycle_at = monotonic()
            except (psycopg.Error, RuntimeError, HTTPException):
                logger.warning("Order watcher could not complete its database cycle")
            await asyncio.sleep(delay)

    async def cycle(self, now: datetime) -> None:
        active = instruments()
        self.market.prices.binance.watch_streams({symbol for symbol in self.registry if active[symbol].asset == "crypto"})
        if not self.registry:
            return
        for symbol in list(self.registry):
            async with self.locks[symbol]:
                group = self.registry.get(symbol, {})
                pending = [group[key] for key in group if key in self.recovering]
                if pending:
                    failures, retry_at = self.recovery_retry.get(symbol, (0, 0.0))
                    if retry_at > monotonic():
                        continue
                    try:
                        async with asyncio.timeout(rules()["watcher"]["catch_up_max_seconds"]):
                            await self.recover(symbol, pending, now)
                    except (FeedUnavailable, TradingError, TimeoutError) as exc:
                        self.statuses[symbol] = "stale"
                        retry = exc.retry_after if isinstance(exc, FeedUnavailable) else (
                            exc.context.get("retry_after") if isinstance(exc, TradingError) else None
                        )
                        backoff = int(retry) if isinstance(retry, int) else min(60, 3 * 2 ** min(5, failures))
                        self.recovery_retry[symbol] = failures + 1, monotonic() + backoff
                        continue
                    self.recovery_retry.pop(symbol, None)
                for row in list(self.registry.get(symbol, {}).values()):
                    if now >= row["expires_at"]:
                        await self._apply(row, now, expire=True)
        opened = [symbol for symbol in sorted(self.registry)
                  if market_session(active[symbol], now).status == "open"
                  and not any(key in self.recovering for key in self.registry.get(symbol, {}))]
        crypto = []
        for symbol in opened:
            if active[symbol].asset == "crypto":
                if self.market.prices.binance.stream_fresh(symbol):
                    crypto.append(symbol)
                else:
                    self._mark_gap(symbol)
        observations: dict[str, Observation] = {}
        if crypto:
            try:
                observations.update(await self.market.prices.binance.book_batch(crypto))
                for symbol in set(crypto) - observations.keys():
                    self._mark_gap(symbol)
            except FeedUnavailable:
                for symbol in crypto:
                    self._mark_gap(symbol)
        if monotonic() - self.last_yahoo >= 6:
            yahoo = [symbol for symbol in opened if active[symbol].source == "yfinance"]
            values = await asyncio.gather(*(self.market.prices.yahoo_observation(active[symbol]) for symbol in yahoo),
                                          return_exceptions=True)
            for symbol, result in zip(yahoo, values, strict=True):
                if isinstance(result, Observation):
                    observations[symbol] = result
                    self.yahoo_seen[symbol] = result.at
                else:
                    previous = self.yahoo_seen.setdefault(symbol, now)
                    if (now - previous).total_seconds() > rules()["stale_feed"]["yfinance_poll_no_response_seconds"]:
                        self._mark_gap(symbol)
            self.last_yahoo = monotonic()

        for symbol, observed in observations.items():
            quote = observed_quote(observed, active[symbol].source)
            max_age = (rules()["pricing"]["crypto_quote_max_age_ms"] if quote.source == "binance"
                       else rules()["pricing"]["equity_cache_refresh_seconds"] * 1000)
            if not 0 <= quote.age_ms <= max_age:
                self._mark_gap(symbol)
                continue
            self.last_tick = observed.at
            self.statuses[symbol] = "live"
            symbol_orders = list(self.registry.get(symbol, {}).values())
            market: ExecutionMarket | None = None
            async with self.locks[symbol]:
                for row in symbol_orders:
                    if row["order_id"] not in self.registry.get(symbol, {}):
                        continue
                    order = OrderInput.model_validate(row["body"])
                    if not self._crossed(order, quote, row["triggered"]):
                        self.checked_at[row["order_id"]] = observed.at
                        continue
                    try:
                        market = market or await self.market.execution(symbol, quote)
                    except TradingError:
                        self._mark_gap(symbol)
                        break
                    match = live_match(order, market, row["triggered"], watcher=True)
                    try:
                        await self._apply(row, quote.ts, market, match, f"live:{quote.ts.isoformat()}",
                                          activate=match is None and order.type == "sl")
                    except TradingError:
                        self._mark_gap(symbol)
                        break
                    if row["order_id"] in self.registry.get(symbol, {}):
                        self.checked_at[row["order_id"]] = observed.at
        if self.registry and monotonic() - self.last_reconcile >= rules()["watcher"]["registry_reconcile_seconds"]:
            checkpoints = [(row["user_id"], key, self.checked_at[key]) for group in self.registry.values()
                           for key, row in group.items() if key in self.checked_at and key not in self.recovering]
            if checkpoints:
                await run_in_threadpool(save_checkpoints, checkpoints, now)
            async with self.registry_lock:
                reconciled, margins = await run_in_threadpool(load_registry)
                known = {key for group in self.registry.values() for key in group}
                self._replace(reconciled, margins)
                self.recovering.update(row["order_id"] for row in reconciled if row["order_id"] not in known)
            self.last_reconcile = monotonic()

    async def watch_margin(self) -> None:
        while True:
            try:
                if self.loaded and self.margin:
                    await self.margin_cycle(datetime.now(UTC))
            except (psycopg.Error, RuntimeError, HTTPException):
                logger.warning("Margin monitor could not finish a cycle")
            await asyncio.sleep(6)

    async def margin_cycle(self, now: datetime) -> None:
        market_hours = instruments()
        local = now.astimezone(IST)
        symbols = {row["symbol"] for rows in self.margin.values() for row in rows}
        eligible = [symbol for symbol in sorted(symbols)
                    if market_session(market_hours[symbol], now).status == "open"
                    and not any(key in self.recovering for key in self.registry.get(symbol, {}))]
        prices = await asyncio.gather(*(self.market.execution(symbol) for symbol in eligible), return_exceptions=True)
        usable = {symbol: market for symbol, market in zip(eligible, prices, strict=True)
                  if isinstance(market, ExecutionMarket)}
        settings = rules()
        for user, cached in list(self.margin.items()):
            marks = {row["symbol"]: usable[row["symbol"]] for row in cached if row["symbol"] in usable}
            if not marks:
                continue
            covered = all(row["symbol"] in marks for row in cached)
            blocked = sum(row["margin_paise"] for row in cached)
            loss = -sum(paise((marks[row["symbol"]].quote.last - row["average_price"]) * row["quantity"]
                              / marks[row["symbol"]].item.quote_per_units)
                        for row in cached if row["symbol"] in marks)
            threshold = loss * 100
            warning = (covered and blocked and threshold >= blocked * settings["risk"]["margin_warn_pct"]
                       and self.warned_on.get(user) != local.date())
            stopout = covered and blocked and threshold >= blocked * settings["risk"]["stop_out_pct"]
            due = any(row["symbol"] in marks and (
                local.date() > row["opened_at"].astimezone(IST).date() or local.time() >= time.fromisoformat(
                    settings["square_off_ist"]["forex" if row["product"] == "forex" else "equity_intraday"]
                )) for row in cached)
            if due or warning or stopout:
                async with AsyncExitStack() as stack:
                    for symbol in sorted(marks):
                        await stack.enter_async_context(self.locks[symbol])
                    actions = await run_in_threadpool(self.trading.manage_margin, user, marks, now)
                    if warning:
                        self.warned_on[user] = local.date()
                    for action in actions:
                        await self.update(user, action)

    def _mark_gap(self, symbol: str) -> None:
        self.recovering.update(self.registry.get(symbol, {}))
        self.statuses[symbol] = "stale"

    @staticmethod
    def _crossed(order: OrderInput, quote: Quote, active: bool) -> bool:
        book = quote.ask if order.side == "buy" else quote.bid
        if order.trigger_price is not None and not active:
            return book >= order.trigger_price if order.side == "buy" else book <= order.trigger_price
        limit = order.limit_price
        return limit is not None and (book <= limit if order.side == "buy" else book >= limit)

    async def _apply(self, row: DictRow, now: datetime, market: ExecutionMarket | None = None,
                     match: Cost | None = None, tick_key: str = "", **options: bool) -> None:
        result = await run_in_threadpool(self.trading.evaluate, row["user_id"], row["order_id"], now,
                                         market, match, tick_key, **options)
        if result is not None:
            before = set(self.registry.get(row["symbol"], {}))
            await self.update(row["user_id"], result)
            if options.get("catch_up") and result["status"] == "filled":
                self.recovering.update(set(self.registry.get(row["symbol"], {})) - before)
        elif options.get("activate"):
            row["triggered"] = True
            row["evaluated_at"] = now

    async def recover(self, symbol: str, rows: list[DictRow], now: datetime) -> None:
        item = instruments()[symbol]
        start = min(max(row["created_at"], row["evaluated_at"] or row["created_at"],
                        self.checked_at.get(row["order_id"], row["created_at"])) for row in rows)
        end = min(now, max(row["expires_at"] for row in rows))
        if end - start >= timedelta(minutes=1):
            bars = await self.market.recovery_bars(item, start, end)
            for bar in sorted(bars, key=lambda bar: bar.time):
                stamp = datetime.fromtimestamp(bar.time, UTC)
                if item.source == "yfinance" and market_session(item, stamp).status != "open":
                    continue
                # Stops precede their OCO target if both cross during one candle.
                candidates = sorted(rows, key=lambda row: (row["created_at"], row["body"]["type"] == "tp"))
                market: ExecutionMarket | None = None
                for row in candidates:
                    key = row["order_id"]
                    checkpoint = max(row["created_at"], row["evaluated_at"] or row["created_at"],
                                     self.checked_at.get(key, row["created_at"]))
                    if key not in self.registry.get(symbol, {}) or stamp < checkpoint or stamp >= row["expires_at"]:
                        continue
                    order = OrderInput.model_validate(row["body"])
                    high_low = Quote(bid=dec(bar.low), ask=dec(bar.high), last=dec(bar.close),
                                     ts=stamp, source=item.source, age_ms=0)
                    # For buys a limit tests the low, while a buy stop tests the high.
                    level = order.trigger_price if not row["triggered"] and order.trigger_price else order.limit_price
                    buying_stop = order.side == "buy" and order.trigger_price is not None and not row["triggered"]
                    selling_stop = order.side == "sell" and order.trigger_price is not None and not row["triggered"]
                    if level is None or ((buying_stop or (order.side == "sell" and not selling_stop))
                                         and high_low.ask < level) or (
                        (selling_stop or (order.side == "buy" and not buying_stop)) and high_low.bid > level
                    ):
                        continue
                    if market is None:
                        market = await self.market.execution(symbol, high_low, historical=True, require_open=False)
                    match, triggered = recovery_match(order, market, bar, row["triggered"])
                    if match is not None or triggered != row["triggered"]:
                        await self._apply(row, stamp, market, match, f"minute:{bar.time}", catch_up=True,
                                          activate=triggered)
                for row in rows:
                    if row["created_at"] <= stamp < row["expires_at"]:
                        self.checked_at[row["order_id"]] = max(
                            self.checked_at.get(row["order_id"], stamp), stamp + timedelta(minutes=1))
        self.recovering.difference_update(row["order_id"] for row in rows)
