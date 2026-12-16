"""Phase 2 journal, analytics and isolated execution gates."""

import io
import json
from datetime import UTC, datetime, timedelta
from uuid import uuid4
from zipfile import ZipFile

import psycopg
import pytest
import test_phase1a as phase1a
from test_phase1c import buy_body, order_headers

from app.analytics import Outcome, summarize
from app.market_feeds import Candle
from app.privacy import build_export

pytest_plugins = ("test_phase1a", "test_phase1c")


def test_journal_auto_logs_once_and_keeps_reflections_private(configured: str, trade_client: tuple) -> None:
    client, session, headers = trade_client
    user = session["user"]["user_id"]
    buy = client.post("/api/orders", json=buy_body(), headers=order_headers(headers))
    assert buy.status_code == 201, buy.text
    trades = client.get("/api/trades", headers=headers).json()
    trade_id = trades[0]["id"]
    assert not client.get("/api/journal", headers=headers).json()["entries"]
    assert client.post("/api/journal", json={"trade_id": trade_id}, headers=headers).status_code == 404
    for quantity in (".005", ".005"):
        result = client.post("/api/orders", json=buy_body(side="sell", quantity=quantity), headers=order_headers(headers))
        assert result.status_code == 201, result.text
    listed = client.get("/api/journal", headers=headers)
    assert listed.headers["cache-control"] == "no-store"
    entry, = listed.json()["entries"]
    assert entry["trade_id"] == trade_id
    assert not entry["auto_closed"]
    assert client.post("/api/journal", json={"trade_id": trade_id}, headers=headers).json()["id"] == entry["id"]
    path = f"/api/journal/{entry['id']}"
    assert client.patch(path, json={"notes": "Review", "tags": ["AUTO_CLOSED"]}, headers=headers).status_code == 422
    assert client.patch(path, json={"notes": "a\x00b", "tags": []}, headers=headers).status_code == 422
    assert client.patch(path, json={"notes": "Review", "tags": [], "trade_id": str(uuid4())}, headers=headers).status_code == 422
    assert client.patch(path, json={"notes": "Wait for my plan.", "tags": ["FOMO", "NO_PLAN"]},
                        headers=headers).json()["notes"] == "Wait for my plan."
    other = phase1a.signed_in(phase1a.login(client, f"journal-other-{uuid4()}"))
    assert not client.get("/api/journal", headers=other).json()["entries"]
    assert client.patch(path, json={"notes": "", "tags": []}, headers=other).status_code == 404
    assert client.post("/api/journal", json={"trade_id": trade_id}, headers=other).status_code == 404
    with psycopg.connect(configured) as db:
        ticket = db.execute("INSERT INTO public.data_requests (user_id) VALUES (%s) RETURNING id", (user,)).fetchone()
        assert ticket is not None
    build_export(user, ticket[0])
    with psycopg.connect(configured) as db:
        export = db.execute("SELECT archive FROM public.data_requests WHERE id=%s", ticket).fetchone()
        assert export is not None and export[0]
        with ZipFile(io.BytesIO(export[0])) as archive:
            (exported,) = json.loads(archive.read("journal.json"))
            assert exported["trade_id"] == trade_id
            assert exported["tags"] == ["FOMO", "NO_PLAN"]
        db.execute("DELETE FROM public.trades WHERE id=%s AND user_id=%s", (trade_id, user))
        assert db.execute("SELECT id FROM public.journal_entries WHERE id=%s", (entry["id"],)).fetchone() is None


@pytest.mark.parametrize(("values", "wins", "losses", "drawdown", "expectancy"), [
    ([100, -50, 25, -200], 2, 2, 225, -31),
    ([-100, -50, 0], 0, 2, 150, -50),
    ([20, 30, -10, 50], 3, 1, 10, 23),
])
def test_analytics_matches_hand_calculated_portfolios(values: list[int], wins: int, losses: int,
                                                     drawdown: int, expectancy: int) -> None:
    now = datetime(2026, 12, 15, 12, tzinfo=UTC)
    data = [Outcome(now, amount, ("NO_PLAN",) if index == 1 else ()) for index, amount in enumerate(values)]
    result = summarize(data, now)
    assert (result.wins, result.losses, result.max_drawdown_paise, result.expectancy_paise) == (
        wins, losses, drawdown, expectancy)
    assert result.weekly_mistakes == {"NO_PLAN": 1}
    assert result.current_rule_streak == result.longest_rule_streak == len(values) - 2


