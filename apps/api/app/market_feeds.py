"""Provider adapters for market candles and quotes."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from time import monotonic
from typing import Any

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.markets import SECONDS, Instrument, Timeframe, config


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
                        delay = max(2, int(retry)) if retry.isdigit() and len(retry) <= 9 else (
                            120 if result.status_code == 418 else 30
                        )
                        self.cooldown_until = max(self.cooldown_until, monotonic() + delay)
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
