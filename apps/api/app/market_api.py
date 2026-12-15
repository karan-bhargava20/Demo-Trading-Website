"""Authenticated market data, portfolio headline and chart interactions."""

import asyncio
import os
from datetime import UTC, datetime
from time import time
from typing import Annotated, Literal, cast
from uuid import UUID

import jwt
import psycopg
from fastapi import (
    APIRouter,
    HTTPException,
    Query,
    Request,
    WebSocket,
    WebSocketDisconnect,
)
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    TypeAdapter,
    ValidationError,
    model_validator,
)
from starlette.concurrency import run_in_threadpool

from app.accounts import connect, set_account_scope
from app.authentication import SignedInUser, authenticate_access, require_web_origin
from app.market_feeds import FeedUnavailable
from app.market_stream import MarketStream, Queue, offer
from app.markets import (
    Instrument,
    MarketSession,
    Timeframe,
    config,
    instruments,
    market_session,
)
from app.order_watcher import OrderWatcher
from app.pricing import CandleHistory, PriceService
from app.support import limiter

router = APIRouter()


class Catalogue(BaseModel):
    model_config = ConfigDict(extra="forbid")
    instruments: list[Instrument]
    crypto_streams: list[str]
    sessions: dict[str, MarketSession]


def price_service(request: Request) -> PriceService:
    return cast(PriceService, request.app.state.prices)


def get_instrument(symbol: str) -> Instrument:
    item = instruments().get(symbol)
    if item is None:
        raise HTTPException(404, "SYMBOL_NOT_FOUND")
    return item


@router.get("/api/instruments")
@limiter.limit("30/minute")
async def catalogue(request: Request, user_id: SignedInUser) -> Catalogue:
    rows = list(instruments().values())
    now = datetime.now(UTC)
    return Catalogue(instruments=rows, crypto_streams=config("instruments.yaml")["binance"]["streams"],
                     sessions={kind: market_session(next(row for row in rows if row.asset == kind), now)
                               for kind in ("equity", "etf", "index", "forex", "crypto")})


@router.get("/api/instruments/{symbol}")
@limiter.limit("30/minute")
async def instrument(request: Request, user_id: SignedInUser, symbol: str) -> dict[str, object]:
    item = get_instrument(symbol)
    try:
        metadata = await price_service(request).metadata(item)
    except (FeedUnavailable, TimeoutError) as exc:
        raise HTTPException(503, "PRICE_UNAVAILABLE") from exc
    return {**metadata, "session": market_session(item, datetime.now(UTC))}


@router.get("/api/candles")
@limiter.limit("90/minute")
async def candles(request: Request, user_id: SignedInUser, symbol: Annotated[str, Query(max_length=24)],
                  timeframe: Timeframe = "5m", limit: Annotated[int, Query(ge=1, le=1000)] = 400,
                  days: Annotated[int | None, Query(ge=1, le=3650)] = None) -> CandleHistory:
    item = get_instrument(symbol)
    try:
        return await price_service(request).candles(item, timeframe, limit, days)
    except FeedUnavailable as exc:
        headers: dict[str, str] = {}
        if exc.retry_after is not None:
            headers["Retry-After"] = str(exc.retry_after)
        if exc.upstream and os.getenv("APP_ENV") == "staging":
            headers["X-Market-Upstream"] = ",".join(exc.upstream)
        raise HTTPException(503, "PRICE_UNAVAILABLE", headers=headers) from exc
    except TimeoutError as exc:
        raise HTTPException(503, "PRICE_UNAVAILABLE") from exc


class ChartEvent(BaseModel):
    model_config = ConfigDict(extra="forbid")
    event: Literal["chart_type_changed", "indicator_added", "drawing_used", "timeframe_changed"]
    value: str = Field(max_length=16)

    @model_validator(mode="after")
    def check_value(self) -> "ChartEvent":
        allowed = {
            "chart_type_changed": {"candles", "line", "bars", "hollow", "markers", "area", "baseline", "heikin_ashi",
                                   "renko", "line_break", "kagi", "point_figure", "volume_candles", "columns",
                                   "high_low", "step", "hlc_area", "range"},
            "indicator_added": {"EMA", "SMA", "RSI", "Volume"},
            "drawing_used": {"trend", "horizontal", "vertical", "rr", "ray", "rectangle", "price_range",
                             "fib_retrace", "fib_extend", "channel", "info_line", "trend_angle", "cross_line",
                             "arrow", "path", "pen", "elliott", "xabcd"},
            "timeframe_changed": {"1m", "3m", "5m", "15m", "30m", "1h", "1D"},
        }
        if self.value not in allowed[self.event]:
            raise ValueError("Unknown chart selection")
        return self


