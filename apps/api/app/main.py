import json
import logging
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
import psycopg
from dotenv import load_dotenv
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from slowapi.errors import RateLimitExceeded
from starlette.concurrency import run_in_threadpool
from starlette.middleware.base import RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from app.agent_api import Conversations
from app.agent_api import router as agent_router
from app.agent_providers import Providers
from app.analytics import router as analytics_router
from app.authentication import allowed_web_origins, clear_refresh
from app.authentication import router as authentication_router
from app.flags import effective_flags
from app.guardian import mail_configured
from app.guardian import router as guardian_router
from app.journal import router as journal_router
from app.market_api import router as market_router
from app.market_feeds import BinanceFeed, YahooFeed
from app.market_stream import MarketStream
from app.onboarding import AgeBlocked
from app.onboarding import router as onboarding_router
from app.order_watcher import OrderWatcher
from app.pricing import PriceService
from app.privacy import router as privacy_router
from app.probe_google import router as google_probe_router
from app.replay import router as replay_router
from app.support import limiter, router
from app.trading import TradingService
from app.trading_api import router as trading_router
from app.trading_market import TradingMarket
from app.trading_rules import TradingError

parents = Path(__file__).resolve().parents
if len(parents) > 3:
    env_path = parents[3] / "secrets" / ".env"
    if env_path.exists():
        load_dotenv(env_path)
logger = logging.getLogger(__name__)


def load_flags() -> dict[str, bool]:
    environment = os.getenv("APP_ENV", "staging")
    url = os.getenv("DATABASE_URL")
    records: dict[str, tuple[bool, str | None]] = {}
    if url:
        try:
            with psycopg.connect(url, connect_timeout=5) as connection:
                rows = connection.execute(
                    "SELECT key, enabled, signoff_ref FROM public.feature_flags"
                )
                records = {key: (enabled, ref) for key, enabled, ref in rows}
        except psycopg.Error:
            logger.warning("Feature flag registry unavailable; all flags disabled")
    if environment == "local":
        local_config = (
            Path(__file__).resolve().parents[3] / "config" / "feature_flags.local.json"
        )
        if local_config.is_file():
            try:
                data = json.loads(local_config.read_text(encoding="utf-8"))
                records.update({
                    key: (row["enabled"] is True, row["signoff_ref"])
                    for key, row in data.items()
                    if isinstance(row["signoff_ref"], str)
                })
            except (OSError, ValueError, TypeError, AttributeError, KeyError):
                logger.warning("Invalid local feature flag configuration")
    flags = effective_flags(environment, records)
    for flag, variable in (("voice", "VOICE_ENABLED"), ("public_ai", "AI_AGENT_ENABLED"), ("minors", "MINORS_ENABLED")):
        setting = os.getenv(variable)
        if setting is not None and setting.strip().lower() not in {"true", "1"}:
            flags[flag] = False
    if flags["minors"] and not mail_configured():
        flags["minors"] = False
        logger.warning("Minors disabled because guardian email is not configured")
    return flags


@asynccontextmanager
async def lifespan(application: FastAPI) -> AsyncIterator[None]:
    flags = await run_in_threadpool(load_flags)
    if flags["public_ai"] and not Providers.llm_configured():
        logger.warning("Public AI disabled because Workers AI configuration is incomplete")
        flags.update(public_ai=False, voice=False)
    application.state.feature_flags = flags
    yahoo = YahooFeed()
    async with httpx.AsyncClient(timeout=5, headers={"User-Agent": "RiskFreeDesk/1.0"}) as client:
        prices = PriceService(BinanceFeed(client), yahoo)
        application.state.agent_providers = Providers(client)
        application.state.agent_conversations = Conversations()
        hub = MarketStream(prices)
        application.state.prices = prices
        application.state.market_stream = hub
        orders = OrderWatcher(TradingMarket(prices), TradingService())
        application.state.order_watcher = orders
        await orders.start()
        try:
            yield
        finally:
            await orders.close()
            await hub.close()
            await prices.close()
            yahoo.pool.shutdown(wait=False, cancel_futures=True)


