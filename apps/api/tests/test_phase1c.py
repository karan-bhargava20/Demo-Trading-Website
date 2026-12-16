"""Exercise live trading through the API and watcher using disposable PostgreSQL."""

import asyncio
import os
import socket
import subprocess
import sys
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from random import Random
from time import monotonic, perf_counter, sleep
from uuid import UUID, uuid4

import httpx
import psycopg
import pytest
import test_phase1a as phase1a
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

import app.order_watcher as watcher_module
from app.accounts import DISCLAIMER_VERSION
from app.main import app
from app.market_feeds import Candle, FeedUnavailable, Observation
from app.markets import IST, equity_tick, instruments
from app.order_watcher import OrderWatcher, load_registry, recovery_match
from app.pricing import Quote
from app.trading import TradingService
from app.trading_market import TradingMarket
from app.trading_rules import (
    ExecutionMarket,
    OrderInput,
    TradingError,
    charges,
    cost,
    dec,
    round_price,
    rules,
)
from app.trading_store import allocate, cash_delta

pytest_plugins = (phase1a.__name__,)


def venue(symbol: str, price: str, stamp: datetime | None = None) -> ExecutionMarket:
    item = instruments()[symbol]
    price_d = dec(price)
    at = stamp or datetime.now(UTC)
    quote = Quote(bid=price_d, ask=price_d, last=price_d, ts=at, source=item.source, age_ms=0)
    return ExecutionMarket(item, quote, item.tick_size or dec("0.01"), item.lot or dec("0.00001"),
                           fx_rate=Decimal(84) if item.asset == "crypto" else None,
                           fx_at=at if item.asset == "crypto" else None)


@pytest.mark.parametrize(("product", "side", "turnover", "expected"), [
    ("delivery", "buy", 2_900_000, 3444),
    ("intraday", "buy", 5_000_000, 2108),
    ("intraday", "sell", 5_000_000, 3208),
    ("forex", "buy", 8_400_000, 2412),
    ("forex", "sell", 8_400_000, 2404),
    ("forex", "buy", 5_545_000, 1999),
    ("forex", "sell", 5_545_000, 1993),
])
def test_t6_fee_examples(product: str, side: str, turnover: int, expected: int) -> None:
    lines = charges(product, side, turnover)
    assert sum(line.paise for line in lines) == expected
    assert all(line.provenance == ("simulated" if line.name == "Brokerage" else "official") for line in lines)


def test_t6_ticks_yen_crypto_and_config(monkeypatch: pytest.MonkeyPatch) -> None:
    ticks = [("249.99", "0.01"), ("250", "0.05"), ("1000", "0.05"), ("1000.01", "0.10"),
             ("5000", "0.10"), ("5000.01", "0.50"), ("10000", "0.50"), ("10000.01", "1"),
             ("20000", "1"), ("20000.01", "5")]
    assert [(equity_tick(dec(price)), dec(tick)) for price, tick in ticks] == [(dec(tick), dec(tick)) for _, tick in ticks]
    assert round_price(dec("500.02"), dec("0.05"), "buy") == dec("500.05")
    assert round_price(dec("500.02"), dec("0.05"), "sell") == dec("500")
    assert not instruments()["NIFTYBEES.NS"].tradable
    yen = venue("JPYINR=X", "55.4500")
    buy = OrderInput(symbol="JPYINR=X", product="forex", side="buy", quantity=dec("100000"))
    assert cost(buy, yen, market_fill=False).turnover == 5_545_000
    assert yen.inr(dec("0.0250"), buy.quantity) == dec("25")
    btc = venue("BTCUSDT", "60000")
    spot = OrderInput(symbol="BTCUSDT", product="crypto", side="buy", quantity=dec(".01"))
    original = cost(spot, btc, market_fill=False)
    assert original.turnover == 5_045_040 and original.total_fees == 5045
    assert original.fees[0].provenance == "simulated"
    monkeypatch.setitem(rules()["fees"]["crypto"], "fee_pct", dec(".2"))
    assert cost(spot, btc, market_fill=False).total_fees == 10_090
    former = {line.name: line.paise for line in charges("delivery", "buy", 2_900_000)}
    monkeypatch.setitem(rules()["fees"]["equity_delivery"], "exch_pct", dec(".00297"))
    changed = {line.name: line.paise for line in charges("delivery", "buy", 2_900_000)}
    assert {name for name in former if former[name] != changed[name]} == {"Exchange", "GST"}


