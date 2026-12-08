from hashlib import sha256

import pytest
from fastapi.testclient import TestClient
from google.auth.exceptions import InvalidValue, TransportError

from app import probe_google
from app.main import app

client = TestClient(app)
PATH = "/api/phase0/google-verify"
ORIGIN = {"Origin": probe_google.PAGES_ORIGIN}


@pytest.fixture(autouse=True)
def reset_probe_rate_limit() -> None:
    probe_google.limiter.reset()


def test_probe_unavailable_in_production(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PHASE0_GOOGLE_PROBE", "1")
    monkeypatch.setenv("APP_ENV", "production")
    assert client.post(PATH, headers=ORIGIN, content="fixture").status_code == 404


def test_probe_rejects_other_origin(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PHASE0_GOOGLE_PROBE", "1")
    monkeypatch.setenv("APP_ENV", "staging")
    assert client.post(PATH, content="fixture").status_code == 403


def test_empty_probe_can_compare_audience_without_a_credential(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PHASE0_GOOGLE_PROBE", "1")
    monkeypatch.setenv("APP_ENV", "staging")
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "fixture-audience")
    headers = ORIGIN | {"X-Phase0-Audience-SHA256": sha256(b"fixture-audience").hexdigest()}
    assert client.post(PATH, headers=headers).json() == {"status": "audience_matches"}
    headers["X-Phase0-Audience-SHA256"] = sha256(b"wrong-audience").hexdigest()
    assert client.post(PATH, headers=headers).status_code == 409


def test_probe_returns_status_without_echoing_credential(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PHASE0_GOOGLE_PROBE", "1")
    monkeypatch.setenv("APP_ENV", "staging")
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "fixture-audience")
    monkeypatch.setattr(
        probe_google, "verify_credential",
        lambda credential, audience: (
            "verified" if (credential, audience) == ("fixture", "fixture-audience")
            else "GOOGLE_TOKEN_INVALID"
        ),
    )
    response = client.post(PATH, headers=ORIGIN, content="fixture")
    assert response.status_code == 200
    assert response.json() == {"status": "verified"}
    rejected = client.post(PATH, headers=ORIGIN, content="wrong")
    assert rejected.status_code == 401
    assert "wrong" not in rejected.text


@pytest.mark.parametrize(("claims", "expected"), [
    ({"aud": "other-client", "email_verified": True, "sub": "fixture"}, "GOOGLE_AUDIENCE_MISMATCH"),
    ({"aud": "fixture-audience", "email_verified": False, "sub": "fixture"}, "GOOGLE_IDENTITY_UNVERIFIED"),
    ({"aud": "fixture-audience", "email_verified": True, "sub": "fixture"}, "verified"),
])
def test_verified_claims_require_the_configured_audience_and_identity(
    monkeypatch: pytest.MonkeyPatch, claims: dict[str, object], expected: str,
) -> None:
    monkeypatch.setattr(probe_google, "verify_oauth2_token", lambda *_: claims)
    assert probe_google.verify_credential("fixture", "fixture-audience") == expected


@pytest.mark.parametrize(("error", "status", "detail"), [
    (InvalidValue("private error"), 401, "GOOGLE_TOKEN_INVALID"),
    (TransportError("private error"), 503, "GOOGLE_KEYS_UNAVAILABLE"),
])
def test_probe_reports_safe_errors_without_provider_details(
    monkeypatch: pytest.MonkeyPatch, error: Exception, status: int, detail: str,
) -> None:
    monkeypatch.setenv("PHASE0_GOOGLE_PROBE", "1")
    monkeypatch.setenv("APP_ENV", "staging")
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "fixture-audience")

    def fail(*_args: object) -> None:
        raise error

    monkeypatch.setattr(probe_google, "verify_oauth2_token", fail)
    response = TestClient(app).post(PATH, headers=ORIGIN, content="fixture")
    assert response.status_code == status
    assert response.json() == {"detail": detail}