def test_replay_cursor_and_wallet_stay_isolated(configured: str, trade_client: tuple,
                                               monkeypatch: pytest.MonkeyPatch) -> None:
    client, session, headers = trade_client
    user = session["user"]["user_id"]
    start = datetime(2026, 12, 15, 5, tzinfo=UTC)
    bars = [Candle(time=int((start + timedelta(minutes=i)).timestamp()), open=100+i,
                   high=102+i, low=99+i, close=101+i, volume=1) for i in range(28)]

    async def fixture(*_args: object) -> tuple[list[Candle], dict[str, str], dict[str, str]]:
        return bars, {}, {}

    monkeypatch.setattr("app.replay.price_snapshot", fixture)
    made = client.post("/api/replay/sessions", json={"symbol": "RELIANCE.NS"}, headers=headers)
    assert made.status_code == 201, made.text
    replay = made.json()
    path = f"/api/replay/sessions/{replay['id']}"
    seen = client.get(f"{path}/candles?replay_timestamp=2100-01-01", headers=headers)
    assert len(seen.json()["candles"]) == 20
    assert seen.json()["candles"][-1]["time"] == bars[19].time
    tampered = client.post(f"{path}/advance", json={"replay_timestamp": "2100-01-01"}, headers=headers)
    assert tampered.status_code == 422
    market_order = buy_body(symbol="RELIANCE.NS", product="delivery", quantity="1")
    queued = client.post(f"{path}/orders", json=market_order, headers=order_headers(headers, "fixture-replay-buy"))
    assert queued.status_code == 201, queued.text
    same = client.post(f"{path}/orders", json=market_order, headers=order_headers(headers, "fixture-replay-buy"))
    assert same.json()["id"] == queued.json()["id"]
    assert client.post(f"{path}/orders", json=market_order | {"price": 1}, headers=order_headers(headers)).status_code == 422
    other = phase1a.signed_in(phase1a.login(client, f"replay-other-{uuid4()}"))
    assert client.get(f"{path}/candles", headers=other).status_code == 404
    stepped = client.post(f"{path}/advance", json={}, headers=headers).json()
    assert stepped["candles"][-1]["time"] == bars[20].time
    assert len(stepped["candles"]) == 1
    assert len(client.get(f"{path}/candles", headers=headers).json()["candles"]) == 21
    assert stepped["session"]["wallet"]["cash_paise"] < 50_000_000
    fill = stepped["session"]["orders"][0]
    assert fill["status"] == "filled" and bars[20].open <= float(fill["price"]) < bars[20].close
    sell = client.post(f"{path}/orders", json=market_order | {"side": "sell"}, headers=order_headers(headers))
    assert sell.status_code == 201, sell.text
    assert client.post(f"{path}/advance", json={}, headers=headers).status_code == 200
    assert client.get("/api/analytics", headers=headers).json()["outcomes"] == 0
    assert client.get("/api/analytics?include_replay=true", headers=headers).json()["outcomes"] == 1
    assert client.get("/healthz").json()["pending"] == 0
    opened = client.post("/api/usage/learning", json={"feature": "replay"}, headers=headers)
    selected = client.post("/api/usage/chart", json={"event": "chart_type_changed", "value": "point_figure"}, headers=headers)
    assert opened.status_code == selected.status_code == 204
    with psycopg.connect(configured) as db:
        assert db.execute("SELECT cash_paise FROM public.wallets WHERE user_id=%s", (user,)).fetchone() == (50_000_000,)
        assert db.execute("SELECT count(*) FROM public.orders WHERE user_id=%s", (user,)).fetchone() == (0,)
        assert db.execute("SELECT count(*) FROM public.replay_fills WHERE user_id=%s", (user,)).fetchone() == (2,)
        assert db.execute("""
            SELECT feature_key,event FROM public.usage_events WHERE user_id=%s AND feature_key IN ('chart','replay')
            ORDER BY feature_key
        """, (user,)).fetchall() == [("chart", "chart_type_changed"), ("replay", "opened")]
        ticket = db.execute("INSERT INTO public.data_requests (user_id) VALUES (%s) RETURNING id", (user,)).fetchone()
        assert ticket is not None
    build_export(user, ticket[0])
    with psycopg.connect(configured) as db:
        export = db.execute("SELECT archive FROM public.data_requests WHERE id=%s", ticket).fetchone()
        assert export is not None and export[0]
        with ZipFile(io.BytesIO(export[0])) as archive:
            replay_export = json.loads(archive.read("replay.json"))
            assert len(replay_export["fills"]) == 2
            assert "candle_snapshot" not in replay_export["sessions"][0]
        db.execute("DELETE FROM public.users WHERE id=%s", (user,))
        assert db.execute("SELECT count(*) FROM public.replay_sessions WHERE user_id=%s", (user,)).fetchone() == (0,)


