"""Provider adapters for market candles and quotes."""

import asyncio
import json
import logging
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal, InvalidOperation
from time import monotonic
from typing import Any

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from websockets.asyncio.client import connect as ws_connect
from websockets.exceptions import WebSocketException

from app.markets import SECONDS, Instrument, Timeframe, config

logger = logging.getLogger(__name__)


class FeedUnavailable(Exception):
    """An upstream response could not provide usable data."""

    def __init__(self, upstream: tuple[str, ...] = (), retry_after: int | None = None) -> None:
        super().__init__("Upstream market data unavailable")
        self.upstream = upstream
        self.retry_after = retry_after


class Candle(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    time: int = Field(ge=0)
    open: float = Field(gt=0, allow_inf_nan=False)
    high: float = Field(gt=0, allow_inf_nan=False)
    low: float = Field(gt=0, allow_inf_nan=False)
    close: float = Field(gt=0, allow_inf_nan=False)
    volume: float = Field(ge=0, allow_inf_nan=False)


def checked_candle(candle: Candle) -> Candle:
    if candle.low > min(candle.open, candle.close) or candle.high < max(candle.open, candle.close):
        raise ValueError("Inconsistent OHLC bar")
    return candle


def positive(value: Any) -> Decimal:
    price = Decimal(str(value))
    if not price.is_finite() or price <= 0:
        raise ValueError("Invalid provider price")
    return price


@dataclass(frozen=True)
class Observation:
    last: Decimal
    low: Decimal
    high: Decimal
    at: datetime
    bid: Decimal
    ask: Decimal


def merge_candles(bars: list[Candle], seconds: int) -> list[Candle]:
    grouped: dict[int, Candle] = {}
    for bar in bars:
        stamp = bar.time // seconds * seconds
        current = grouped.get(stamp)
        grouped[stamp] = Candle(
            time=stamp, open=current.open if current else bar.open,
            high=max(current.high, bar.high) if current else bar.high,
            low=min(current.low, bar.low) if current else bar.low, close=bar.close,
            volume=current.volume + bar.volume if current else bar.volume,
        )
    return list(grouped.values())


class BinanceFeed:
    def __init__(self, client: httpx.AsyncClient) -> None:
        self.client = client
        self.bases: tuple[str, ...] = tuple(config("instruments.yaml")["binance"]["rest"])
        self.preferred: tuple[str, float] | None = None
        self.cooldown_until = 0.0
        self.stream_tasks: dict[str, asyncio.Task[None]] = {}
        self.stream_seen: dict[str, float] = {}
        self.stream_leases: dict[str, float] = {}
        self.watched_streams: set[str] = set()

    def watch_streams(self, symbols: set[str]) -> None:
        self.watched_streams = symbols
        now = monotonic()
        for symbol, task in list(self.stream_tasks.items()):
            if symbol not in symbols and self.stream_leases.get(symbol, 0) <= now:
                task.cancel()
                self.stream_tasks.pop(symbol, None)
                self.stream_seen.pop(symbol, None)
                self.stream_leases.pop(symbol, None)
        for symbol in symbols:
            self._start_stream(symbol)

    def _start_stream(self, symbol: str) -> None:
        if symbol not in self.stream_tasks:
            self.stream_tasks[symbol] = asyncio.create_task(self._stream(symbol))

    def stream_fresh(self, symbol: str) -> bool:
        return monotonic() - self.stream_seen.get(symbol, -float("inf")) <= (
            config("rules.yaml")["stale_feed"]["binance_no_message_seconds"]
        )

    async def ensure_stream(self, symbol: str) -> bool:
        self.stream_leases[symbol] = monotonic() + 10
        self._start_stream(symbol)
        try:
            async with asyncio.timeout(2):
                while not self.stream_fresh(symbol):
                    await asyncio.sleep(0.05)
            return True
        except TimeoutError:
            return False

    async def _stream(self, symbol: str) -> None:
        settings = config("rules.yaml")
        bases: list[str] = settings["binance"]["ws_bases"]
        timeout = settings["stale_feed"]["binance_no_message_seconds"]
        attempt = 0
        while symbol in self.watched_streams or self.stream_leases.get(symbol, 0) > monotonic():
            try:
                url = f"{bases[attempt % len(bases)]}/ws/{symbol.lower()}@kline_1m"
                async with ws_connect(url, open_timeout=4, close_timeout=1, max_size=4096) as socket:
                    while symbol in self.watched_streams or self.stream_leases.get(symbol, 0) > monotonic():
                        async with asyncio.timeout(timeout):
                            data = json.loads(await socket.recv())
                        if data.get("e") == "kline" and data.get("s") == symbol:
                            self.stream_seen[symbol] = monotonic()
                            attempt = 0
            except (WebSocketException, OSError, TimeoutError, ValueError, AttributeError):
                self.stream_seen.pop(symbol, None)
                attempt += 1
                await asyncio.sleep(min(12, 0.5 * 2 ** min(attempt, 5)))
        self.stream_seen.pop(symbol, None)
        self.stream_tasks.pop(symbol, None)
        self.stream_leases.pop(symbol, None)

    async def close_streams(self) -> None:
        tasks = list(self.stream_tasks.values())
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    async def get(self, endpoint: str, params: dict[str, str | int], budget: float) -> Any:
        deadline = monotonic() + budget
        preferred = self.preferred
        bases = (
            (preferred[0], *(base for base in self.bases if base != preferred[0]))
            if preferred and preferred[1] > monotonic() else self.bases
        )
        failures: list[str] = []
        for index, base in enumerate(bases):
            cooldown = self.cooldown_until - monotonic()
            if cooldown > 0:
                raise FeedUnavailable((*failures, "cooldown"), int(cooldown) + 1)
            remaining = deadline - monotonic()
            if remaining <= 0:
                break
            allowance = remaining * 0.6 if index < len(bases) - 1 else remaining
            try:
                async with asyncio.timeout(allowance):
                    result = await self.client.get(f"{base}/api/v3/{endpoint}", params=params,
                                                   headers={"Accept": "application/json"})
                    if result.status_code in {418, 429}:
                        retry = result.headers.get("Retry-After", "")
                        delay = 120 if result.status_code == 418 else 30
                        if retry.isascii() and retry.isdigit() and len(retry) <= 9:
                            delay = max(2, int(retry))
                        now = monotonic()
                        starting = self.cooldown_until <= now
                        self.cooldown_until = max(self.cooldown_until, now + delay)
                        if starting:
                            url = result.request.url
                            retry_at = datetime.now(UTC) + timedelta(seconds=delay)
                            logger.warning(
                                "Binance REST cooldown started host=%s endpoint=%s status=%d "
                                "cooldown_seconds=%d retry_at_utc=%s",
                                url.host, url.path, result.status_code, delay, retry_at.isoformat(),
                            )
                        raise FeedUnavailable((*failures, f"http-{result.status_code}"), delay)
                    result.raise_for_status()
                    payload = result.json()
                self.preferred = (base, monotonic() + 600)
                return payload
            except httpx.HTTPStatusError as exc:
                failures.append(f"http-{exc.response.status_code}")
            except (TimeoutError, httpx.TimeoutException):
                failures.append("timeout")
            except httpx.HTTPError:
                failures.append("transport")
            except ValueError:
                failures.append("invalid-json")
        raise FeedUnavailable(tuple(failures))

    async def quote(self, symbol: str) -> Observation:
        data = await self.get("ticker/bookTicker", {"symbol": symbol}, 2)
        try:
            if data["symbol"] != symbol:
                raise ValueError("Unexpected symbol")
            bid, ask = positive(data["bidPrice"]), positive(data["askPrice"])
            if bid > ask:
                raise ValueError("Crossed order book")
            return Observation((bid + ask) / 2, bid, ask, datetime.now(UTC), bid, ask)
        except (KeyError, TypeError, ValueError, InvalidOperation) as exc:
            raise FeedUnavailable from exc

    async def book_batch(self, symbols: list[str]) -> dict[str, Observation]:
        data = await self.get("ticker/bookTicker", {"symbols": json.dumps(symbols, separators=(",", ":"))}, 2)
        at = datetime.now(UTC)
        result = {}
        try:
            for row in data:
                symbol = row["symbol"]
                bid, ask = positive(row["bidPrice"]), positive(row["askPrice"])
                if symbol in symbols and bid <= ask:
                    result[symbol] = Observation((bid + ask) / 2, bid, ask, at, bid, ask)
        except (KeyError, TypeError, ValueError, InvalidOperation) as exc:
            raise FeedUnavailable from exc
        return result

    async def range_minutes(self, symbol: str, start: datetime, end: datetime) -> list[Candle]:
        cursor = (int(start.timestamp() * 1000) + 59_999) // 60_000 * 60_000
        through = int(end.timestamp() * 1000) - 60_000
        result: list[Candle] = []
        while cursor <= through:
            payload = await self.get("klines", {"symbol": symbol, "interval": "1m", "limit": 1000,
                                                "startTime": cursor, "endTime": through}, 6)
            try:
                bars = [checked_candle(Candle(time=row[0] // 1000, open=row[1], high=row[2],
                                              low=row[3], close=row[4], volume=row[5])) for row in payload]
            except (IndexError, TypeError, ValidationError, ValueError) as exc:
                raise FeedUnavailable(("invalid-candles",)) from exc
            if not bars or bars[0].time * 1000 != cursor:
                raise FeedUnavailable(("missing-candles",))
            for bar in bars:
                if result and bar.time != result[-1].time + 60:
                    raise FeedUnavailable(("missing-candles",))
                result.append(bar)
            cursor = bars[-1].time * 1000 + 60_000
        return result

    async def candles(self, symbol: str, timeframe: Timeframe, limit: int, days: int | None) -> list[Candle]:
        payload = await self.get("klines", {"symbol": symbol, "interval": timeframe.lower(), "limit": limit}, 6)
        try:
            cutoff = datetime.now(UTC).timestamp() - days * 86400 if days is not None else 0
            return [checked_candle(Candle(time=row[0] // 1000, open=row[1], high=row[2], low=row[3],
                                          close=row[4], volume=row[5])) for row in payload if row[0] // 1000 >= cutoff]
        except (IndexError, TypeError, ValidationError, ValueError) as exc:
            raise FeedUnavailable(("invalid-candles",)) from exc

    async def metadata(self, symbol: str) -> dict[str, Any]:
        payload = await self.get("exchangeInfo", {"symbol": symbol}, 6)
        try:
            item = payload["symbols"][0]
            if item["symbol"] != symbol or item["quoteAsset"] != "USDT":
                raise ValueError("Unexpected market")
            filters = {entry["filterType"]: entry for entry in item["filters"]}
            return {
                "tradable": item["status"] == "TRADING" and item["isSpotTradingAllowed"],
                "tick_size": positive(filters["PRICE_FILTER"]["tickSize"]),
                "lot": positive(filters["LOT_SIZE"]["stepSize"]),
                "min_order_value": positive((filters.get("NOTIONAL") or filters["MIN_NOTIONAL"])["minNotional"]),
            }
        except (KeyError, IndexError, TypeError, ValueError, InvalidOperation) as exc:
            raise FeedUnavailable from exc


class YahooFeed:
    def __init__(self) -> None:
        self.pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="yahoo")

    async def quote(self, item: Instrument) -> Observation:
        return await asyncio.get_running_loop().run_in_executor(self.pool, self._quote, item)

    @staticmethod
    def _quote(item: Instrument) -> Observation:
        import yfinance as yf  # type: ignore[import-untyped]

        try:
            info = yf.Ticker(item.symbol).fast_info
            last = positive(info.last_price) * item.quote_multiplier
            try:
                low = min(last, positive(info.day_low) * item.quote_multiplier)
                high = max(last, positive(info.day_high) * item.quote_multiplier)
            except (TypeError, ValueError, InvalidOperation, AttributeError):
                low = high = last
            # Yahoo fast_info exposes a last price, not a firm executable spread.
            return Observation(last, low, high, datetime.now(UTC), last, last)
        except Exception as exc:
            raise FeedUnavailable from exc

    async def history(self, item: Instrument, timeframe: Timeframe, start: datetime, end: datetime) -> list[Candle]:
        return await asyncio.get_running_loop().run_in_executor(self.pool, self._history, item, timeframe, start, end)

    @staticmethod
    def _history(item: Instrument, timeframe: Timeframe, start: datetime, end: datetime) -> list[Candle]:
        import yfinance as yf  # type: ignore[import-untyped]

        interval = {"3m": "1m", "1h": "60m"}.get(timeframe, timeframe.lower())
        try:
            frame = yf.Ticker(item.symbol).history(start=start, end=end, interval=interval,
                                                   auto_adjust=False, actions=False, timeout=6, raise_errors=True)
            result: dict[int, Candle] = {}
            for stamp, row in frame.iterrows():
                try:
                    timestamp = (int(datetime.combine(stamp.date(), datetime.min.time(), UTC).timestamp())
                                 if timeframe == "1D" else int(stamp.timestamp()))
                    prices = [positive(row[key]) * item.quote_multiplier for key in ("Open", "High", "Low", "Close")]
                    result[timestamp] = checked_candle(Candle(
                        time=timestamp, open=float(prices[0]), high=float(prices[1]), low=float(prices[2]),
                        close=float(prices[3]), volume=float(row["Volume"]) if row["Volume"] == row["Volume"] else 0,
                    ))
                except (TypeError, ValueError, InvalidOperation):
                    continue
            bars = [result[stamp] for stamp in sorted(result) if stamp <= int(end.timestamp())]
            return merge_candles(bars, SECONDS["3m"]) if timeframe == "3m" else bars
        except Exception as exc:
            raise FeedUnavailable from exc


def history_window(timeframe: Timeframe, limit: int, days: int | None) -> tuple[int, int | None]:
    cap: int | None = config("instruments.yaml")["history_days"][timeframe]
    # Allow for non-trading days while keeping the default lookback small.
    desired = days or (max(8, limit * 2) if timeframe == "1D" else max(5, limit * SECONDS[timeframe] // 14400 + 4))
    return min(desired, cap) if cap is not None else desired, cap
