import asyncio
from contextlib import ExitStack
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from time import monotonic, sleep
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError
from starlette.websockets import WebSocketDisconnect

from app.authentication import mint_access
from app.main import app
from app.market_feeds import BinanceFeed, FeedUnavailable, Observation, YahooFeed
from app.markets import (
    MarketSession,
    equity_reference_window,
    equity_tick,
    instruments,
    market_session,
)
from app.pricing import (
    MarketOrder,
    PriceService,
    PriceUnavailable,
    resolve_market_order_price,
)


@pytest.mark.parametrize(("reference", "tick"), [
    ("249.99", "0.01"), ("250", "0.05"), ("1000", "0.05"), ("1000.01", "0.10"),
    ("5000", "0.10"), ("5000.01", "0.50"), ("10000.01", "1.00"), ("20000.01", "5.00"),
])
def test_equity_tick_boundaries(reference: str, tick: str) -> None:
    assert equity_tick(Decimal(reference)) == Decimal(tick)


def test_instrument_catalogue_and_session_calendar() -> None:
    rows = instruments()
    assert sum(row.asset == "equity" for row in rows.values()) == 100
    assert not rows["NIFTYBEES.NS"].tradable and rows["NIFTYBEES.NS"].tick_size is None
    assert not rows["^NSEI"].tradable
    assert rows["JPYINR=X"].quote_per_units == 100
    stamp = datetime(2026, 4, 1, 4, 0, tzinfo=UTC)
    assert market_session(rows["JPYINR=X"], stamp).status == "closed"
    assert market_session(rows["RELIANCE.NS"], stamp).status == "open"
    assert market_session(rows["BTCUSDT"], datetime(2026, 4, 4, tzinfo=UTC)).status == "open"
    before = equity_reference_window(datetime(2026, 5, 1, 6, tzinfo=UTC))
    after = equity_reference_window(datetime(2026, 5, 4, 6, tzinfo=UTC))
    assert before and before[0].month == 3
    assert after and after[0].month == 4


def test_price_fields_return_http_422_in_pricing_contract() -> None:
    fixture = FastAPI()
    accepted = 0

    @fixture.post("/fixture/market-order-input")
    def validate_order(order: MarketOrder) -> MarketOrder:
        nonlocal accepted
        accepted += 1
        return order

    client = TestClient(fixture)
    body = {"symbol": "BTCUSDT", "side": "buy", "quantity": "1", "type": "market"}
    for field in ("price", "market_price", "bid", "ask", "last", "fill_price"):
        result = client.post("/fixture/market-order-input", json={**body, field: "1"})
        assert result.status_code == 422
        assert result.json()["detail"][0]["loc"] == ["body", field]
    assert accepted == 0
    assert client.post("/fixture/market-order-input", json=body).status_code == 200


def test_yahoo_jpy_normalisation(monkeypatch) -> None:
    fake = SimpleNamespace(fast_info=SimpleNamespace(last_price="0.5545", day_low="0.5500", day_high="0.5590"))
    monkeypatch.setattr("yfinance.Ticker", lambda _symbol: fake)
    value = YahooFeed._quote(instruments()["JPYINR=X"])
    assert (value.last, value.low, value.high) == (Decimal("55.4500"), Decimal(55), Decimal("55.90"))


def test_market_order_quote_fallback_and_provider_outage() -> None:
    async def exercise() -> None:
        hosts = []
        online = True

        def response(request: httpx.Request) -> httpx.Response:
            hosts.append(request.url.host)
            if not online or request.url.host == "data-api.binance.vision":
                return httpx.Response(451)
            return httpx.Response(200, json={"symbol": "BTCUSDT", "bidPrice": "110.2", "askPrice": "110.5"})

        async with httpx.AsyncClient(transport=httpx.MockTransport(response)) as client:
            yahoo = YahooFeed()
            try:
                service = PriceService(BinanceFeed(client), yahoo)
                for field in ("price", "market_price", "bid", "ask", "last", "fill_price"):
                    with pytest.raises(ValidationError):
                        MarketOrder.model_validate({"symbol": "BTCUSDT", "side": "buy", "quantity": "1", field: "2"})
                buy = MarketOrder(symbol="BTCUSDT", side="buy", quantity=Decimal(1))
                assert await resolve_market_order_price(buy, service) == Decimal("110.5")
                assert await resolve_market_order_price(buy.model_copy(update={"side": "sell"}), service) == Decimal("110.2")
                assert hosts == ["data-api.binance.vision", "api.binance.com", "api.binance.com"]
                online = False
                with pytest.raises(PriceUnavailable, match="PRICE_UNAVAILABLE"):
                    await resolve_market_order_price(buy, service)
                yahoo.quote = AsyncMock(side_effect=FeedUnavailable)  # type: ignore[method-assign]
                with pytest.raises(PriceUnavailable, match="PRICE_UNAVAILABLE"):
                    await service.get_execution_quote("RELIANCE.NS")
                with pytest.raises(ValueError, match="SYMBOL_NOT_TRADABLE"):
                    await service.get_execution_quote("NIFTYBEES.NS")
            finally:
                yahoo.pool.shutdown()

    asyncio.run(exercise())


