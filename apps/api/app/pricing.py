"""Cached display feeds and the server-owned execution quotation boundary."""

import asyncio
from collections import OrderedDict
from collections.abc import Awaitable, Callable, Hashable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from math import ceil
from time import monotonic
from typing import Any, Generic, Literal, TypeVar

from pydantic import BaseModel, ConfigDict, Field

from app.market_feeds import (
    BinanceFeed,
    Candle,
    FeedUnavailable,
    Observation,
    YahooFeed,
    history_window,
)
from app.markets import (
    IST,
    Instrument,
    Timeframe,
    equity_reference_window,
    equity_tick,
    instruments,
)

Key = TypeVar("Key", bound=Hashable)
Value = TypeVar("Value")


@dataclass(frozen=True)
class _CachedFailure:
    count: int
    backoff_until: float
    upstream: tuple[str, ...]
    retry_until: float | None


class CoalescingCache(Generic[Key, Value]):
    def __init__(self, size: int = 128) -> None:
        self.size = size
        self.entries: OrderedDict[Key, tuple[float, Value]] = OrderedDict()
        self.pending: dict[Key, asyncio.Task[Value]] = {}
        self.failures: OrderedDict[Key, _CachedFailure] = OrderedDict()

    async def get(self, key: Key, ttl: float, loader: Callable[[], Awaitable[Value]]) -> Value:
        now = monotonic()
        entry = self.entries.get(key)
        if entry is not None and entry[0] > now:
            self.entries.move_to_end(key)
            return entry[1]
        failure = self.failures.get(key)
        if failure is not None and failure.backoff_until > now:
            retry_after = ceil(failure.retry_until - now) if failure.retry_until is not None else 0
            raise FeedUnavailable(failure.upstream, retry_after if retry_after > 0 else None)
        task = self.pending.get(key)
        if task is None:
            if len(self.pending) >= min(32, self.size):
                raise FeedUnavailable
            task = asyncio.create_task(self._load(key, ttl, loader))
            self.pending[key] = task
            task.add_done_callback(self._observe)
        return await asyncio.shield(task)

    @staticmethod
    def _observe(task: asyncio.Task[Value]) -> None:
        if not task.cancelled():
            task.exception()

    async def _load(self, key: Key, ttl: float, loader: Callable[[], Awaitable[Value]]) -> Value:
        try:
            value = await loader()
            self.entries[key] = monotonic() + ttl, value
            self.entries.move_to_end(key)
            self.failures.pop(key, None)
            if len(self.entries) > self.size:
                self.entries.popitem(last=False)
            return value
        except FeedUnavailable as exc:
            previous = self.failures.get(key)
            count = previous.count + 1 if previous is not None else 1
            now = monotonic()
            self.failures[key] = _CachedFailure(
                count=count,
                backoff_until=now + min(60, 2 ** min(count, 6)),
                upstream=exc.upstream,
                retry_until=now + exc.retry_after if exc.retry_after is not None else None,
            )
            self.failures.move_to_end(key)
            if len(self.failures) > self.size:
                self.failures.popitem(last=False)
            raise
        finally:
            self.pending.pop(key, None)

    async def close(self) -> None:
        tasks = list(self.pending.values())
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)


class PriceUnavailable(Exception):
    """The server could not obtain a fresh quote."""

    def __init__(self) -> None:
        super().__init__("PRICE_UNAVAILABLE")


class MarketOrder(BaseModel):
    """Shared pricing input for the Phase 1C market-order service."""

    model_config = ConfigDict(extra="forbid")
    symbol: str = Field(min_length=1, max_length=24)
    side: Literal["buy", "sell"]
    quantity: Decimal = Field(gt=0, max_digits=20, decimal_places=10)
    type: Literal["market"] = "market"


