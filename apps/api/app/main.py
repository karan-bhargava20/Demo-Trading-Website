from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from pathlib import Path

env_path = Path(__file__).resolve().parents[3] /"secrets" / ".env"
app = FastAPI(title="RiskFree Desk")


@app.get("/healthz")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@app.websocket("/ws/echo")
async def echo(socket: WebSocket) -> None:
    await socket.accept()
    try:
        while True:
            await socket.send_text(await socket.receive_text())
    except WebSocketDisconnect:
        return
