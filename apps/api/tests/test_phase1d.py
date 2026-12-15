"""Integration checks for Phase 1D account privacy and order safeguards."""

import io
import json
from collections.abc import Iterator
from decimal import Decimal
from time import time
from uuid import uuid4
from zipfile import ZipFile

import jwt
import psycopg
import pytest
import test_phase1a as phase1a
from fastapi.testclient import TestClient
from test_phase1c import buy_body, order_headers, venue

from app.accounts import DISCLAIMER_VERSION
from app.authentication import allowed_web_origins
from app.main import app
from app.order_watcher import OrderWatcher
from app.pricing import Quote
from app.privacy_ops import (
    apply_markers,
    expire_inactive,
    grants_match,
    snapshot_markers,
)
from app.trading_market import TradingMarket
from app.trading_rules import ExecutionMarket

pytest_plugins = ("test_phase1a",)


def google_credential(subject: str, *, older: int = 0) -> str:
    return jwt.encode({"sub": subject, "aud": "fixture-client", "email": "phase1d@example.test",
                       "iat": int(time()) - older}, phase1a.SECRET, algorithm="HS256")


@pytest.fixture
def privacy_client(configured: str, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    def verify(credential: str, audience: str) -> tuple[str, dict[str, object]]:
        return "verified", jwt.decode(credential, phase1a.SECRET, algorithms=["HS256"], audience=audience)

    async def start(hub: OrderWatcher) -> None:
        hub.loaded = True

    async def execution(self: TradingMarket, symbol: str, quote: Quote | None = None, *,
                        historical: bool = False, require_open: bool = True) -> ExecutionMarket:
        return venue(symbol, "60000")

    monkeypatch.setattr("app.privacy.verify_google_claims", verify)
    monkeypatch.setattr(OrderWatcher, "start", start)
    monkeypatch.setattr(TradingMarket, "execution", execution)
    with TestClient(app) as client:
        yield client


def test_export_checks_subject_freshness_scope_and_retention(configured: str, privacy_client: TestClient) -> None:
    subject, other = str(uuid4()), str(uuid4())
    session = phase1a.login(privacy_client, subject, email="phase1d-export@example.test")
    headers = phase1a.signed_in(session)
    other_headers = phase1a.signed_in(phase1a.login(privacy_client, other, email="phase1d-other@example.test"))
    assert privacy_client.post("/api/me/consents/privacy", headers=headers, json={"version": "2026-12-09"}).status_code == 204
    for invalid in (google_credential(other), google_credential(subject, older=601)):
        refused = privacy_client.post("/api/me/export", headers=headers, json={"credential": invalid})
        assert refused.status_code == 403 and refused.json()["detail"] == "GOOGLE_REAUTH_REQUIRED"
    data = {"credential": google_credential(subject)}
    requested = privacy_client.post("/api/me/export", headers=headers, json=data)
    assert requested.status_code == 202, requested.text
    request_id = requested.json()["id"]
    assert privacy_client.get("/api/me/export", headers=headers).json()["status"] == "ready"
    assert privacy_client.post("/api/me/export", headers=headers, json=data).status_code == 429
    path = f"/api/me/export/{request_id}/file"
    assert privacy_client.get(path, headers=other_headers).status_code == 404
    result = privacy_client.get(path, headers=headers)
    assert result.status_code == 200 and result.headers["Cache-Control"] == "no-store"
    with ZipFile(io.BytesIO(result.content)) as bundle:
        profile = json.loads(bundle.read("profile.json"))
        assert profile["email"] == "phase1d-export@example.test"
        assert json.loads(bundle.read("ledger.json"))[0]["delta_paise"] == 50_000_000
        assert json.loads(bundle.read("consents.json"))[0]["type"] == "privacy"
        assert all(b"phase1d-other@example.test" not in bundle.read(name) for name in bundle.namelist())
        assert all(b"refresh_hash" not in bundle.read(name) for name in bundle.namelist())
        assert {"wallets.csv", "orders.csv", "fills.csv", "trades.csv", "ledger.csv"} <= set(bundle.namelist())
    with psycopg.connect(configured) as db:
        assert grants_match(db)
        db.execute("UPDATE public.data_requests SET expires_at=now()-interval '1 second' WHERE id=%s", (request_id,))
        db.execute("SELECT public.fn_privacy_retention()")
        assert db.execute("SELECT archive IS NULL FROM public.data_requests WHERE id=%s", (request_id,)).fetchone() == (True,)
    assert privacy_client.get(path, headers=headers).status_code == 404


def test_deletion_revokes_sessions_and_cancels_orders_then_restores_or_purges(
    configured: str, privacy_client: TestClient,
) -> None:
    subject = str(uuid4())
    session = phase1a.login(privacy_client, subject)
    user = session["user"]["user_id"]
    headers = phase1a.signed_in(session)
    credential = google_credential(subject)
    with psycopg.connect(configured) as db:
        db.execute("""
            UPDATE public.profiles SET ui_mode='advanced',onboarding_step=4,disclaimer_version=%s WHERE user_id=%s
            """, (DISCLAIMER_VERSION, user))
    order = privacy_client.post("/api/orders", headers=order_headers(headers),
                                json=buy_body(type="limit", limit_price="59000"))
    assert order.status_code == 201 and order.json()["status"] == "pending"
    assert privacy_client.get("/healthz").json()["pending"] == 1
    assert privacy_client.post("/api/me/consents/privacy", headers=headers, json={"version": "2026-12-09"}).status_code == 204
    deleted = privacy_client.request("DELETE", "/api/me", headers=headers,
                                     json={"confirm": True, "credential": credential})
    assert deleted.status_code == 204, deleted.text
    assert privacy_client.get("/healthz").json()["pending"] == 0
    assert privacy_client.get("/api/me", headers=headers).status_code == 401
    with psycopg.connect(configured) as db:
        assert db.execute("SELECT status FROM public.orders WHERE id=%s", (order.json()["id"],)).fetchone() == ("cancelled",)
        assert db.execute("""
            SELECT count(*) FROM public.deletion_ledger l JOIN public.users u
            ON l.user_hash=public.fn_deletion_marker(u.deletion_key) WHERE u.id=%s
            """, (user,)).fetchone() == (1,)
    refused = privacy_client.post("/api/auth/google", headers=phase1a.HEADERS, json={"credential": credential})
    assert refused.status_code == 409 and refused.json()["detail"] == "ACCOUNT_DELETION_PENDING"
    restored = privacy_client.post("/api/auth/google", headers=phase1a.HEADERS,
                                   json={"credential": credential, "restore": True})
    assert restored.status_code == 200 and restored.json()["user"]["user_id"] == user
    new_headers = phase1a.signed_in(restored.json())
    assert privacy_client.request("DELETE", "/api/me", headers=new_headers,
                                  json={"confirm": True, "credential": credential}).status_code == 204
    with psycopg.connect(configured) as db:
        marker = db.execute("SELECT public.fn_deletion_marker(deletion_key) FROM public.users WHERE id=%s", (user,)).fetchone()
        db.execute("UPDATE public.users SET deleted_at=now()-interval '31 days' WHERE id=%s", (user,))
        db.execute("SELECT public.fn_privacy_retention()")
        assert db.execute("SELECT 1 FROM public.users WHERE id=%s", (user,)).fetchone() is None
        assert marker and db.execute("SELECT 1 FROM public.deletion_ledger WHERE user_hash=%s", marker).fetchone() == (1,)
        assert db.execute("SELECT count(*) FROM public.consent_proofs WHERE type='privacy'").fetchone()[0] > 0


def test_risk_acknowledgement_and_hard_cap(configured: str, privacy_client: TestClient) -> None:
    session = phase1a.login(privacy_client, str(uuid4()))
    user = session["user"]["user_id"]
    headers = phase1a.signed_in(session)
    with psycopg.connect(configured) as db:
        db.execute("UPDATE public.profiles SET onboarding_step=4,disclaimer_version=%s WHERE user_id=%s",
                   (DISCLAIMER_VERSION, user))
    over_one = buy_body(stop_loss="50000")
    cases = [
        (over_one, "RISK_ACK_REQUIRED"),
        (buy_body(no_stop_ack=False), "NO_STOP_ACK_REQUIRED"),
        (over_one | {"quantity": "0.08", "risk_ack": True}, "RISK_LIMIT_EXCEEDED"),
    ]
    for body, expected in cases:
        rejected = privacy_client.post("/api/orders", headers=order_headers(headers), json=body)
        assert rejected.json()["detail"] == expected
    placed = privacy_client.post("/api/orders", headers=order_headers(headers), json=over_one | {"risk_ack": True})
    assert placed.status_code == 201, placed.text
    with psycopg.connect(configured) as db:
        found = db.execute("SELECT kind,risk_pct,equity_paise FROM public.risk_acks WHERE user_id=%s", (user,)).fetchone()
        assert found and found[0] == "over_1pct" and 1 < found[1] <= 10 and found[2] == 50_000_000


def test_size_preview_uses_server_quote_and_creates_no_order(configured: str, privacy_client: TestClient) -> None:
    session = phase1a.login(privacy_client, str(uuid4()))
    user = session["user"]["user_id"]
    headers = phase1a.signed_in(session)
    with psycopg.connect(configured) as db:
        db.execute("UPDATE public.profiles SET onboarding_step=4,disclaimer_version=%s WHERE user_id=%s",
                   (DISCLAIMER_VERSION, user))
    body = buy_body(stop_loss="50000")
    del body["quantity"]
    estimate = privacy_client.post("/api/orders/size", headers=headers, json=body)
    assert estimate.status_code == 200, estimate.text
    prices = estimate.json()
    assert Decimal(prices["suggested_quantity"]) > 0
    assert Decimal("0.99") <= Decimal(prices["risk_pct"]) <= 1
    assert privacy_client.post("/api/orders/size", headers=headers, json=body | {"price": "1"}).status_code == 422
    assert privacy_client.get("/api/orders", headers=headers).json() == []


def test_inactivity_and_deletion_ledger_replay(configured: str, privacy_client: TestClient) -> None:
    inactive = phase1a.login(privacy_client, str(uuid4()))["user"]["user_id"]
    active = phase1a.login(privacy_client, str(uuid4()))["user"]["user_id"]
    with psycopg.connect(configured) as db:
        db.execute("UPDATE public.users SET last_login=now()-interval '19 months' WHERE id=%s", (inactive,))
        db.execute("SELECT public.fn_privacy_retention()")
        assert db.execute("SELECT 1 FROM public.notifications WHERE user_id=%s AND type='account_inactive'",
                          (inactive,)).fetchone() == (1,)
        db.execute("UPDATE public.users SET inactivity_notice_at=now()-interval '1 month' WHERE id=%s", (inactive,))
    assert expire_inactive(configured) == (1, 0)
    with psycopg.connect(configured) as db:
        assert db.execute("SELECT deleted_at IS NOT NULL FROM public.users WHERE id=%s", (inactive,)).fetchone() == (True,)
        snapshot = snapshot_markers(db)
        # Simulate the account row from a backup predating the deletion.
        db.execute("UPDATE public.users SET deleted_at=NULL WHERE id=%s", (inactive,))
        assert apply_markers(db, snapshot["markers"]) == 1
        assert db.execute("SELECT 1 FROM public.users WHERE id=%s", (inactive,)).fetchone() is None
        assert db.execute("SELECT 1 FROM public.users WHERE id=%s", (active,)).fetchone() == (1,)


def test_stale_watcher_fails_readiness_and_pingers_still_work(
    privacy_client: TestClient, caplog: pytest.LogCaptureFixture,
) -> None:
    hub = app.state.order_watcher
    hub.last_cycle_at = hub.started
    assert privacy_client.get("/readyz").status_code == 200
    healthy = privacy_client.head("/readyz")
    assert healthy.status_code == 200
    assert not healthy.content
    assert healthy.headers["Cache-Control"] == "no-store"
    assert "X-Readiness-Reason" not in healthy.headers
    hub.loaded = False
    starting = privacy_client.head("/readyz")
    assert starting.status_code == 503
    assert starting.headers["X-Readiness-Reason"] == "watcher_not_ready"
    assert "reason=watcher_stale" not in caplog.text
    hub.loaded = True
    hub.last_cycle_at -= 91
    stale_body = privacy_client.get("/readyz")
    assert stale_body.status_code == 503
    assert stale_body.json() == {"ready": False}
    assert stale_body.headers["X-Readiness-Reason"] == "watcher_stale"
    stale = privacy_client.head("/readyz")
    assert stale.status_code == 503
    assert not stale.content
    assert stale.headers["Cache-Control"] == "no-store"
    assert stale.headers["X-Readiness-Reason"] == "watcher_stale"
    assert "reason=watcher_stale" in caplog.text
    health = privacy_client.get("/healthz")
    assert health.json()["watcher_heartbeat"] == "stale"
    assert health.headers["X-Content-Type-Options"] == "nosniff"
    assert privacy_client.head("/healthz").status_code == 200


def test_allowed_origins_require_an_exact_web_origin(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ALLOWED_ORIGINS", "*,http://external.example,https://*.example,https://valid.example/path,"
                       "https://valid.example,http://localhost:5173,https://key@invalid.example")
    assert allowed_web_origins() == ["https://valid.example", "http://localhost:5173"]
