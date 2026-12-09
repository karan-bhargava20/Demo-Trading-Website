"""Server-side prices and dated conversion rates for the live trading engine."""

import asyncio
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal

from app.market_feeds import Candle, FeedUnavailable
from app.markets import IST, Instrument, instruments, market_session
from app.pricing import CoalescingCache, PriceService, PriceUnavailable, Quote
from app.trading_rules import ExecutionMarket, TradingError, dec, rules


class TradingMarket:
    def __init__(self, prices: PriceService) -> None:
        self.prices = prices
        self.rates: CoalescingCache[str, tuple[Decimal, datetime]] = CoalescingCache(4)
        self.marks: CoalescingCache[str, ExecutionMarket] = CoalescingCache()
        self.opening_marks: CoalescingCache[tuple[str, date], Decimal] = CoalescingCache()

    async def conversion(self, at: datetime | None = None) -> tuple[Decimal, datetime]:
        settings = rules()["fx"]
        now = at or datetime.now(UTC)
        item = instruments()[settings["symbol"]]

        async def load() -> tuple[Decimal, datetime]:
            bars = await self.prices.yahoo.history(item, "1m", now - timedelta(days=6),
                                                  min(now + timedelta(minutes=1), datetime.now(UTC)))
            usable = [bar for bar in bars if bar.time <= now.timestamp()]
            if not usable:
                raise FeedUnavailable
            latest = max(usable, key=lambda bar: bar.time)
            return dec(latest.close), datetime.fromtimestamp(latest.time, UTC)

        try:
            async with asyncio.timeout(7):
                key = str(int(at.timestamp()) // 60) if at is not None else "live"
                rate, stamp = await self.rates.get(key, settings["cache_seconds"], load)
            if not timedelta(0) <= now - stamp <= timedelta(days=settings["max_age_days"]):
                raise FeedUnavailable
            return rate, stamp
        except (FeedUnavailable, TimeoutError) as exc:
            raise TradingError("FX_UNAVAILABLE", 503) from exc

    async def execution(self, symbol: str, quote: Quote | None = None, *, historical: bool = False,
                        require_open: bool = True) -> ExecutionMarket:
        item = instruments().get(symbol)
        if item is None or not item.tradable:
            raise TradingError("SYMBOL_NOT_TRADABLE")
        session = market_session(item, datetime.now(UTC))
        if require_open and session.status != "open":
            raise TradingError("MARKET_CLOSED", next_open=session.next_open)

        try:
            if item.asset == "crypto":
                rate_at = quote.ts if historical and quote else None
                metadata, conversion = await asyncio.gather(self.prices.metadata(item), self.conversion(rate_at))
                rate, stamp = conversion
                if not historical and require_open:
                    streaming, observed = await asyncio.gather(
                        self.prices.binance.ensure_stream(symbol),
                        self.prices.get_execution_quote(symbol) if quote is None else asyncio.sleep(0, result=quote),
                    )
                    if not streaming:
                        raise TradingError("STALE_FEED", 503)
                    if quote is None and datetime.now(UTC) - observed.ts > timedelta(seconds=1):
                        observed = await self.prices.get_execution_quote(symbol)
                else:
                    observed = quote if quote is not None else await self.prices.get_execution_quote(symbol)
            else:
                rate = stamp = None
                metadata = await self.prices.metadata(item)
                observed = quote if quote is not None else await self.prices.get_execution_quote(symbol)
            if metadata.get("tradable") is not True:
                raise TradingError("SYMBOL_NOT_TRADABLE")
            tick, step = dec(metadata["tick_size"]), dec(metadata["lot"])
            minimum = dec(metadata.get("min_order_value", 0))
        except (PriceUnavailable, FeedUnavailable, TimeoutError) as exc:
            upstream = exc if isinstance(exc, FeedUnavailable) else exc.__cause__
            retry = upstream.retry_after if isinstance(upstream, FeedUnavailable) else None
            raise TradingError("PRICE_UNAVAILABLE", 503, retry_after=retry) from exc
        age = int((datetime.now(UTC) - observed.ts).total_seconds() * 1000)
        max_age = rules()["pricing"]["crypto_quote_max_age_ms"] if item.asset == "crypto" else (
            rules()["pricing"]["equity_cache_refresh_seconds"] * 1000
        )
        if not historical and not 0 <= age <= max_age:
            raise TradingError("PRICE_UNAVAILABLE", 503)
        return ExecutionMarket(item, observed.model_copy(update={"age_ms": 0 if historical else age}),
                               tick, step, minimum, rate, stamp)

    async def mark(self, symbol: str) -> ExecutionMarket:
        return await self.marks.get(symbol, 10, lambda: self.execution(symbol, require_open=False))

    async def opening_mark(self, symbol: str, day: date) -> Decimal:
        boundary = datetime.combine(day, time(0), IST)
        item = instruments()[symbol]

        async def load() -> Decimal:
            if item.asset == "crypto":
                bars, conversion = await asyncio.gather(
                    self.prices.binance.range_minutes(symbol, boundary - timedelta(minutes=1), boundary),
                    self.conversion(boundary),
                )
                if not bars:
                    raise FeedUnavailable
                return dec(bars[-1].close) * conversion[0]
            bars = await self.prices.yahoo.history(item, "1D", boundary - timedelta(days=10), boundary)
            prior = [bar for bar in bars if datetime.fromtimestamp(bar.time, UTC).date() < day]
            if not prior:
                raise FeedUnavailable
            return dec(prior[-1].close) / item.quote_per_units

        return await self.opening_marks.get((symbol, day), 86400, load)

    async def recovery_bars(self, item: Instrument, start: datetime, end: datetime) -> list[Candle]:
        if item.asset == "crypto":
            return await self.prices.binance.range_minutes(item.symbol, start, end)
        # A minute that began before the order was created can contain a pre-order cross.
        return await self.prices.yahoo.history(item, "1m", start, end)
