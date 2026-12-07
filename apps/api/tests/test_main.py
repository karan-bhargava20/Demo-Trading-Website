from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


def test_health() -> None:
    assert client.get("/healthz").json() == {"status": "ok"}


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
