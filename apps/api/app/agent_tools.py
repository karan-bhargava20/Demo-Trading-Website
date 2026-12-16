"""Allow-listed tool arguments and server-side agent actions."""

from dataclasses import dataclass
from math import isclose, sqrt
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import Request
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from starlette.concurrency import run_in_threadpool

from app.agent_store import create_proposal
from app.market_feeds import FeedUnavailable
from app.markets import Instrument, Timeframe, instruments
from app.pricing import PriceUnavailable
from app.trading_api import SizedPreview, place, portfolio
from app.trading_rules import OrderInput, TradingError

CHART_TYPE = Literal[
    "candles", "line", "bars", "hollow", "markers", "area", "baseline", "heikin_ashi", "renko", "line_break",
    "kagi", "point_figure", "volume_candles", "columns", "high_low", "step", "hlc_area", "range",
]
GLOSSARY = {
    "limit order": "An order that can execute at its limit price or better when the order conditions are met.",
    "stop loss": "A trigger for an exit if price reaches a level. A triggered order can execute at a different price.",
    "slippage": "The difference between an expected execution price and the actual execution price.",
    "margin": "Funds held to cover an open leveraged position.",
    "leverage": "Market exposure relative to the amount of capital supporting it.",
    "drawdown": "The decline from an earlier peak in account or strategy value.",
    "sharpe": "Excess return above the risk-free rate divided by return volatility.",
    "volatility": "The size of variations in returns, commonly measured by their standard deviation.",
    "trade journal": "Review a closed paper trade and record a note or mistake tag from the Trade journal panel.",
    "replay": "Use Replay to advance a historical candle window and practise on its separate paper wallet.",
    "analytics": "Use Analytics to review win rate, average outcomes, expectancy, drawdown and journal mistakes.",
}


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Symbol(Input):
    symbol: str = Field(min_length=1, max_length=24)


class Period(Input):
    timeframe: Timeframe


class ChartKind(Input):
    chart_type: CHART_TYPE


class Indicator(Input):
    indicator: Literal["EMA", "SMA", "RSI", "Volume"]


class ChartSummary(Symbol, Period):
    pass


class Term(Input):
    term: str = Field(min_length=1, max_length=48)


Rate = Annotated[float, Field(allow_inf_nan=False, ge=-1, le=10)]


class PortfolioStats(Input):
    weights: list[Annotated[Rate, Field(ge=0, le=1)]] = Field(min_length=1, max_length=12)
    returns: list[Rate] = Field(min_length=1, max_length=12)
    volatilities: list[Annotated[Rate, Field(ge=0)]] = Field(min_length=1, max_length=12)
    correlations: list[Annotated[Rate, Field(le=1)]] = Field(min_length=1, max_length=144)
    risk_free: Rate = 0.065


def portfolio_stats(data: PortfolioStats) -> dict[str, float | None]:
    n = len(data.weights)
    if (len(data.returns) != n or len(data.volatilities) != n or len(data.correlations) != n * n
            or not isclose(sum(data.weights), 1, abs_tol=1e-6)):
        raise ValueError("Supply matching asset inputs and weights summing to one.")
    matrix = data.correlations
    factor = [[0.0] * n for _ in range(n)]
    for i in range(n):
        if not isclose(matrix[i * n + i], 1):
            raise ValueError("Each asset must have self-correlation one.")
        for j in range(i + 1):
            if not isclose(matrix[i * n + j], matrix[j * n + i], abs_tol=1e-8):
                raise ValueError("The correlation matrix must be symmetric.")
            remainder = matrix[i * n + j] - sum(factor[i][k] * factor[j][k] for k in range(j))
            if i == j:
                if remainder < -1e-8:
                    raise ValueError("Invalid correlation matrix.")
                factor[i][j] = sqrt(max(0.0, remainder))
            elif factor[j][j] > 1e-8:
                factor[i][j] = remainder / factor[j][j]
            elif not isclose(remainder, 0, abs_tol=1e-8):
                raise ValueError("Invalid correlation matrix.")
    exposure = [weight * vol for weight, vol in zip(data.weights, data.volatilities, strict=True)]
    variance = sum((sum(exposure[i] * factor[i][j] for i in range(n))) ** 2 for j in range(n))
    volatility = sqrt(variance)
    expected = sum(weight * rate for weight, rate in zip(data.weights, data.returns, strict=True))
    return {"volatility": volatility, "expected": expected,
            "sharpe": (expected - data.risk_free) / volatility if volatility else None}


TOOLS: dict[str, tuple[type[BaseModel], str]] = {
    "set_symbol": (Symbol, "Switch the workspace to a listed symbol."),
    "set_timeframe": (Period, "Change the chart timeframe."),
    "set_chart_type": (ChartKind, "Change the workspace chart style."),
    "add_indicator": (Indicator, "Add a supported chart indicator."),
    "remove_indicator": (Indicator, "Remove a supported chart indicator."),
    "get_quote": (Symbol, "Read a fresh server quote, when available."),
    "get_chart_summary": (ChartSummary, "Summarize recent server candles for a symbol and timeframe."),
    "get_portfolio": (Input, "Read the user's compact paper portfolio."),
    "calc_position_size": (SizedPreview, "Estimate paper quantity with a specified protective stop."),
    "calc_portfolio_stats": (PortfolioStats, "Calculate risk from decimal rates and a flat row-major correlation matrix."),
    "explain_term": (Term, "Look up a supported trading term."),
    "propose_order": (OrderInput, "Draft an explicitly requested paper order for confirmation. Decimal terms are strings."),
}