@pytest.fixture
def trade_client(configured: str, monkeypatch: pytest.MonkeyPatch) -> Iterator[tuple[TestClient, dict, dict]]:
    async def start(self: OrderWatcher) -> None:
        self.loaded = True

    async def snapshot(self: TradingMarket, symbol: str, quote: Quote | None = None, *,
                       historical: bool = False, require_open: bool = True) -> ExecutionMarket:
        if symbol == "NIFTYBEES.NS":
            raise TradingError("SYMBOL_NOT_TRADABLE")
        return venue(symbol, str(quote.last) if quote else ("55.4500" if symbol == "JPYINR=X" else "60000"),
                     quote.ts if quote else None)

    monkeypatch.setattr(OrderWatcher, "start", start)
    monkeypatch.setattr(TradingMarket, "execution", snapshot)
    with TestClient(app) as client:
        session = phase1a.login(client, str(uuid4()))
        monkeypatch.setattr(app.state.order_watcher.market.prices.binance, "watch_streams", lambda symbols: None)
        monkeypatch.setattr(app.state.order_watcher.market.prices.binance, "stream_fresh", lambda symbol: True)
        with psycopg.connect(configured) as owner:
            owner.execute("""
                UPDATE public.profiles SET ui_mode='advanced',onboarding_step=4,disclaimer_version=%s WHERE user_id=%s
                """, (DISCLAIMER_VERSION, session["user"]["user_id"]))
        yield client, session, phase1a.signed_in(session)


def buy_body(**fields: object) -> dict:
    return {"symbol": "BTCUSDT", "product": "crypto", "side": "buy", "quantity": ".01", "no_stop_ack": True, **fields}


def order_headers(headers: dict, key: str | None = None) -> dict:
    return headers | {"Idempotency-Key": key or str(uuid4())}


def assert_account(owner: str, user: str, fills: int) -> None:
    with psycopg.connect(owner) as db:
        check = db.execute("""
            SELECT (SELECT count(*) FROM public.fills WHERE user_id=%s),
                   (SELECT bool_and(w.cash_paise>=0 AND w.cash_paise=(SELECT sum(l.delta_paise)
                        FROM public.ledger l WHERE l.wallet_id=w.id)) FROM public.wallets w WHERE w.user_id=%s)
            """, (user, user)).fetchone()
    assert check == (fills, True)


def test_t3_real_order_api_and_persisted_server_quote(configured: str, trade_client: tuple) -> None:
    client, session, headers = trade_client
    user = session["user"]["user_id"]
    for field in ("price", "fill_price", "executed_price", "last", "bid", "ask", "quote", "fx_rate", "fees",
                  "slippage_bps", "status", "source", "user_id", "wallet_id", "proposal_id", "created_at", "balance"):
        assert client.post("/api/orders", json=buy_body(**{field: "1"}), headers=order_headers(headers)).status_code == 422
    for quantity in ["0", "-1", "NaN", "1e309", "1e9", "100000000000000000000"]:
        assert client.post("/api/orders", json=buy_body(quantity=quantity), headers=order_headers(headers)).status_code == 422
    assert_account(configured, user, 0)
    assert client.get("/api/orders", headers=headers).json() == []

    submission = order_headers(headers, "repeat-1") | {"X-Price": "1"}
    reply = client.post("/api/orders?price=1", json=buy_body(), headers=submission)
    assert reply.status_code == 201, reply.text
    row = reply.json()
    assert row["status"] == "filled" and row["fill"]["price"] == "60006.00"
    assert client.post("/api/orders", json=buy_body(quantity="0.010"), headers=submission).json() == row
    changed = client.post("/api/orders", json=buy_body(quantity=".02"), headers=submission)
    assert changed.status_code == 409 and changed.json()["detail"] == "IDEMPOTENCY_MISMATCH"
    with psycopg.connect(configured) as db:
        assert db.execute("SELECT price,quote_json->>'ask' FROM public.fills WHERE user_id=%s", (user,)).fetchone() == (
            dec("60006"), "60000")
    assert_account(configured, user, 1)