@router.post("/api/usage/chart", status_code=204)
@limiter.limit("60/minute")
def chart_usage(request: Request, user_id: SignedInUser, body: ChartEvent) -> None:
    with connect() as connection:
        set_account_scope(connection, user_id)
        connection.execute("""
            INSERT INTO public.usage_events (user_id,feature_key,event,meta)
            VALUES (%s,'chart',%s,jsonb_build_object('value',%s::text))
        """, (user_id, body.event, body.value))


class SocketMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")


class AuthMessage(SocketMessage):
    op: Literal["auth"]
    token: str = Field(max_length=2048)


class SubscribeMessage(SocketMessage):
    op: Literal["sub", "unsub"]
    symbol: str = Field(max_length=24)


class PingMessage(SocketMessage):
    op: Literal["ping"]


messages: TypeAdapter[SubscribeMessage | PingMessage] = TypeAdapter(SubscribeMessage | PingMessage)


async def receive(socket: WebSocket, timeout: float) -> str:
    data = await asyncio.wait_for(socket.receive_text(), timeout=timeout)
    if len(data) > 4096:
        raise ValueError("Message too large")
    return data


@router.websocket("/ws/stream")
async def stream(socket: WebSocket) -> None:
    hub = cast(MarketStream, socket.app.state.market_stream)
    try:
        require_web_origin(socket)
    except HTTPException:
        await socket.close(code=1008)
        return
    if hub.connections >= 250:
        await socket.close(code=1013)
        return
    hub.connections += 1
    queue: Queue = asyncio.Queue(maxsize=16)
    subscriptions: set[str] = set()
    tasks: set[asyncio.Task[None]] = set()
    orders = cast(OrderWatcher | None, getattr(socket.app.state, "order_watcher", None))
    user_id: UUID | None = None
    try:
        await socket.accept()
        auth = AuthMessage.model_validate_json(await receive(socket, 5))
        user_id = await run_in_threadpool(authenticate_access, socket, auth.token)
        if orders:
            orders.listeners[user_id].add(queue)
        # The signature, expiry and session were already checked by authenticate_access.
        expires = float(jwt.decode(auth.token, options={"verify_signature": False})["exp"])
        await socket.send_json({"type": "status", "status": "ready"})

        async def reader() -> None:
            count = 0
            window = time()
            while True:
                if time() >= expires:
                    raise HTTPException(401, "AUTH_REQUIRED")
                try:
                    incoming = await receive(socket, min(45, expires - time()))
                except TimeoutError as exc:
                    if time() >= expires:
                        raise HTTPException(401, "AUTH_REQUIRED") from exc
                    raise
                if time() - window > 10:
                    count, window = 0, time()
                count += 1
                if count > 30:
                    raise ValueError("WebSocket message limit exceeded")
                payload = messages.validate_json(incoming)
                if isinstance(payload, PingMessage):
                    offer(queue, {"type": "pong"})
                elif payload.op == "unsub":
                    hub.unsubscribe(payload.symbol, queue)
                    subscriptions.discard(payload.symbol)
                elif payload.symbol not in subscriptions:
                    item = get_instrument(payload.symbol)
                    if item.source == "binance" or len(subscriptions) >= 3:
                        offer(queue, {"type": "status", "symbol": item.symbol, "status": "unsupported"})
                        continue
                    hub.subscribe(item, queue)
                    subscriptions.add(item.symbol)

        async def writer() -> None:
            while True:
                message = await queue.get()
                if message.get("type") == "account_revoked":
                    raise HTTPException(401, "AUTH_REQUIRED")
                await socket.send_json(message)

        tasks.update((asyncio.create_task(reader()), asyncio.create_task(writer())))
        done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for task in pending:
            task.cancel()
        for task in done:
            task.result()
    except WebSocketDisconnect:
        pass
    except psycopg.Error:
        await socket.close(code=1013)
    except HTTPException as exc:
        await socket.close(code=4401 if exc.status_code == 401 else 1008)
    except (ValidationError, ValueError, TimeoutError, KeyError, TypeError):
        await socket.close(code=1008)
    finally:
        if orders and user_id is not None:
            orders.listeners[user_id].discard(queue)
            if not orders.listeners[user_id]:
                orders.listeners.pop(user_id)
        for task in tasks:
            task.cancel()
        for symbol in subscriptions:
            hub.unsubscribe(symbol, queue)
        hub.connections -= 1
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