class Quote(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    bid: Decimal
    ask: Decimal
    last: Decimal
    ts: datetime
    source: Literal["binance", "yfinance"]
    age_ms: int


class CandleHistory(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    symbol: str
    timeframe: Timeframe
    candles: list[Candle]
    approximate_limit_days: int | None
    history_limited: bool
    possible_split: bool = False


class PriceService:
    def __init__(self, binance: BinanceFeed, yahoo: YahooFeed) -> None:
        self.binance = binance
        self.yahoo = yahoo
        self.quotes: CoalescingCache[str, Observation] = CoalescingCache()
        self.histories: CoalescingCache[tuple[str, Timeframe, int, int | None], list[Candle]] = CoalescingCache()
        self.reference_closes: CoalescingCache[tuple[str, int, int], Decimal] = CoalescingCache()
        self.exchange_info: CoalescingCache[str, dict[str, Any]] = CoalescingCache(20)

    async def close(self) -> None:
        await asyncio.gather(self.quotes.close(), self.histories.close(), self.reference_closes.close(), self.exchange_info.close())

    async def yahoo_observation(self, item: Instrument) -> Observation:
        async with asyncio.timeout(7):
            return await self.quotes.get(item.symbol, 5, lambda: self.yahoo.quote(item))

    async def get_execution_quote(self, symbol: str) -> Quote:
        item = instruments().get(symbol)
        if item is None or not item.tradable:
            raise ValueError("SYMBOL_NOT_TRADABLE")
        try:
            if item.source == "binance":
                async with asyncio.timeout(2):
                    observation = await self.binance.quote(item.symbol)
                max_age = 2000
            else:
                observation = await self.yahoo_observation(item)
                max_age = 5000
            age_ms = int((datetime.now(UTC) - observation.at).total_seconds() * 1000)
            if age_ms < 0 or age_ms > max_age:
                raise PriceUnavailable
            return Quote(bid=observation.bid, ask=observation.ask, last=observation.last,
                         ts=observation.at, source=item.source, age_ms=age_ms)
        except (FeedUnavailable, TimeoutError) as exc:
            raise PriceUnavailable from exc

    async def candles(self, item: Instrument, timeframe: Timeframe, limit: int, days: int | None) -> CandleHistory:
        window, cap = history_window(timeframe, limit, days)

        async def load() -> list[Candle]:
            now = datetime.now(UTC)
            if item.source == "binance":
                data = await self.binance.candles(item.symbol, timeframe, limit, days)
            else:
                data = await self.yahoo.history(item, timeframe, now - timedelta(days=window), now)
            return sorted({bar.time: bar for bar in data if bar.time <= now.timestamp()}.values(),
                          key=lambda bar: bar.time)[-limit:]

        async with asyncio.timeout(10):
            candles = await self.histories.get((item.symbol, timeframe, limit, days if item.source == "binance" else window),
                                              12 if timeframe in {"1m", "3m"} else 30, load)
        gap = False
        if item.asset in {"equity", "etf"} and len(candles) > 1:
            before, after = candles[-2:]
            a = datetime.fromtimestamp(before.time, IST).date()
            b = datetime.fromtimestamp(after.time, IST).date()
            gap = a != b and abs(after.open / before.close - 1) > 0.4
        return CandleHistory(symbol=item.symbol, timeframe=timeframe, candles=candles,
                             approximate_limit_days=cap if item.source == "yfinance" else None,
                             history_limited=item.source == "yfinance" and cap is not None and days is not None and days > cap,
                             possible_split=gap)

    async def metadata(self, item: Instrument) -> dict[str, Any]:
        result = item.model_dump(mode="json")
        if item.asset == "equity":
            window = equity_reference_window(datetime.now(IST))
            if window is None:
                raise FeedUnavailable
            start, end = window

            async def lookup() -> Decimal:
                bars = await self.yahoo.history(item, "1D", start, end)
                prior = [bar for bar in bars if start.date() <= datetime.fromtimestamp(bar.time, UTC).date() < end.date()]
                if not prior:
                    raise FeedUnavailable
                return Decimal(str(prior[-1].close))

            async with asyncio.timeout(8):
                close = await self.reference_closes.get((item.symbol, start.year, start.month), 40 * 86400, lookup)
            result.update(reference_close=str(close), tick_size=str(equity_tick(close)))
        elif item.asset == "crypto":
            result.update({key: str(value) if isinstance(value, Decimal) else value for key, value in
                           (await self.exchange_info.get(item.symbol, 86400, lambda: self.binance.metadata(item.symbol))).items()})
        return result


async def resolve_market_order_price(order: MarketOrder, prices: PriceService) -> Decimal:
    quote = await prices.get_execution_quote(order.symbol)
    return quote.ask if order.side == "buy" else quote.bid