def test_t3_wallet_lock_and_rls(configured: str, trade_client: tuple) -> None:
    client, session, headers = trade_client
    user = session["user"]["user_id"]
    def attempt(_: int):
        return client.post("/api/orders", json=buy_body(quantity=".075"), headers=order_headers(headers))

    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(attempt, range(2)))
    assert sorted(reply.status_code for reply in responses) == [201, 422], [reply.text for reply in responses]
    assert next(reply for reply in responses if not reply.is_success).json()["detail"] == "INSUFFICIENT_FUNDS"
    pending = client.post("/api/orders", json=buy_body(quantity=".001", type="limit", limit_price="59000"),
                          headers=order_headers(headers)).json()
    other = phase1a.signed_in(phase1a.login(client, str(uuid4())))
    assert client.get(f"/api/orders/{pending['id']}", headers=other).status_code == 404
    assert client.post(f"/api/orders/{pending['id']}/cancel", headers=other).status_code == 404
    assert client.get("/api/orders", headers=other).json() == []
    with psycopg.connect(configured) as db:
        notice = db.execute("""
            INSERT INTO public.notifications (user_id,type,payload)
            VALUES (%s,'order_filled','{}') RETURNING id
            """, (user,)).fetchone()
    assert notice is not None
    assert client.post(f"/api/notifications/{notice[0]}/read", headers=other).status_code == 404
    assert client.post(f"/api/notifications/{notice[0]}/read", headers=headers).status_code == 204
    with psycopg.connect(configured) as db, db.transaction():
        db.execute("SET LOCAL ROLE app_user_ops")
        with pytest.raises(psycopg.errors.InsufficientPrivilege), db.transaction():
            db.execute("UPDATE public.wallets SET cash_paise=0")
        with pytest.raises(psycopg.errors.InsufficientPrivilege), db.transaction():
            db.execute("UPDATE public.orders SET status='filled'")
    assert_account(configured, user, 1)


def test_t3_equity_price_band_and_marketable_limits(configured: str, trade_client: tuple) -> None:
    client, session, headers = trade_client
    user = session["user"]["user_id"]
    order = buy_body(symbol="RELIANCE.NS", product="delivery", type="limit", quantity="1")
    rejected = client.post("/api/orders", json=order | {"limit_price": "73000"}, headers=order_headers(headers))
    assert rejected.status_code == 422 and rejected.json()["detail"] == "PRICE_BAND"
    assert_account(configured, user, 0)

    for side, limit in (("buy", "61000"), ("sell", "59000")):
        filled = client.post("/api/orders", json=order | {"side": side, "limit_price": limit},
                             headers=order_headers(headers))
        assert filled.status_code == 201
        assert filled.json()["status"] == "filled"
        assert dec(filled.json()["fill"]["price"]) == dec("60000")

    with psycopg.connect(configured) as db:
        references = db.execute("""
            SELECT price, breakdown->>'reference_price' FROM public.fills WHERE user_id=%s
            """, (user,)).fetchall()
        assert len(references) == 2
        assert all(price == dec(reference) == dec("60000") for price, reference in references)
    assert_account(configured, user, 2)


@pytest.mark.parametrize("message", [{"op": "tick", "symbol": "BTCUSDT", "price": "1"}, {"op": "unknown"}])
def test_t3_market_socket_rejects_client_ticks(configured: str, trade_client: tuple, message: dict[str, str]) -> None:
    client, session, _ = trade_client
    with client.websocket_connect("/ws/stream", headers=phase1a.HEADERS) as socket:
        socket.send_json({"op": "auth", "token": session["access_token"]})
        assert socket.receive_json() == {"type": "status", "status": "ready"}
        socket.send_json(message)
        with pytest.raises(WebSocketDisconnect) as error:
            socket.receive_json()
        assert error.value.code == 1008
    assert_account(configured, session["user"]["user_id"], 0)


def test_t3_fifty_competing_reservations_cannot_overspend(configured: str, trade_client: tuple) -> None:
    _, session, _ = trade_client
    user = UUID(session["user"]["user_id"])
    service = TradingService()
    body = OrderInput.model_validate(buy_body(type="limit", limit_price="59000"))

    def reserve(_: int) -> str:
        try:
            return service.submit(user, body, str(uuid4()), venue("BTCUSDT", "60000"))["status"]
        except TradingError as exc:
            return exc.code

    # Call the service directly so the shared wallet row lock is the only serialization.
    with ThreadPoolExecutor(max_workers=12) as pool:
        outcomes = list(pool.map(reserve, range(50)))
    assert outcomes.count("pending") == 10 and outcomes.count("INSUFFICIENT_FUNDS") == 40
    with psycopg.connect(configured) as db:
        wallet = db.execute("SELECT cash_paise FROM public.wallets WHERE user_id=%s AND status='active'", (user,)).fetchone()
        pending = db.execute("SELECT sum(reserved_paise) FROM public.orders WHERE user_id=%s AND status='pending'",
                             (user,)).fetchone()
        assert wallet and pending and 0 < pending[0] <= wallet[0]
    assert_account(configured, str(user), 0)


