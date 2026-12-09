"""Instrument allowlist, quotation units and the simulated session calendar."""

import os
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal
from zoneinfo import ZoneInfo

import yaml
from pydantic import BaseModel, ConfigDict, Field

Timeframe = Literal["1m", "3m", "5m", "15m", "30m", "1h", "1D"]
Asset = Literal["equity", "etf", "index", "forex", "crypto"]
SECONDS: dict[Timeframe, int] = {"1m": 60, "3m": 180, "5m": 300, "15m": 900, "30m": 1800, "1h": 3600, "1D": 86400}
IST = ZoneInfo("Asia/Kolkata")


class Instrument(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    symbol: str
    name: str
    asset: Asset
    source: Literal["yfinance", "binance"] = "yfinance"
    currency: Literal["INR", "USDT", "points"] = "INR"
    tick_size: Decimal | None = Field(default=None, gt=0)
    lot: Decimal | None = Field(default=None, gt=0)
    quote_per_units: int = Field(default=1, gt=0)
    quote_multiplier: int = Field(default=1, gt=0)
    tradable: bool = True


class MarketSession(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    status: Literal["open", "closed", "unknown"]
    next_open: datetime | None = None


@lru_cache(maxsize=4)
def config(name: str) -> dict[Any, Any]:
    bundle = os.getenv("MARKET_CONFIG_BUNDLE")
    if bundle:
        result = yaml.safe_load(Path(bundle).read_text(encoding="utf-8"))[name]
    else:
        root = Path(__file__).resolve().parents[3] / "config"
        result = yaml.safe_load((root / name).read_text(encoding="utf-8"))
    if not isinstance(result, dict):
        raise TypeError(f"Invalid market config: {name}")
    return result


@lru_cache(maxsize=1)
def instruments() -> dict[str, Instrument]:
    data = config("instruments.yaml")
    items: list[Instrument] = []
    for group in data["equities"].values():
        items.extend(Instrument(symbol=f"{ticker}.NS", name=ticker, asset="equity", lot=Decimal(1)) for ticker in group)
    items.extend(
        Instrument(symbol=symbol, asset="etf", lot=Decimal(1), tradable=entry["tick_size"] is not None, **entry)
        for symbol, entry in data["etfs"].items()
    )
    items.extend(Instrument(symbol=symbol, name=name, asset="index", currency="points", tradable=False)
                 for symbol, name in data["indices"].items())
    items.extend(Instrument(symbol=symbol, asset="forex", **entry) for symbol, entry in data["forex"].items())
    items.extend(Instrument(symbol=symbol, name=name, asset="crypto", source="binance", currency="USDT")
                 for symbol, name in data["crypto"].items())
    result = {item.symbol: item for item in items}
    if len(result) != len(items) or len(data["crypto"]) > 20:
        raise ValueError("Duplicate instrument or crypto catalogue exceeds its limit")
    return result


def equity_tick(reference_close: Decimal) -> Decimal:
    if not reference_close.is_finite() or reference_close <= 0:
        raise ValueError("Reference close must be positive and finite")
    for row in config("tick_sizes.yaml")["equity"]:
        upper = Decimal(row["upper"]) if row["upper"] is not None else None
        if upper is None or reference_close < upper or (reference_close == upper and row.get("inclusive", True)):
            return Decimal(row["tick"])
    raise ValueError("Equity tick table does not cover the reference close")


@lru_cache(maxsize=12)
def holidays(year: int, forex: bool) -> frozenset[date] | None:
    year_config = config("holidays.yaml").get(year)
    if year_config is None:
        return None
    dates = year_config["forex" if forex else "equity"]
    return frozenset(date.fromisoformat(item) for group in dates for item in (group if isinstance(group, list) else [group]))


def equity_reference_window(now: datetime) -> tuple[datetime, datetime] | None:
    """Roll the tick reference on the first regular trading day of the month."""
    local = now.astimezone(IST)
    start_of_month = local.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    days_off = holidays(local.year, False)
    if days_off is None:
        return None
    trading_day = start_of_month.date()
    while trading_day.weekday() >= 5 or trading_day in days_off:
        trading_day += timedelta(days=1)
    end = start_of_month if local.date() >= trading_day else (start_of_month - timedelta(days=1)).replace(day=1)
    return (end - timedelta(days=1)).replace(day=1), end


def market_session(item: Instrument, now: datetime) -> MarketSession:
    if item.asset == "crypto":
        return MarketSession(status="open")
    local = now.astimezone(IST)
    forex = item.asset == "forex"
    start, end = (time(9), time(17)) if forex else (time(9, 15), time(15, 30))
    for offset in range(14):
        day = local.date() + timedelta(days=offset)
        days_off = holidays(day.year, forex)
        if days_off is None:
            return MarketSession(status="unknown" if offset == 0 else "closed")
        if day.weekday() >= 5 or day in days_off:
            continue
        opens = datetime.combine(day, start, IST)
        if local < opens:
            return MarketSession(status="closed", next_open=opens)
        if offset == 0 and local < datetime.combine(day, end, IST):
            return MarketSession(status="open")
    return MarketSession(status="closed")
