"""Disposable Render staging app for the Phase 1D stale-watcher drill."""

import argparse
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime
from time import monotonic, time

import httpx
import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.main import health, ready
from app.market_feeds import BinanceFeed, YahooFeed
from app.order_watcher import OrderWatcher
from app.pricing import PriceService
from app.trading import TradingService
from app.trading_market import TradingMarket


def create_drill(stale_at: float, recover_at: float) -> FastAPI:
    if any(os.getenv(name) for name in ("DATABASE_URL", "DATABASE_URL_DIRECT", "DATABASE_URL_USER_OPS", "JWT_SECRET")):
        raise RuntimeError("Run the drill on a separate service with no database or authentication credentials.")

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        yahoo = YahooFeed()
        async with httpx.AsyncClient() as client:
            prices = PriceService(BinanceFeed(client), yahoo)
            watcher = OrderWatcher(TradingMarket(prices), TradingService())
            watcher.loaded = True
            application.state.order_watcher = watcher
            try:
                yield
            finally:
                await prices.close()
                yahoo.pool.shutdown()

    app = FastAPI(title="RiskFree Desk stale-watcher drill", lifespan=lifespan,
                  docs_url=None, redoc_url=None, openapi_url=None)

    def update_heartbeat(request: Request) -> None:
        watcher = request.app.state.order_watcher
        watcher.last_cycle_at = monotonic() - (91 if stale_at <= time() < recover_at else 0)

    @app.api_route("/healthz", methods=["GET", "HEAD"])
    async def drill_health(request: Request) -> dict[str, str | int | float | None]:
        update_heartbeat(request)
        return await health(request)

    @app.api_route("/readyz", methods=["GET", "HEAD"])
    async def drill_ready(request: Request) -> JSONResponse:
        update_heartbeat(request)
        return await ready(request)

    return app


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stale-at", required=True, type=datetime.fromisoformat)
    parser.add_argument("--stale-minutes", type=int, choices=range(1, 21), default=12)
    args = parser.parse_args()
    if args.stale_at.utcoffset() is None:
        parser.error("--stale-at must include a timezone, such as Z")
    stale_at = args.stale_at.timestamp()
    uvicorn.run(create_drill(stale_at, stale_at + args.stale_minutes * 60),
                host="0.0.0.0", port=int(os.getenv("PORT", "10000")))


if __name__ == "__main__":
    main()