def test_t3_preview_normalizes_jpy_and_checks_risk(trade_client: tuple) -> None:
    client, _, headers = trade_client
    order = buy_body(symbol="JPYINR=X", product="forex", quantity="100000", type="limit", limit_price="55.4500")
    preview = client.post("/api/orders/preview", json=order, headers=headers)
    assert preview.status_code == 200, preview.text
    assert preview.json()["quote_per_units"] == 100 and preview.json()["turnover_paise"] == 5_545_000
    assert client.post("/api/orders", json=buy_body(no_stop_ack=False),
                       headers=order_headers(headers)).json()["detail"] == "NO_STOP_ACK_REQUIRED"
    assert client.post("/api/orders/preview", json=order | {"limit_price": "55.4501"},
                       headers=headers).json()["detail"] == "INVALID_TICK"
    assert client.post("/api/orders/preview", json=order | {"symbol": "NIFTYBEES.NS"},
                       headers=headers).json()["detail"] == "SYMBOL_NOT_TRADABLE"


def test_reset_preset_closes_and_archives_wallet(configured: str, trade_client: tuple) -> None:
    client, session, headers = trade_client
    user = session["user"]["user_id"]
    assert client.post("/api/orders", json=buy_body(), headers=order_headers(headers)).status_code == 201
    reset = client.post("/api/wallet/reset", json={"preset_inr": 1, "confirm": True}, headers=headers)
    assert reset.json()["detail"] == "INVALID_PRESET"
    reset = client.post("/api/wallet/reset", json={"preset_inr": 25000, "confirm": True}, headers=headers)
    assert reset.status_code == 200, reset.text
    assert reset.json()["cash_paise"] == 2_500_000
    again = client.post("/api/wallet/reset", json={"preset_inr": 25000, "confirm": True}, headers=headers)
    assert again.json()["detail"] == "RESET_COOLDOWN"
    assert client.get("/api/portfolio", headers=headers).json()["positions"] == []
    with psycopg.connect(configured) as db:
        assert db.execute("SELECT count(*) FROM public.wallets WHERE user_id=%s AND status='archived'",
                          (user,)).fetchone() == (1,)
    assert_account(configured, user, 2)


def test_t2_offline_fill_then_registry_reload(configured: str, trade_client: tuple,
                                             monkeypatch: pytest.MonkeyPatch) -> None:
    client, session, headers = trade_client
    user = session["user"]["user_id"]
    placed = client.post("/api/orders", json=buy_body(type="limit", limit_price="59000"), headers=order_headers(headers))
    assert placed.status_code == 201, placed.text
    assert placed.json()["status"] == "pending"
    hub = app.state.order_watcher
    async def book(symbols: list[str]) -> dict[str, Observation]:
        assert "BTCUSDT" in symbols
        price = dec("58400")
        return {"BTCUSDT": Observation(price, price, price, datetime.now(UTC), price, price)}

    monkeypatch.setattr(hub.market.prices.binance, "book_batch", book)
    asyncio.run(hub.cycle(datetime.now(UTC)))
    history = client.get("/api/orders", headers=headers).json()
    assert history[0]["status"] == "filled" and history[0]["fill"]["price"] == "58405.84"
    assert client.get("/api/notifications", headers=headers).json()[0]["type"] == "order_filled_offline"
    assert not any(str(row["order_id"]) == placed.json()["id"] for row in load_registry()[0])
    asyncio.run(hub.cycle(datetime.now(UTC)))
    assert_account(configured, user, 1)


def test_t2_catchup_blocks_cancel_and_fills_once(configured: str, trade_client: tuple,
                                                 monkeypatch: pytest.MonkeyPatch) -> None:
    client, session, headers = trade_client
    reply = client.post("/api/orders", json=buy_body(type="limit", limit_price="59000"), headers=order_headers(headers))
    assert reply.status_code == 201, reply.text
    order_id = reply.json()["id"]
    user = session["user"]["user_id"]
    stamp = datetime.now(UTC).replace(second=0, microsecond=0) - timedelta(minutes=3)
    with psycopg.connect(configured) as db:
        db.execute("UPDATE public.orders SET created_at=%s WHERE id=%s", (stamp, order_id))
    hub = app.state.order_watcher
    rows, margins = load_registry()
    rows = [row for row in rows if str(row["order_id"]) == order_id]
    hub._replace(rows, margins)
    hub.recovering.update(row["order_id"] for row in rows)
    cancel = f"/api/orders/{order_id}/cancel"
    assert client.post(cancel, headers=headers).json()["detail"] == "CATCH_UP_PENDING"

    async def blocked(*args: object) -> list[Candle]:
        raise FeedUnavailable(("http-451",))

    monkeypatch.setattr(hub.market, "recovery_bars", blocked)
    asyncio.run(hub.cycle(datetime.now(UTC)))
    assert client.get("/api/orders", headers=headers).json()[0]["status"] == "pending"

    async def bars(*args: object) -> list[Candle]:
        return [Candle(time=int(stamp.timestamp()), open=58000, high=60500, low=57600, close=59200, volume=1)]

    monkeypatch.setattr(hub.market, "recovery_bars", bars)
    asyncio.run(hub.recover("BTCUSDT", rows, datetime.now(UTC)))
    asyncio.run(hub.recover("BTCUSDT", rows, datetime.now(UTC)))
    result = client.get("/api/orders", headers=headers).json()[0]
    assert result["status"] == "filled" and result["fill"]["catch_up"] and result["fill"]["price"] == "58005.80"
    assert client.post(cancel, headers=headers).json()["detail"] == "ORDER_ALREADY_FILLED"
    assert_account(configured, user, 1)


