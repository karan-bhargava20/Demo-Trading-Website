import json

import httpx

from app.probe_phase0_failover import (
    BACKUP,
    PRIMARY,
    TTS_MODELS,
    complete_with_fallback,
    first_audio,
)


def test_primary_429_passes_redacted_history_to_backup() -> None:
    messages = [{"role": "assistant", "content": "ready", "reasoning_details": [{"id": "private"}]}]
    seen: list[dict] = []

    def respond(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        seen.append(body)
        if body["model"] == PRIMARY:
            return httpx.Response(429)
        return httpx.Response(200, json={"choices": [{"message": {"content": "17"}}]})

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        assert complete_with_fallback(client, "fixture", messages) == (BACKUP, {"content": "17"})

    assert [call["model"] for call in seen] == [PRIMARY, BACKUP]
    assert seen[0]["messages"] == messages
    assert seen[1]["messages"] == [{"role": "assistant", "content": "ready"}]
    assert "reasoning_details" in messages[0]


def test_both_chat_routes_unavailable_return_no_reply() -> None:
    with httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(503))) as client:
        assert complete_with_fallback(client, "fixture", []) == (None, None)


def test_empty_reply_retries_primary_once_before_failover() -> None:
    history = [{"role": "assistant", "content": "ready", "reasoning_details": [{"id": "fixture"}]}]
    seen = []

    def respond(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        seen.append(body)
        reply = "   " if body["model"] == PRIMARY else "17"
        return httpx.Response(200, json={"choices": [{"message": {"content": reply}}]})

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        assert complete_with_fallback(client, "fixture", history) == (BACKUP, {"content": "17"})
    assert [call["model"] for call in seen] == [PRIMARY, PRIMARY, BACKUP]
    assert seen[0]["messages"] == history
    assert seen[1]["reasoning"] == {"enabled": False}
    assert seen[1]["messages"] == seen[2]["messages"] == [{"role": "assistant", "content": "ready"}]


def test_tts_rejects_json_success_then_uses_fallback_audio() -> None:
    seen = []

    def respond(request: httpx.Request) -> httpx.Response:
        model = json.loads(request.content)["model"]
        seen.append(model)
        if model == TTS_MODELS[0]:
            return httpx.Response(200, json={"error": "fixture"})
        return httpx.Response(200, content=b"audio", headers={"content-type": "audio/mpeg"})

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        assert first_audio(client, "fixture", "Demo")[0] == TTS_MODELS[1]
    assert seen == list(TTS_MODELS)


def test_both_tts_routes_unavailable_return_no_audio() -> None:
    with httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(503))) as client:
        assert first_audio(client, "fixture", "Demo")[0] is None
