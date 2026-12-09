"""Order inputs and deterministic execution calculations from RULE.md."""

from dataclasses import dataclass
from datetime import datetime
from decimal import ROUND_CEILING, ROUND_FLOOR, ROUND_HALF_UP, Decimal
from typing import Annotated, Any, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.markets import Instrument, config
from app.pricing import Quote

Product = Literal["delivery", "intraday", "forex", "crypto"]
Side = Literal["buy", "sell"]
Amount = Annotated[Decimal, Field(gt=0, max_digits=20, decimal_places=10)]


class OrderInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    symbol: str = Field(min_length=1, max_length=24)
    product: Product
    side: Side
    quantity: Amount
    type: Literal["market", "limit", "sl", "sl_m", "tp"] = "market"
    limit_price: Amount | None = None
    trigger_price: Amount | None = None
    stop_loss: Amount | None = None
    take_profit: Amount | None = None
    validity: Literal["DAY", "GTC"] | None = None
    risk_ack: bool = False
    no_stop_ack: bool = False

    @field_validator("quantity", mode="before")
    @classmethod
    def quantity_format(cls, value: object) -> object:
        if isinstance(value, str) and "e" in value.lower():
            raise ValueError("Use a decimal quantity without exponent notation")
        return value

    @model_validator(mode="after")
    def required_prices(self) -> Self:
        if (self.limit_price is not None) != (self.type in {"limit", "sl", "tp"}):
            raise ValueError("This order type has different limit price requirements")
        if (self.trigger_price is not None) != (self.type in {"sl", "sl_m"}):
            raise ValueError("This order type has different trigger price requirements")
        if self.take_profit is not None and self.stop_loss is None:
            raise ValueError("A bracket target requires a stop loss")
        return self


class TradingError(Exception):
    def __init__(self, code: str, status: int = 422, **context: object) -> None:
        super().__init__(code)
        self.code = code
        self.status = status
        self.context = context


def rules() -> dict[str, Any]:
    return config("rules.yaml")


def dec(value: object) -> Decimal:
    return Decimal(str(value))


def paise(rupees: Decimal) -> int:
    return int((rupees * 100).to_integral_value(rounding=ROUND_HALF_UP))


def rounded_paise(value: Decimal) -> int:
    return int(value.to_integral_value(rounding=ROUND_HALF_UP))


def leverage(product: Product) -> int:
    return int(rules()["leverage"]["equity_intraday" if product == "intraday" else product])


