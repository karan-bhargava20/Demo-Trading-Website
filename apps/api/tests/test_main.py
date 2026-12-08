from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


def test_health() -> None:
    assert client.get("/healthz").json() == {"status": "ok"}


def test_head_health_matches_get_status_and_headers_without_body() -> None:
    get_response = client.get("/healthz")
    head_response = client.head("/healthz")
    assert head_response.status_code == get_response.status_code == 200
    assert head_response.headers["content-type"] == get_response.headers["content-type"]
    assert head_response.headers["content-length"] == get_response.headers["content-length"]
    assert head_response.content == b""


def test_websocket_echo() -> None:
    with client.websocket_connect("/ws/echo") as socket:
        socket.send_text("ping")
        assert socket.receive_text() == "ping"


def test_support_rejects_client_supplied_owner() -> None:
    response = client.post(
        "/api/support",
        json={"category": "Report", "message": "Example", "user_id": "other"},
    )
    assert response.status_code == 422


def test_support_reports_missing_database(monkeypatch) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    response = client.post(
        "/api/support", json={"category": "Report", "message": "Example"}
    )
    assert response.status_code == 503