app = FastAPI(title="RiskFree Desk", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware, allow_origins=allowed_web_origins(), allow_methods=["GET", "POST", "PATCH", "DELETE"],
    allow_headers=["Content-Type", "Authorization", "Idempotency-Key"], allow_credentials=True,
    expose_headers=["Retry-After"],
)
app.state.limiter = limiter
app.include_router(router)
app.include_router(google_probe_router)
app.include_router(authentication_router)
app.include_router(onboarding_router)
app.include_router(guardian_router)
app.include_router(market_router)
app.include_router(trading_router)
app.include_router(privacy_router)
app.include_router(journal_router)
app.include_router(analytics_router)
app.include_router(replay_router)
app.include_router(agent_router)


@app.middleware("http")
async def private_account_responses(request: Request, call_next: RequestResponseEndpoint) -> Response:
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
    if os.getenv("APP_ENV", "staging") in {"staging", "production"}:
        response.headers["Strict-Transport-Security"] = "max-age=31536000"
    if request.url.path.startswith(("/api/auth/", "/api/onboarding/", "/api/me", "/api/portfolio",
                                    "/api/orders", "/api/trades", "/api/notifications", "/api/wallet", "/api/journal",
                                    "/api/analytics", "/api/replay")):
        response.headers["Cache-Control"] = "no-store"
    if response.status_code >= 500:
        logger.warning("API request failed method=%s status=%s", request.method, response.status_code)
    return response


@app.exception_handler(RequestValidationError)
async def invalid_body(request: Request, exc: RequestValidationError) -> JSONResponse:
    return JSONResponse(
        {"detail": [{key: error[key] for key in ("loc", "msg", "type")} for error in exc.errors()]},
        status_code=422,
    )


@app.exception_handler(psycopg.Error)
async def database_unavailable(request: Request, exc: psycopg.Error) -> JSONResponse:
    return JSONResponse({"detail": "ACCOUNT_SERVICE_UNAVAILABLE"}, status_code=503)


@app.exception_handler(AgeBlocked)
async def age_blocked(request: Request, exc: AgeBlocked) -> JSONResponse:
    response = JSONResponse({"detail": exc.detail}, status_code=exc.status_code)
    clear_refresh(response)
    return response


@app.exception_handler(RateLimitExceeded)
async def support_limit(request: Request, exc: RateLimitExceeded) -> JSONResponse:
    return JSONResponse({"detail": "Too many requests"}, status_code=429)


@app.exception_handler(TradingError)
async def trading_rejected(request: Request, exc: TradingError) -> JSONResponse:
    retry = exc.context.get("retry_after")
    headers = {"Retry-After": str(retry)} if retry is not None else None
    return JSONResponse(jsonable_encoder({"detail": exc.code, **exc.context}), exc.status, headers)


@app.get("/healthz")
@app.head("/healthz", include_in_schema=False)
async def health(request: Request) -> dict[str, str | int | float | None]:
    orders = getattr(request.app.state, "order_watcher", None)
    return orders.health() if orders else {"status": "ok"}


@app.get("/readyz")
@app.head("/readyz", include_in_schema=False)
async def ready(request: Request) -> JSONResponse:
    orders = getattr(request.app.state, "order_watcher", None)
    headers = {"Cache-Control": "no-store"}
    if orders is None or not orders.ready:
        headers["X-Readiness-Reason"] = "watcher_not_ready"
    elif not orders.heartbeat_healthy():
        headers["X-Readiness-Reason"] = "watcher_stale"
        logger.warning("Readiness check failed reason=watcher_stale")
    else:
        return JSONResponse({"ready": True}, headers=headers)
    return JSONResponse({"ready": False}, 503, headers=headers)


@app.websocket("/ws/echo")
async def echo(socket: WebSocket) -> None:
    await socket.accept()
    try:
        while True:
            await socket.send_text(await socket.receive_text())
    except WebSocketDisconnect:
        return
