"""Run from the deployed API region to check public Binance market data."""

import json
import os
from urllib.error import URLError
from urllib.request import Request, urlopen

from websockets.exceptions import WebSocketException
from websockets.sync.client import connect

REST_DEFAULT = "https://data-api.binance.vision,https://api.binance.com"
WS_DEFAULT = "wss://stream.binance.com:9443,wss://data-stream.binance.vision:443"
HEADERS = {"User-Agent": "RiskFreeDesk-Phase0/1.0", "Accept": "application/json"}


def check_rest() -> bool:
    for base in os.getenv("BINANCE_REST_BASES", REST_DEFAULT).split(","):
        try:
            with urlopen(
                Request(f"{base}/api/v3/ticker/bookTicker?symbol=BTCUSDT", headers=HEADERS),
                timeout=5,
            ) as response:
                quote = json.load(response)
            with urlopen(
                Request(
                    f"{base}/api/v3/klines?symbol=BTCUSDT&interval=1m&limit=1",
                    headers=HEADERS,
                ),
                timeout=5,
            ) as response:
                candles = json.load(response)
            if quote.get("bidPrice") and quote.get("askPrice") and candles:
                print(f"{base}: bookTicker and klines OK")
                return True
        except (URLError, TimeoutError, ValueError, AttributeError) as exc:
            print(f"{base}: REST unavailable ({getattr(exc, 'code', type(exc).__name__)})")
    return False


def check_ws() -> bool:
    for base in os.getenv("BINANCE_WS_BASES", WS_DEFAULT).split(","):
        try:
            with connect(f"{base}/ws/btcusdt@kline_1m", open_timeout=5) as stream:
                payload = json.loads(stream.recv(timeout=10))
            if payload.get("e") == "kline":
                print(f"{base}: kline WebSocket OK")
                return True
        except (WebSocketException, OSError, ValueError, AttributeError) as exc:
            print(f"{base}: WebSocket unavailable ({type(exc).__name__})")
    return False


if __name__ == "__main__":
    rest_ok = check_rest()
    ws_ok = check_ws()
    raise SystemExit(0 if rest_ok and ws_ok else 1)
