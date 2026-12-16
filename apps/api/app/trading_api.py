"""Authenticated paper-trading endpoints."""

import asyncio
from contextlib import AsyncExitStack
from datetime import UTC, datetime
from decimal import Decimal
from typing import Annotated, Any, Literal, cast
from uuid import UUID

from fastapi import APIRouter, Header, Request
from pydantic import BaseModel, ConfigDict, StrictInt
from starlette.concurrency import run_in_threadpool

from app.authentication import SignedInUser
from app.market_feeds import FeedUnavailable
from app.markets import IST
from app.order_watcher import OrderWatcher
from app.support import limiter
from app.trading_rules import Amount, ExecutionMarket, OrderInput, TradingError, rules

router = APIRouter(prefix="/api")
IdempotencyKey = Annotated[str, Header(alias="Idempotency-Key", min_length=8, max_length=128,
                                       pattern=r"^[A-Za-z0-9_.:-]+$")]


def watcher(request: Request) -> OrderWatcher:
    return cast(OrderWatcher, request.app.state.order_watcher)


async def marks_for(hub: OrderWatcher, symbols: set[str], *, fresh: bool = False) -> dict[str, ExecutionMarket]:
    marks: dict[str, ExecutionMarket] = {}
    concurrency = asyncio.Semaphore(4)

    async def read(symbol: str) -> None:
        async with concurrency:
            try:
                marks[symbol] = (await hub.market.execution(symbol, require_open=False) if fresh
                                 else await hub.market.mark(symbol))
            except TradingError:
                pass

    await asyncio.gather(*(read(symbol) for symbol in symbols))
    return marks


async def opening_marks_for(hub: OrderWatcher, user: UUID) -> dict[str, Decimal]:
    now = datetime.now(UTC)
    symbols = await run_in_threadpool(hub.trading.carried_symbols, user, now)
    day = now.astimezone(IST).date()
    marks: dict[str, Decimal] = {}
    for symbol in sorted(symbols):
        try:
            marks[symbol] = await hub.market.opening_mark(symbol, day)
        except (FeedUnavailable, TradingError, TimeoutError):
            continue
    return marks


async def place(request: Request, user: UUID, order: OrderInput, key: str,
                replaces: UUID | None = None, *, preview: bool = False, size_by_risk: bool = False,
                proposal_token_hash: str | None = None) -> dict[str, Any]:
    hub = watcher(request)
    if not preview and proposal_token_hash is None:
        prior = await run_in_threadpool(hub.trading.existing, user, key, order, replaces)
        if prior is not None:
            return prior
    old = await run_in_threadpool(hub.trading.order_symbol, user, replaces) if replaces else None
    related = sorted({order.symbol} | ({old} if old else set()))
    if order.symbol not in hub.locks:
        raise TradingError("SYMBOL_NOT_TRADABLE")
    for symbol in related:
        hub.require_ready(symbol)
    symbols = await run_in_threadpool(hub.trading.position_symbols, user)
    marks = await marks_for(hub, symbols - {order.symbol})
    opening_marks = await opening_marks_for(hub, user) if order.product in {"intraday", "forex"} else {}
    async with AsyncExitStack() as stack:
        for symbol in related:
            await stack.enter_async_context(hub.locks[symbol])
            hub.require_ready(symbol)
        try:
            market = await hub.market.execution(order.symbol)
        except TradingError as exc:
            if exc.code == "PRICE_UNAVAILABLE" and hub.statuses.get(order.symbol) == "stale" and not exc.context.get("retry_after"):
                raise TradingError("STALE_FEED", 503) from exc
            raise
        hub.statuses[order.symbol] = "live"
        result = await run_in_threadpool(hub.trading.submit, user, order, key, market, replaces,
                                         preview=preview, marks=marks, opening_marks=opening_marks,
                                         size_by_risk=size_by_risk, proposal_token_hash=proposal_token_hash)
        if not preview:
            await hub.update(user, result)
    return result


@router.post("/orders/preview")
@limiter.limit("45/minute")
async def preview(request: Request, user_id: SignedInUser, body: OrderInput) -> dict[str, Any]:
    return await place(request, user_id, body, "", preview=True)


