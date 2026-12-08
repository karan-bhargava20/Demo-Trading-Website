import pytest
from fastapi.testclient import TestClient

from app import probe_google
from app.main import app

client = TestClient(app)
PATH = "/api/phase0/google-verify"
ORIGIN = {"Origin": probe_google.PAGES_ORIGIN}


def test_probe_unavailable_in_production(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PHASE0_GOOGLE_PROBE", "1")
    monkeypatch.setenv("APP_ENV", "production")
    assert client.post(PATH, headers=ORIGIN, content="fixture").status_code == 404


def test_probe_rejects_other_origin(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PHASE0_GOOGLE_PROBE", "1")
    monkeypatch.setenv("APP_ENV", "staging")
    assert client.post(PATH, content="fixture").status_code == 403


def test_probe_returns_status_without_echoing_credential(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PHASE0_GOOGLE_PROBE", "1")
    monkeypatch.setenv("APP_ENV", "staging")
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "fixture-audience")
    monkeypatch.setattr(
        probe_google, "credential_verified",
        lambda credential, audience: (credential, audience) == ("fixture", "fixture-audience"),
    )
    response = client.post(PATH, headers=ORIGIN, content="fixture")
    assert response.status_code == 200
    assert response.json() == {"status": "verified"}
    rejected = client.post(PATH, headers=ORIGIN, content="wrong")
    assert rejected.status_code == 401
    assert "wrong" not in rejected.text