def test_candle_gap_and_stop_limit_activation() -> None:
    market = venue("BTCUSDT", "60000")
    bar = Candle(time=int(market.quote.ts.timestamp()), open=56000, high=60500, low=55500, close=59900, volume=10)
    stop = OrderInput(**buy_body(side="sell", type="sl_m", trigger_price="58000"))
    fill, _ = recovery_match(stop, market, bar, False)
    assert fill and fill.price == dec("55994.40")
    stop_limit = OrderInput(**buy_body(side="sell", type="sl", trigger_price="58000", limit_price="57500"))
    fill, activated = recovery_match(stop_limit, market, bar, False)
    assert fill is None and activated
    fill, activated = recovery_match(stop_limit, market, bar, activated)
    assert fill and activated and fill.price == dec("57500.00")


def test_order_gap_releases_reservation_without_a_fill(configured: str, trade_client: tuple,
                                                        monkeypatch: pytest.MonkeyPatch) -> None:
    client, session, headers = trade_client
    order = buy_body(type="sl_m", trigger_price="60100", quantity=".09")
    placed = client.post("/api/orders", json=order, headers=order_headers(headers))
    assert placed.status_code == 201, placed.text
    value = dec("60100") * dec("1.05") * dec(".09") * dec("84") * dec("1.001")
    assert placed.json()["reserved_paise"] == int((value * dec("100.1")).quantize(dec("1")))
    hub = app.state.order_watcher

    async def book(symbols: list[str]) -> dict[str, Observation]:
        price = dec("80000")
        return {"BTCUSDT": Observation(price, price, price, datetime.now(UTC), price, price)}

    monkeypatch.setattr(hub.market.prices.binance, "book_batch", book)
    asyncio.run(hub.cycle(datetime.now(UTC)))
    row = client.get("/api/orders", headers=headers).json()[0]
    assert row["status"] == "cancelled_insufficient_funds" and row["reserved_paise"] == 0
    assert_account(configured, session["user"]["user_id"], 0)


def test_same_candle_bracket_stop_wins(configured: str, trade_client: tuple, monkeypatch: pytest.MonkeyPatch) -> None:
    client, session, headers = trade_client
    placed = client.post("/api/orders", json=buy_body(stop_loss="59000", take_profit="61000"),
                         headers=order_headers(headers))
    assert placed.status_code == 201, placed.text
    hub = app.state.order_watcher
    stamp = datetime.now(UTC).replace(second=0, microsecond=0) - timedelta(minutes=3)
    user = session["user"]["user_id"]
    with psycopg.connect(configured) as db:
        db.execute("UPDATE public.orders SET created_at=%s WHERE user_id=%s AND source='bracket'", (stamp, user))
    rows, _ = load_registry()
    children = [row for row in rows if str(row["user_id"]) == user]
    assert len(children) == 2
    hub._replace(children, [])
    hub.recovering.update(row["order_id"] for row in children)

    async def bars(*args: object) -> list[Candle]:
        return [Candle(time=int(stamp.timestamp()), open=60000, high=62000, low=58500, close=60200, volume=1)]

    monkeypatch.setattr(hub.market, "recovery_bars", bars)
    asyncio.run(hub.recover("BTCUSDT", children, datetime.now(UTC)))
    results = {row["order"]["type"]: row for row in client.get("/api/orders", headers=headers).json()}
    assert results["sl_m"]["status"] == "filled" and results["sl_m"]["fill"]["catch_up"]
    assert results["tp"]["status"] == "cancelled" and results["tp"]["reason"] == "OCO_FILLED"
    assert_account(configured, user, 2)


