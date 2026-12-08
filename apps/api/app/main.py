import json
import logging
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

import psycopg
from dotenv import load_dotenv
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from slowapi.errors import RateLimitExceeded
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import JSONResponse

from app.flags import effective_flags
from app.support import limiter, router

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
    # Consent onboarding is implemented in Phase 1A.
    flags["minors"] = False
    return flags


@asynccontextmanager
async def lifespan(application: FastAPI) -> AsyncIterator[None]:
    application.state.feature_flags = await run_in_threadpool(load_flags)
    yield


app = FastAPI(title="RiskFree Desk", lifespan=lifespan)
allowed_origins = [
    origin.strip() for origin in os.getenv("ALLOWED_ORIGINS", "").split(",")
    if origin.strip()
]
app.add_middleware(
    CORSMiddleware, allow_origins=allowed_origins, allow_methods=["POST"],
    allow_headers=["Content-Type"],
)
app.state.limiter = limiter
app.include_router(router)


@app.exception_handler(RateLimitExceeded)
async def support_limit(request: Request, exc: RateLimitExceeded) -> JSONResponse:
    return JSONResponse({"detail": "Too many requests"}, status_code=429)


@app.get("/healthz")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@app.websocket("/ws/echo")
async def echo(socket: WebSocket) -> None:
    await socket.accept()
    try:
        while True:
            await socket.send_text(await socket.receive_text())
    except WebSocketDisconnect:
        return

import asyncio, json, urllib.request
import websockets  # ya httpx/aiohttp jo bhi requirements.txt mein installed hai

@app.get("/api/probe/binance")
async def probe_binance():
    result = {"rest": None, "ws": None}
    # 1. Binance REST check
    try:
        req = urllib.request.urlopen(
            "https://api.binance.com/api/v3/ticker/price?symbol=BTCUSDT", timeout=5
        )
        result["rest"] = {"status": req.status, "data": json.loads(req.read().decode())}
    except Exception as e:
        result["rest"] = {"error": str(e)}

    # 2. Binance WebSocket check
    try:
        async with websockets.connect(
            "wss://stream.binance.com:9443/ws/btcusdt@trade", open_timeout=5
        ) as ws:
            msg = await asyncio.wait_for(ws.recv(), timeout=5)
            tick = json.loads(msg)
            result["ws"] = {"connected": True, "symbol": tick.get("s"), "price": tick.get("p")}
    except Exception as e:
        result["ws"] = {"connected": False, "error": str(e)}

    return result