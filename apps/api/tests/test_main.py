from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


def test_health() -> None:
    assert client.get("/healthz").json() == {"status": "ok"}


def test_websocket_echo() -> None:
    with client.websocket_connect("/ws/echo") as socket:
        socket.send_text("ping")
        assert socket.receive_text() == "ping"