def test_margin_flip_is_all_or_nothing(configured: str, trade_client: tuple) -> None:
    client, session, headers = trade_client
    body = buy_body(symbol="RELIANCE.NS", product="intraday", side="sell", quantity="10")
    submitted = client.post("/api/orders", json=body, headers=order_headers(headers))
    assert submitted.status_code == 201, submitted.text
    before = client.get("/api/portfolio", headers=headers).json()
    assert before["cash_paise"] == 50_000_000 - submitted.json()["fill"]["fees_paise"]
    assert dec(before["positions"][0]["quantity"]) == -10 and before["margin_used_paise"] > 0
    reject = client.post("/api/orders", json=body | {"side": "buy", "quantity": "100"}, headers=order_headers(headers))
    assert reject.json()["detail"] == "INSUFFICIENT_FUNDS"
    after = client.get("/api/portfolio", headers=headers).json()
    assert after["cash_paise"] == before["cash_paise"] and dec(after["positions"][0]["quantity"]) == -10
    flip = client.post("/api/orders", json=body | {"side": "buy", "quantity": "12"}, headers=order_headers(headers))
    assert flip.status_code == 201, flip.text
    rows = client.get("/api/trades", headers=headers).json()
    assert len(rows) == 2 and sum(row["closed_at"] is not None for row in rows) == 1
    assert dec(client.get("/api/portfolio", headers=headers).json()["positions"][0]["quantity"]) == 2
    assert_account(configured, session["user"]["user_id"], 2)


def test_randomized_margin_round_trips_conserve_cash_without_debiting_margin() -> None:
    generator = Random(807)
    for _ in range(1000):
        quantity = generator.randint(1, 250)
        entry = dec(generator.randrange(25000, 45000)) / 100
        exit_price = entry + dec(generator.randrange(-2500, 2500)) / 100
        side = generator.choice(["buy", "sell"])
        open_order = OrderInput(symbol="RELIANCE.NS", product="intraday", side=side, quantity=quantity)
        open_market = venue(open_order.symbol, str(entry))
        opened = cost(open_order, open_market, market_fill=False)
        initial = allocate(open_order, None, opened, open_market)
        assert cash_delta(open_order, opened, initial) == -opened.total_fees
        assert initial.new_margin > 0
        state = {"quantity": initial.new_qty, "average_price": opened.price, "cost_paise": opened.turnover,
                 "margin_paise": initial.new_margin, "entry_fees_paise": opened.total_fees}
        exit_order = open_order.model_copy(update={"side": "sell" if side == "buy" else "buy"})
        exit_market = venue(exit_order.symbol, str(exit_price))
        settled = cost(exit_order, exit_market, market_fill=False)
        result = allocate(exit_order, state, settled, exit_market)
        delta = cash_delta(exit_order, settled, result)
        expected = int((settled.price - opened.price) * initial.new_qty * 100)
        assert result.new_qty == 0 and result.released_margin == initial.new_margin
        assert delta - opened.total_fees == expected - settled.total_fees - opened.total_fees


def test_idle_watcher_skips_provider_and_database_for_600_cycles(trade_client: tuple,
                                                               monkeypatch: pytest.MonkeyPatch) -> None:
    hub = app.state.order_watcher

    def forbidden(*args: object, **options: object) -> None:
        pytest.fail("Idle watcher attempted upstream or database work")

    monkeypatch.setattr(watcher_module, "load_registry", forbidden)
    monkeypatch.setattr(watcher_module, "save_checkpoints", forbidden)
    monkeypatch.setattr(hub.market.prices.binance, "book_batch", forbidden)
    monkeypatch.setattr(hub.market.prices, "yahoo_observation", forbidden)
    monkeypatch.setattr(hub.market, "recovery_bars", forbidden)
    monkeypatch.setattr(hub.trading, "evaluate", forbidden)
    monkeypatch.setattr(hub.trading, "manage_margin", forbidden)
    now = datetime.now(UTC)

    async def cycles() -> None:
        for second in range(0, 1800, 3):
            await hub.cycle(now + timedelta(seconds=second))
            if os.getenv("PHASE1C_REAL_IDLE") == "1":
                await asyncio.sleep(3)

    started = perf_counter()
    asyncio.run(cycles())
    print(f"Idle watcher: 600 cycles, {perf_counter() - started:.3f} elapsed seconds, 0 provider calls, 0 database calls")
    health = trade_client[0].get("/healthz").json()
    assert health == {"status": "ok", "watcher": "idle", "pending": 0, "last_tick_age_s": None}


