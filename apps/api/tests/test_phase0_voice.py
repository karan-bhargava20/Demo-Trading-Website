import asyncio
import json

import httpx
import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.probe_phase0_ai import TTS_MODELS
from app.probe_phase0_voice import (
    EXPECTED,
    ORIGIN,
    REPLY,
    Mode,
    probe,
    run_fixture,
    word_error_rate,
)


def fixture_report(transport: httpx.MockTransport, media_type: str, mode: Mode) -> dict:
    async def run() -> dict:
        async with httpx.AsyncClient(transport=transport) as client:
            return await run_fixture(client, b"fixture", media_type, "fake-or", "fake-groq", mode)

    return asyncio.run(run())


def test_fixture_rejects_foreign_origin_and_unsupported_audio() -> None:
    client = TestClient(probe, base_url=ORIGIN)
    route = "/fixture?mode=provider&seconds=5"
    page = client.get("/")
    assert page.status_code == 200 and page.headers["Cache-Control"] == "no-store"
    assert client.post(route, content=b"audio").status_code == 403
    assert client.post(route, headers={"Origin": ORIGIN}, content=b"audio").status_code == 415
    assert "/fixture" not in app.openapi()["paths"]


def test_fixture_silence_calls_only_groq() -> None:
    def respond(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "api.groq.com"
        return httpx.Response(200, json={
            "segments": [{"text": "Hallucination", "no_speech_prob": 0.9, "avg_logprob": -0.2}],
        })

    result = fixture_report(httpx.MockTransport(respond), "audio/webm", "provider")
    assert result["status"] == "silence"
    assert result["transcript"] == ""


def test_fixture_accepts_valid_intent_and_keeps_transcript_out_of_llm_and_tts(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CLOUDFLARE_ACCOUNT_ID", "a" * 32)
    monkeypatch.setenv("CLOUDFLARE_API_TOKEN", "workers-fixture-token")
    spoken = EXPECTED + " Example additional words."
    speech_models = []

    def respond(request: httpx.Request) -> httpx.Response:
        if request.url.host == "api.groq.com":
            return httpx.Response(200, json={
                "segments": [{"text": spoken, "no_speech_prob": 0.1, "avg_logprob": -0.2}],
            })
        body = json.loads(request.content)
        assert spoken not in request.content.decode()
        if request.url.path.endswith("/completions"):
            assert request.url.host == "api.cloudflare.com"
            assert body["messages"][1]["content"] == EXPECTED
            return httpx.Response(200, json={"choices": [{"message": {"content": REPLY}}]})
        speech_models.append(body["model"])
        assert body["input"] == REPLY
        if body["model"] == TTS_MODELS[0]:
            return httpx.Response(200, json={"error": "simulation"})
        return httpx.Response(200, content=b"audio", headers={
            "Content-Type": "audio/mpeg", "X-Generation-Id": "fixture-id",
        })

    result = fixture_report(httpx.MockTransport(respond), "audio/mp4", "provider")
    assert result["transcript"] == spoken
    assert result["playback"] == "provider" and result["generation_id_present"]
    assert speech_models == list(TTS_MODELS)


def test_fixture_does_not_bypass_missing_action() -> None:
    def respond(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "api.groq.com"
        return httpx.Response(200, json={
            "segments": [{
                "text": "Reliance fifteen minute chart", "no_speech_prob": 0.1, "avg_logprob": -0.2,
            }],
        })

    result = fixture_report(httpx.MockTransport(respond), "audio/webm", "text")
    assert result["status"] == "fixture intent missed"


def test_fixture_word_error_counts_insertions_and_normalizes_timeframe() -> None:
    assert word_error_rate("Show me a 15-minute chart for Reliance.") == 0
    assert word_error_rate("first extra expected", "first expected") == 0.5