def schemas() -> list[dict[str, Any]]:
    output = []
    for name, (model, help_text) in TOOLS.items():
        schema = model.model_json_schema()
        properties = schema["properties"]
        properties.pop("risk_ack", None)
        properties.pop("no_stop_ack", None)
        output.append({"type": "function", "function": {"name": name, "description": help_text, "parameters": schema}})
    return output


@dataclass
class ToolResult:
    safe: dict[str, Any]
    event: dict[str, Any] | None = None


def validate_call(call: dict[str, Any]) -> tuple[str, str, BaseModel]:
    try:
        identifier, function = call["id"], call["function"]
        name, raw = function["name"], function["arguments"]
        if call["type"] != "function" or not isinstance(identifier, str) or not identifier or len(identifier) > 128:
            raise ValueError
        if not isinstance(raw, str) or len(raw) > 4096:
            raise ValueError
        args = TOOLS[name][0].model_validate_json(raw)
        if isinstance(args, OrderInput) and {"risk_ack", "no_stop_ack"} & args.model_fields_set:
            raise ValueError
        return identifier, name, args
    except (KeyError, ValueError, TypeError, ValidationError) as exc:
        raise ValueError("Invalid tool name or arguments.") from exc


def item_for(symbol: str) -> Instrument:
    item = instruments().get(symbol)
    if item is None:
        raise ValueError("Unknown symbol.")
    return item


async def use_tool(request: Request, user: UUID, name: str, args: BaseModel, *, allow_proposal: bool,
                   advanced: bool) -> ToolResult:
    try:
        if name in {"set_symbol", "set_timeframe", "set_chart_type", "add_indicator", "remove_indicator"}:
            if isinstance(args, Symbol):
                item_for(args.symbol)
            if isinstance(args, ChartKind) and not advanced and args.chart_type not in {"candles", "line"}:
                return ToolResult({"error": "ADVANCED_MODE_REQUIRED"})
            return ToolResult({"status": "shown"}, {"type": "action", "name": name, **args.model_dump(mode="json")})
        if name == "get_quote" and isinstance(args, Symbol):
            item_for(args.symbol)
            quote = await request.app.state.prices.get_execution_quote(args.symbol)
            return ToolResult({"symbol": args.symbol, **quote.model_dump(mode="json")})
        if name == "get_chart_summary" and isinstance(args, ChartSummary):
            history = await request.app.state.prices.candles(item_for(args.symbol), args.timeframe, 60, None)
            bars = history.candles
            if not bars:
                return ToolResult({"error": "PRICE_UNAVAILABLE"})
            return ToolResult({"symbol": args.symbol, "timeframe": args.timeframe, "open": bars[0].open,
                               "close": bars[-1].close, "high": max(bar.high for bar in bars),
                               "low": min(bar.low for bar in bars), "candles": len(bars)})
        if name == "get_portfolio":
            result = await portfolio(request, user)
            return ToolResult({key: result[key] for key in ("equity_paise", "cash_paise", "available_paise",
                                                           "realized_paise", "margin_used_paise")} | {
                "positions": [{key: row.get(key) for key in ("symbol", "product", "quantity", "mark_price")}
                              for row in result["positions"]],
            })
        if name == "calc_position_size" and isinstance(args, SizedPreview):
            result = await place(request, user, args, "", preview=True, size_by_risk=True)
            return ToolResult({key: result[key] for key in ("suggested_quantity", "risk_pct", "price", "quote_per_units")})
        if name == "calc_portfolio_stats" and isinstance(args, PortfolioStats):
            return ToolResult(portfolio_stats(args))
        if name == "explain_term" and isinstance(args, Term):
            return ToolResult({"definition": GLOSSARY.get(args.term.strip().lower(), "Term not available.")})
        if name == "propose_order" and isinstance(args, OrderInput):
            if not allow_proposal:
                return ToolResult({"error": "EXPLICIT_PAPER_ORDER_REQUEST_REQUIRED"})
            priced = await place(request, user, args, "", preview=True)
            token, expiry = await run_in_threadpool(create_proposal, user, args)
            event = {"type": "proposal", "token": token, "expires_at": expiry,
                     "order": args.model_dump(mode="json"), "preview": priced}
            return ToolResult({"status": "proposed", "symbol": args.symbol, "side": args.side,
                               "price": priced["price"], "turnover_paise": priced["turnover_paise"]}, event)
    except TradingError as exc:
        return ToolResult({"error": exc.code})
    except (FeedUnavailable, PriceUnavailable, TimeoutError):
        return ToolResult({"error": "PRICE_UNAVAILABLE"})
    except ValueError:
        return ToolResult({"error": "INVALID_TOOL_INPUT"})
    return ToolResult({"error": "UNSUPPORTED_TOOL"})