def test_randomized_postgres_cash_and_positions_reconcile(configured: str, trade_client: tuple) -> None:
    client, _, _ = trade_client
    generator = Random(1307)
    service = TradingService()
    # Four independent wallets keep the normal 300-order daily limit in force.
    for _ in range(4):
        session = phase1a.login(client, str(uuid4()))
        user = UUID(session["user"]["user_id"])
        with psycopg.connect(configured) as db:
            db.execute("""
                UPDATE public.profiles SET ui_mode='advanced',onboarding_step=4,disclaimer_version=%s WHERE user_id=%s
                """, (DISCLAIMER_VERSION, user))
        expected: dict[str, int] = {"intraday": 0, "delivery": 0}
        fills = 0
        for _ in range(250):
            product = generator.choice(["intraday", "delivery"])
            side = generator.choice(["buy", "sell"])
            quantity = generator.randint(1, 5)
            if product == "delivery" and side == "sell" and quantity > expected[product]:
                side = "buy"
            price = dec(generator.randrange(47500, 52500)) / 100
            market = venue("RELIANCE.NS", str(price))
            order = OrderInput.model_validate({"symbol": market.item.symbol, "product": product,
                                               "side": side, "quantity": quantity, "no_stop_ack": True})
            result = service.submit(user, order, str(uuid4()), market)
            assert result["status"] == "filled"
            expected[product] += quantity if side == "buy" else -quantity
            fills += 1
        with psycopg.connect(configured) as db:
            rows = db.execute("SELECT product,quantity FROM public.positions WHERE user_id=%s", (user,)).fetchall()
            assert dict(rows) == {product: qty for product, qty in expected.items() if qty}
        assert_account(configured, str(user), fills)


@pytest.mark.parametrize("code", ["MARKET_CLOSED", "STALE_FEED", "PRICE_UNAVAILABLE", "FX_UNAVAILABLE"])
def test_order_price_and_market_failures_leave_no_writes(configured: str, trade_client: tuple,
                                                          monkeypatch: pytest.MonkeyPatch, code: str) -> None:
    client, session, headers = trade_client

    async def denied(*args: object, **options: object) -> ExecutionMarket:
        raise TradingError(code, 422 if code == "MARKET_CLOSED" else 503)

    monkeypatch.setattr(app.state.order_watcher.market, "execution", denied)
    result = client.post("/api/orders", json=buy_body(), headers=order_headers(headers))
    assert result.json()["detail"] == code
    assert client.get("/api/orders", headers=headers).json() == []
    assert_account(configured, session["user"]["user_id"], 0)


def test_watcher_expires_day_and_gtc_orders_with_notices(trade_client: tuple) -> None:
    client, _, headers = trade_client
    placed = []
    for validity in ("DAY", "GTC"):
        result = client.post("/api/orders", json=buy_body(type="limit", limit_price="59000", validity=validity),
                             headers=order_headers(headers))
        assert result.status_code == 201, result.text
        placed.append(result.json()["id"])
    hub = app.state.order_watcher
    asyncio.run(hub.cycle(datetime.now(UTC) + timedelta(days=31)))
    rows = {row["id"]: row for row in client.get("/api/orders", headers=headers).json()}
    assert rows[placed[0]]["status"] == "expired"
    assert rows[placed[1]]["status"] == "cancelled" and rows[placed[1]]["reason"] == "GTC_EXPIRED"
    assert len([row for row in client.get("/api/notifications", headers=headers).json()
                if row["type"] == "order_expired"]) == 2


def test_watcher_retries_initial_connection(trade_client: tuple, monkeypatch: pytest.MonkeyPatch) -> None:
    hub = app.state.order_watcher
    hub.loaded = False
    attempts = 0

    def load() -> tuple[list, list]:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise psycopg.OperationalError("Temporary simulated database outage")
        return [], []

    monkeypatch.setattr(watcher_module, "load_registry", load)
    monkeypatch.setitem(rules()["watcher"], "interval_seconds", 0.01)

    async def retry() -> None:
        task = asyncio.create_task(hub.run())
        try:
            async with asyncio.timeout(2):
                while not hub.ready:
                    await asyncio.sleep(0.01)
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    asyncio.run(retry())
    assert attempts == 2


def test_persisted_fill_latency_report(trade_client: tuple) -> None:
    client, _, headers = trade_client
    durations = []
    for _ in range(20):
        started = perf_counter()
        result = client.post("/api/orders", json=buy_body(quantity=".0001"), headers=order_headers(headers))
        durations.append((perf_counter() - started) * 1000)
        assert result.status_code == 201 and result.json()["status"] == "filled"
    print(f"Local persisted fill p95: {sorted(durations)[18]:.1f} ms (20 requests, controlled quotes)")