class Fee(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    name: str
    paise: int
    provenance: Literal["official", "simulated"]


def charges(product: Product, side: Side, turnover: int, *, exact_crypto: Decimal | None = None) -> list[Fee]:
    fees = rules()["fees"]
    if product == "crypto":
        amount = exact_crypto if exact_crypto is not None else Decimal(turnover)
        return [Fee(name="Trading fee", paise=rounded_paise(amount * dec(fees["crypto"]["fee_pct"]) / 100),
                    provenance="simulated")]
    rates = fees[f"equity_{product}" if product in {"delivery", "intraday"} else product]

    def percent(rate: str) -> int:
        return rounded_paise(turnover * dec(rates.get(rate, 0)) / 100)

    brokerage = min(paise(dec(rates.get("brokerage_flat", 0))), percent("brokerage_pct_cap"))
    exchange = percent("exch_pct")
    sebi = rounded_paise(turnover * dec(rates["sebi_per_crore"]) / 10_000_000)
    gst = rounded_paise((brokerage + exchange + sebi) * dec(rates["gst_pct"]) / 100)
    lines = [
        Fee(name="Brokerage", paise=brokerage, provenance="simulated"),
        Fee(name="Exchange", paise=exchange, provenance="official"),
        Fee(name="SEBI", paise=sebi, provenance="official"),
        Fee(name="GST", paise=gst, provenance="official"),
        Fee(name="STT", paise=percent(f"stt_{side}_pct"), provenance="official"),
        Fee(name="Stamp duty", paise=percent("stamp_buy_pct") if side == "buy" else 0, provenance="official"),
    ]
    return lines


@dataclass(frozen=True)
class ExecutionMarket:
    item: Instrument
    quote: Quote
    tick: Decimal
    step: Decimal
    min_notional: Decimal = Decimal(0)
    fx_rate: Decimal | None = None
    fx_at: datetime | None = None

    def inr(self, price: Decimal, quantity: Decimal, side: Side | None = None) -> Decimal:
        value = price * quantity / self.item.quote_per_units
        if self.fx_rate is None:
            return value
        markup = dec(rules()["fx"]["markup_bps"]) / 10_000
        adjustment = {"buy": markup, "sell": -markup}.get(side or "", Decimal(0))
        return value * self.fx_rate * (1 + adjustment)


@dataclass(frozen=True)
class Cost:
    price: Decimal
    reference: Decimal
    turnover: int
    fees: list[Fee]
    spread_bps: Decimal
    slippage_bps: Decimal

    @property
    def total_fees(self) -> int:
        return sum(line.paise for line in self.fees)


def round_price(price: Decimal, tick: Decimal, side: Side) -> Decimal:
    direction = ROUND_CEILING if side == "buy" else ROUND_FLOOR
    return max(tick, (price / tick).to_integral_value(rounding=direction) * tick).quantize(tick)


def cost(order: OrderInput, market: ExecutionMarket, *, base: Decimal | None = None,
         market_fill: bool = True, spread: bool = True, limit: Decimal | None = None) -> Cost:
    direction = 1 if order.side == "buy" else -1
    book_price = market.quote.ask if order.side == "buy" else market.quote.bid
    reference = base if base is not None else book_price
    spread_bps = dec(rules()["spread_bps"].get(market.item.asset, 0)) if spread and market_fill else Decimal(0)
    slippage = Decimal(0)
    if market_fill and reference != limit:
        notional = market.inr(reference, order.quantity, order.side)
        tier = next(bps for limit, bps in rules()["slippage_bps_tiers"] if limit is None or notional <= dec(limit))
        slippage = dec(min(tier, rules()["slippage_max_bps"]))
    adjusted = reference * (1 + direction * (spread_bps / 2 + slippage) / 10_000)
    if limit is not None:
        adjusted = min(adjusted, limit) if order.side == "buy" else max(adjusted, limit)
    price = round_price(adjusted, market.tick, order.side)
    inr = market.inr(price, order.quantity, order.side)
    turnover = paise(inr)
    return Cost(price, reference, turnover, charges(order.product, order.side, turnover, exact_crypto=inr * 100),
                spread_bps, slippage)


def validate_prices(order: OrderInput, market: ExecutionMarket, *, check_minimum: bool = True) -> None:
    if order.quantity % market.step:
        raise TradingError("QTY_STEP", step=str(market.step))
    for level in (order.limit_price, order.trigger_price, order.stop_loss, order.take_profit):
        if level is not None and level % market.tick:
            raise TradingError("INVALID_TICK", tick=str(market.tick))
    last = market.quote.last
    if market.item.asset in {"equity", "etf"}:
        band = dec(rules()["price_band_pct"]) / 100
        if any(abs(level / last - 1) > band for level in (order.limit_price, order.trigger_price, order.stop_loss)
               if level is not None):
            raise TradingError("PRICE_BAND")
    if order.trigger_price is not None and not (
        order.trigger_price > last if order.side == "buy" else order.trigger_price < last
    ):
        raise TradingError("INVALID_TRIGGER")
    if order.limit_price is not None and order.trigger_price is not None and (
        order.limit_price < order.trigger_price if order.side == "buy" else order.limit_price > order.trigger_price
    ):
        raise TradingError("INVALID_TRIGGER")
    reference = order.limit_price or order.trigger_price or last
    if order.stop_loss is not None and not (order.stop_loss < reference if order.side == "buy"
                                            else order.stop_loss > reference):
        raise TradingError("INVALID_TRIGGER")
    if order.take_profit is not None and not (order.take_profit > reference if order.side == "buy"
                                              else order.take_profit < reference):
        raise TradingError("INVALID_TRIGGER")
    if check_minimum and reference * order.quantity < market.min_notional:
        raise TradingError("MIN_NOTIONAL")


def reserve_cost(order: OrderInput, market: ExecutionMarket) -> Cost:
    if order.limit_price is not None:
        return cost(order, market, base=order.limit_price, market_fill=False)
    if order.trigger_price is not None:
        buffer = dec(rules()["sl_m_gap_buffer_pct"]) / 100 if order.side == "buy" else Decimal(0)
        return cost(order, market, base=order.trigger_price * (1 + buffer), market_fill=False)
    return cost(order, market)