class SizedPreview(OrderInput):
    quantity: Amount = Decimal(1)
    stop_loss: Amount


@router.post("/orders/size")
@limiter.limit("45/minute")
async def size(request: Request, user_id: SignedInUser, body: SizedPreview) -> dict[str, Any]:
    return await place(request, user_id, body, "", preview=True, size_by_risk=True)


@router.post("/orders/{order_id}/preview")
@limiter.limit("45/minute")
async def preview_replacement(request: Request, user_id: SignedInUser, order_id: UUID,
                              body: OrderInput) -> dict[str, Any]:
    return await place(request, user_id, body, "", order_id, preview=True)


@router.post("/orders", status_code=201)
@limiter.limit("40/minute")
async def submit(request: Request, user_id: SignedInUser, body: OrderInput, idem_key: IdempotencyKey) -> dict[str, Any]:
    return await place(request, user_id, body, idem_key)


@router.patch("/orders/{order_id}")
@limiter.limit("30/minute")
async def replace(request: Request, user_id: SignedInUser, order_id: UUID, body: OrderInput,
                  idem_key: IdempotencyKey) -> dict[str, Any]:
    return await place(request, user_id, body, idem_key, order_id)


@router.post("/orders/{order_id}/cancel")
@router.delete("/orders/{order_id}")
@limiter.limit("40/minute")
async def cancel(request: Request, user_id: SignedInUser, order_id: UUID) -> dict[str, Any]:
    hub = watcher(request)
    symbol = await run_in_threadpool(hub.trading.order_symbol, user_id, order_id)
    hub.require_ready(symbol)
    async with hub.locks[symbol]:
        hub.require_ready(symbol)
        result = await run_in_threadpool(hub.trading.cancel, user_id, order_id)
        await hub.update(user_id, result)
        return result


@router.get("/portfolio")
@limiter.limit("60/minute")
async def portfolio(request: Request, user_id: SignedInUser) -> dict[str, Any]:
    hub = watcher(request)
    service = hub.trading
    symbols = await run_in_threadpool(service.position_symbols, user_id)
    marks, opening = await asyncio.gather(marks_for(hub, symbols), opening_marks_for(hub, user_id))
    return await run_in_threadpool(service.portfolio, user_id, marks, opening)


@router.get("/orders")
@router.get("/trades")
@router.get("/notifications")
@limiter.limit("60/minute")
def history(request: Request, user_id: SignedInUser) -> list[dict[str, Any]]:
    kind = request.url.path.rsplit("/", 1)[-1]
    return watcher(request).trading.history(user_id, kind)


@router.get("/orders/{order_id}")
@limiter.limit("60/minute")
def order(request: Request, user_id: SignedInUser, order_id: UUID) -> dict[str, Any]:
    return watcher(request).trading.order(user_id, order_id)


@router.post("/notifications/{notification_id}/read", status_code=204)
@limiter.limit("60/minute")
def read_notification(request: Request, user_id: SignedInUser, notification_id: UUID) -> None:
    watcher(request).trading.mark_read(user_id, notification_id)


class ResetInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    preset_inr: StrictInt
    confirm: Literal[True]


@router.post("/wallet/reset")
@limiter.limit("5/minute")
async def reset(request: Request, user_id: SignedInUser, body: ResetInput) -> dict[str, Any]:
    hub = watcher(request)
    if body.preset_inr not in rules()["wallet"]["presets"]:
        raise TradingError("INVALID_PRESET")
    hub.require_ready()
    symbols = await run_in_threadpool(hub.trading.position_symbols, user_id)
    pending = {symbol for symbol, group in hub.registry.items() if any(row["user_id"] == user_id for row in group.values())}
    async with AsyncExitStack() as stack:
        for symbol in sorted(symbols | pending):
            hub.require_ready(symbol)
            await stack.enter_async_context(hub.locks[symbol])
            hub.require_ready(symbol)
        market = await marks_for(hub, symbols, fresh=True)
        result = await run_in_threadpool(hub.trading.reset, user_id, body.preset_inr, market)
        await hub.update(user_id)
        return result