@pytest.mark.parametrize(("outcome", "at"), [
    ("stop_out", datetime(2026, 12, 9, 14, 20, tzinfo=IST)),
    ("square_off", datetime(2026, 12, 9, 15, 21, tzinfo=IST)),
])
def test_margin_monitor_warns_and_auto_closes(configured: str, trade_client: tuple, monkeypatch: pytest.MonkeyPatch,
                                               outcome: str, at: datetime) -> None:
    client, session, headers = trade_client
    body = buy_body(symbol="RELIANCE.NS", product="intraday", quantity="1")
    reply = client.post("/api/orders", json=body, headers=order_headers(headers))
    assert reply.status_code == 201, reply.text
    hub = app.state.order_watcher
    price = "52000"

    async def mark(symbol: str, **options: object) -> ExecutionMarket:
        return venue(symbol, price)

    monkeypatch.setattr(hub.market, "execution", mark)
    asyncio.run(hub.margin_cycle(at.replace(hour=14, minute=15)))
    assert any(row["type"] == "margin_warning" for row in client.get("/api/notifications", headers=headers).json())
    assert len(client.get("/api/portfolio", headers=headers).json()["positions"]) == 1
    price = "47000" if outcome == "stop_out" else "59900"
    asyncio.run(hub.margin_cycle(at))
    orders = client.get("/api/orders", headers=headers).json()
    assert len(orders) == 2
    entry_id = reply.json()["id"]
    exit_order = next(row for row in orders if row["id"] != entry_id)
    assert exit_order["source"] == outcome and exit_order["status"] == "filled"
    assert exit_order["fill"] is not None
    assert client.get("/api/portfolio", headers=headers).json()["positions"] == []
    entry, = client.get("/api/journal", headers=headers).json()["entries"]
    assert entry["auto_closed"]
    assert_account(configured, session["user"]["user_id"], 2)


def test_t2_uvicorn_process_kill_atomic_rollback_and_three_restarts(configured: str, trade_client: tuple) -> None:
    _, session, headers = trade_client
    user = session["user"]["user_id"]
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    worker = Path(__file__).with_name("trading_worker.py")
    url = f"http://127.0.0.1:{port}"

    def process(mode: str) -> subprocess.Popen:
        return subprocess.Popen([sys.executable, str(worker), str(port), user, mode],
                                env=os.environ | {"PYTHONPATH": str(worker.parents[1])},
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def await_response(client: httpx.Client, child: subprocess.Popen, path: str, status: int) -> None:
        deadline = monotonic() + 16
        while monotonic() < deadline and child.poll() is None:
            try:
                if client.get(path).status_code == status:
                    return
            except httpx.TransportError:
                pass
            sleep(0.05)
        pytest.fail(f"Uvicorn did not serve {path} with HTTP {status}. Process exit code: {child.poll()}")

    def stop(child: subprocess.Popen) -> None:
        if child.poll() is None:
            child.kill()
        child.wait(timeout=8)

    with httpx.Client(base_url=url, timeout=2, headers=headers) as client:
        child = process("quiet")
        try:
            await_response(client, child, "/readyz", 200)
            reply = client.post("/api/orders", json=buy_body(type="limit", limit_price="59000"),
                                headers={"Idempotency-Key": str(uuid4())})
            assert reply.status_code == 201, reply.text
            assert reply.json()["status"] == "pending"
            order_id = reply.json()["id"]
        finally:
            stop(child)
        stamp = datetime.now(UTC).replace(second=0, microsecond=0) - timedelta(minutes=4)
        with psycopg.connect(configured) as db:
            assert db.execute("SELECT status FROM public.orders WHERE id=%s", (order_id,)).fetchone() == ("pending",)
            db.execute("UPDATE public.orders SET created_at=%s WHERE id=%s", (stamp, order_id))
        for mode in ("quiet", "blocked"):
            child = process(mode)
            try:
                await_response(client, child, "/readyz" if mode == "quiet" else "/healthz", 200)
                assert client.get("/api/orders").json()[0]["status"] == "pending"
                if mode == "blocked":
                    assert client.get("/readyz").status_code == 503
            finally:
                stop(child)
        child = process("crash")
        try:
            assert child.wait(timeout=16) == 79
        finally:
            stop(child)
        assert_account(configured, user, 0)
        for _ in range(3):
            child = process("cross")
            try:
                await_response(client, child, "/readyz", 200)
                row = client.get("/api/orders").json()[0]
                assert row["id"] == order_id and row["status"] == "filled"
                assert row["fill"]["catch_up"] and dec(row["fill"]["price"]) == dec("58005.80")
                assert_account(configured, user, 1)
            finally:
                stop(child)