def test_yahoo_quote_coalescing_and_expired_observation() -> None:
    async def exercise() -> None:
        async with httpx.AsyncClient() as client:
            yahoo = YahooFeed()
            try:
                value = Decimal("72.5300")
                observation = Observation(value, value, value, datetime.now(UTC), value, value)
                quote = AsyncMock(return_value=observation)
                yahoo.quote = quote  # type: ignore[method-assign]
                service = PriceService(BinanceFeed(client), yahoo)
                results = await asyncio.gather(*(service.get_execution_quote("JPYINR=X") for _ in range(100)))
                assert all(result.last == value for result in results)
                assert quote.await_count == 1
                stale = Observation(value, value, value, datetime.now(UTC) - timedelta(seconds=6), value, value)
                quote.return_value = stale
                service.quotes.entries.clear()
                with pytest.raises(PriceUnavailable):
                    await service.get_execution_quote("JPYINR=X")
            finally:
                yahoo.pool.shutdown()

    asyncio.run(exercise())


@pytest.mark.parametrize("status", [418, 429])
def test_binance_cooldown_applies_to_both_bases_and_endpoints(status: int) -> None:
    async def exercise() -> None:
        hosts = []

        def response(request: httpx.Request) -> httpx.Response:
            hosts.append(request.url.host)
            return httpx.Response(status, headers={"Retry-After": "120"})

        async with httpx.AsyncClient(transport=httpx.MockTransport(response)) as client:
            feed = BinanceFeed(client)
            with pytest.raises(FeedUnavailable) as limit:
                await feed.candles("BTCUSDT", "5m", 100, None)
            assert limit.value.retry_after == 120
            assert limit.value.upstream == (f"http-{status}",)
            with pytest.raises(FeedUnavailable) as cooldown:
                await feed.quote("BTCUSDT")
            assert cooldown.value.upstream == ("cooldown",)
            assert hosts == ["data-api.binance.vision"]

    asyncio.run(exercise())


def test_one_yahoo_poll_for_100_websocket_subscribers(monkeypatch) -> None:
    from uuid import uuid4

    token = mint_access(uuid4(), uuid4(), "fixture-signing-key-for-websocket-tests")
    origin = "https://phase1b.example"
    monkeypatch.setenv("ALLOWED_ORIGINS", origin)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setattr("app.market_api.authenticate_access", lambda _socket, _token: uuid4())
    monkeypatch.setattr("app.market_stream.market_session", lambda _item, _when: MarketSession(status="open"))
    price = Decimal("150.1")
    observation = Observation(price, price, price, datetime.now(UTC), price, price)
    with TestClient(app) as client:
        hub = app.state.market_stream
        quote = AsyncMock(return_value=observation)
        hub.prices.yahoo_observation = quote
        hub.poll_seconds = 600
        with ExitStack() as connections:
            clients = []
            for _ in range(100):
                ws = connections.enter_context(client.websocket_connect("/ws/stream", headers={"Origin": origin}))
                ws.send_json({"op": "auth", "token": token})
                assert ws.receive_json() == {"type": "status", "status": "ready"}
                ws.send_json({"op": "sub", "symbol": "RELIANCE.NS"})
                clients.append(ws)
            assert all(ws.receive_json()["price"] == "150.1" for ws in clients)
            assert len(hub.active) == quote.await_count == 1
            assert len(hub.active["RELIANCE.NS"].listeners) == 100
            for ws in clients:
                ws.close()
            deadline = monotonic() + 3
            while hub.connections and monotonic() < deadline:
                sleep(0.01)
            assert hub.connections == 0
        assert hub.active == {}


def test_market_routes_require_auth_and_disallow_invalid_symbols(monkeypatch) -> None:
    from uuid import uuid4

    from app.authentication import require_user

    client = TestClient(app)
    assert client.get("/api/instruments").status_code == 401
    assert client.get("/api/candles", params={"symbol": "RELIANCE.NS"}).status_code == 401
    monkeypatch.setitem(app.dependency_overrides, require_user, uuid4)
    assert client.get("/api/instruments").status_code == 200
    assert client.get("/api/candles", params={"symbol": "BAD.NS"}).status_code == 404
    assert client.get("/api/candles", params={"symbol": "RELIANCE.NS", "timeframe": "ticks"}).status_code == 422
    monkeypatch.setenv("ALLOWED_ORIGINS", "https://phase1b.example")
    monkeypatch.delenv("DATABASE_URL", raising=False)
    with TestClient(app) as api, pytest.raises(WebSocketDisconnect), api.websocket_connect(
        "/ws/stream", headers={"Origin": "https://unexpected.example"},
    ):
        pass
