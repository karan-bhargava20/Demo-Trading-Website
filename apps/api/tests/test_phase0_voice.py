import json

import httpx
from fastapi.testclient import TestClient

from app.main import app
from app.probe_phase0_ai import TTS_MODELS
from app.probe_phase0_voice import (
    EXPECTED,
    ORIGIN,
    REPLY,
    probe,
    run_fixture,
    word_error_rate,
)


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

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        result = run_fixture(client, b"fixture", "audio/webm", "fake-or", "fake-groq", "provider")
    assert result["status"] == "silence"
    assert result["transcript"] == ""


def test_fixture_accepts_valid_intent_and_keeps_transcript_out_of_llm_and_tts() -> None:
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
            assert body["messages"][1]["content"] == EXPECTED
            return httpx.Response(200, json={"choices": [{"message": {"content": REPLY}}]})
        speech_models.append(body["model"])
        assert body["input"] == REPLY
        if body["model"] == TTS_MODELS[0]:
            return httpx.Response(200, json={"error": "simulation"})
        return httpx.Response(200, content=b"audio", headers={
            "Content-Type": "audio/mpeg", "X-Generation-Id": "fixture-id",
        })

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        result = run_fixture(client, b"fixture", "audio/mp4", "fake-or", "fake-groq", "provider")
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

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        result = run_fixture(client, b"fixture", "audio/webm", "fake-or", "fake-groq", "text")
    assert result["status"] == "fixture intent missed"


def test_fixture_word_error_counts_insertions_and_normalizes_timeframe() -> None:
    assert word_error_rate("Show me a 15-minute chart for Reliance.") == 0
    assert word_error_rate("first extra expected", "first expected") == 0.5