@pytest.mark.parametrize("on_entry", [False, True])
def test_replay_same_candle_bracket_prefers_the_stop(
    trade_client: tuple, monkeypatch: pytest.MonkeyPatch, on_entry: bool,
) -> None:
    client, _, headers = trade_client
    start = datetime(2026, 12, 15, 5, tzinfo=UTC)
    crossing = 20 if on_entry else 21
    bars = [Candle(time=int((start + timedelta(minutes=i)).timestamp()), open=100,
                   high=101 if i < crossing else 111, low=99 if i < crossing else 89, close=100, volume=1)
            for i in range(25)]

    async def fixture(*_args: object) -> tuple[list[Candle], dict[str, str], dict[str, str]]:
        return bars, {}, {}

    monkeypatch.setattr("app.replay.price_snapshot", fixture)
    session = client.post("/api/replay/sessions", json={"symbol": "RELIANCE.NS"}, headers=headers).json()
    path = f"/api/replay/sessions/{session['id']}"
    order = buy_body(symbol="RELIANCE.NS", product="delivery", quantity="1", stop_loss="95", take_profit="105")
    assert client.post(f"{path}/orders", json=order, headers=order_headers(headers)).status_code == 201
    if not on_entry:
        assert client.post(f"{path}/advance", json={}, headers=headers).status_code == 200
    stepped = client.post(f"{path}/advance", json={}, headers=headers).json()["session"]
    assert not stepped["positions"]
    orders = {row["body"]["type"]: row for row in stepped["orders"]}
    assert orders["sl_m"]["status"] == "filled"
    assert orders["tp"]["status"] == "cancelled"
    assert orders["tp"]["reason"] == "OCO_FILLED"


def test_replay_manual_close_retires_old_bracket(trade_client: tuple, monkeypatch: pytest.MonkeyPatch) -> None:
    client, _, headers = trade_client
    start = datetime(2026, 12, 15, 5, tzinfo=UTC)
    bars = [Candle(time=int((start + timedelta(minutes=i)).timestamp()), open=100,
                   high=101, low=99, close=100, volume=1) for i in range(25)]

    async def fixture(*_args: object) -> tuple[list[Candle], dict[str, str], dict[str, str]]:
        return bars, {}, {}

    monkeypatch.setattr("app.replay.price_snapshot", fixture)
    session = client.post("/api/replay/sessions", json={"symbol": "RELIANCE.NS"}, headers=headers).json()
    path = f"/api/replay/sessions/{session['id']}"
    order = buy_body(symbol="RELIANCE.NS", product="delivery", quantity="1", stop_loss="95", take_profit="105")
    assert client.post(f"{path}/orders", json=order, headers=order_headers(headers)).status_code == 201
    assert client.post(f"{path}/advance", json={}, headers=headers).status_code == 200
    sell = buy_body(symbol="RELIANCE.NS", product="delivery", side="sell", quantity="1")
    assert client.post(f"{path}/orders", json=sell, headers=order_headers(headers)).status_code == 201
    state = client.post(f"{path}/advance", json={}, headers=headers).json()["session"]
    assert not state["positions"]
    assert {row["reason"] for row in state["orders"] if row["status"] == "cancelled"} == {"POSITION_CLOSED"}
    assert len([row for row in state["orders"] if row["status"] == "cancelled"]) == 2
