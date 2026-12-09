"""Local Uvicorn process for T2. Only talks to the disposable test database."""

import os
import sys
from datetime import UTC, datetime
from uuid import UUID

import uvicorn
from psycopg.conninfo import conninfo_to_dict
from test_phase1c import venue

import app.order_watcher as watcher_module
from app.main import app
from app.market_feeds import BinanceFeed, Candle, FeedUnavailable, Observation
from app.trading import TradingService
from app.trading_market import TradingMarket
from app.trading_rules import ExecutionMarket, dec


def main() -> None:
    for role in ("DATABASE_URL", "DATABASE_URL_USER_OPS"):
        info = conninfo_to_dict(os.environ[role])
        if (info.get("host") not in {"127.0.0.1", "::1", "localhost"}
                or info.get("dbname") not in {"phase1a_test", "phase1c_test", "phase1d_test"}):
            raise RuntimeError("The recovery test needs the disposable local database")
    user = UUID(sys.argv[2])
    mode = sys.argv[3]
    load = watcher_module.load_registry
    original_fill = TradingService.fill

    def user_registry():
        rows, margins = load()
        return ([row for row in rows if row["user_id"] == user],
                [row for row in margins if row["user_id"] == user])

    async def execution(self, symbol, quote=None, **options) -> ExecutionMarket:
        return venue(symbol, str(quote.last) if quote else "60000", quote.ts if quote else None)

    async def history(self, item, start, end) -> list[Candle]:
        if mode == "blocked":
            raise FeedUnavailable(("http-451",))
        opening = 58000 if mode in {"cross", "crash"} else 60000
        return [Candle(time=int(start.timestamp()), open=opening, high=opening + 100,
                       low=opening - 100, close=opening, volume=1)]

    async def book(self, symbols) -> dict[str, Observation]:
        price = dec("60000")
        return {symbol: Observation(price, price, price, datetime.now(UTC), price, price) for symbol in symbols}

    def fill(self, *args, **kwargs):
        result = original_fill(self, *args, **kwargs)
        if mode == "crash" and result["status"] == "filled":
            os._exit(79)
        return result

    watcher_module.load_registry = user_registry
    TradingMarket.execution = execution
    TradingMarket.recovery_bars = history
    BinanceFeed.watch_streams = lambda self, symbols: None
    BinanceFeed.stream_fresh = lambda self, symbol: True
    BinanceFeed.book_batch = book
    TradingService.fill = fill
    uvicorn.run(app, host="127.0.0.1", port=int(sys.argv[1]), log_level="error", access_log=False)


if __name__ == "__main__":
    main()
