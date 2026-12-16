import asyncio
import json

import httpx
import pytest

from app.agent_providers import MODELS, Providers, ProviderUnavailable
from app.probe_phase0_failover import (
    BACKUP,
    PRIMARY,
    TTS_MODELS,
    complete_with_fallback,
    first_audio,
)


@pytest.fixture(autouse=True)
def credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CLOUDFLARE_ACCOUNT_ID", "a" * 32)
    monkeypatch.setenv("CLOUDFLARE_API_TOKEN", "workers-fixture-token")


def chat_response(transport: httpx.MockTransport, history: list[dict]) -> tuple[str | None, dict | None]:
    async def run() -> tuple[str | None, dict | None]:
        async with httpx.AsyncClient(transport=transport) as client:
            return await complete_with_fallback(Providers(client), history)

    return asyncio.run(run())


def test_primary_429_passes_redacted_history_to_backup() -> None:
    messages = [{"role": "assistant", "content": "ready", "reasoning_details": [{"id": "private"}]}]
    seen: list[dict] = []

    def respond(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "api.cloudflare.com"
        assert request.headers["authorization"] == "Bearer workers-fixture-token"
        body = json.loads(request.content)
        seen.append(body)
        if body["model"] == PRIMARY:
            return httpx.Response(429)
        return httpx.Response(200, json={"choices": [{"message": {"content": "17"}}]})

    assert chat_response(httpx.MockTransport(respond), messages) == (BACKUP, {"content": "17"})

    assert [call["model"] for call in seen] == [PRIMARY, BACKUP]
    assert seen[0]["messages"] == messages
    assert seen[1]["messages"] == [{"role": "assistant", "content": "ready"}]
    assert "reasoning_details" in messages[0]


def test_both_chat_routes_unavailable_return_no_reply() -> None:
    assert chat_response(httpx.MockTransport(lambda _: httpx.Response(503)), []) == (None, None)


def test_empty_reply_retries_primary_once_before_failover() -> None:
    history = [{"role": "assistant", "content": "ready", "reasoning_details": [{"id": "fixture"}]}]
    seen = []

    def respond(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        seen.append(body)
        reply = "   " if body["model"] == PRIMARY else "17"
        return httpx.Response(200, json={"choices": [{"message": {"content": reply}}]})

    assert chat_response(httpx.MockTransport(respond), history) == (BACKUP, {"content": "17"})
    assert [call["model"] for call in seen] == [PRIMARY, PRIMARY, BACKUP]
    assert seen[0]["messages"] == history
    assert seen[1]["reasoning_effort"] == "low"
    assert "reasoning_effort" not in seen[2]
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


def test_workers_chat_configuration_does_not_follow_legacy_model_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LLM_MODELS", "fixture/obsolete,fixture/unapproved")
    monkeypatch.setenv("OPENROUTER_API_KEY", "unrelated-speech-key")
    image = {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64,fixture"}}
    history = [{"role": "user", "content": [{"type": "text", "text": "Describe the chart."}, image]}]

    def respond(request: httpx.Request) -> httpx.Response:
        assert request.url == "https://api.cloudflare.com/client/v4/accounts/" + "a" * 32 + "/ai/v1/chat/completions"
        assert request.headers["authorization"] == "Bearer workers-fixture-token"
        body = json.loads(request.content)
        assert body["messages"] == history and body["model"] == MODELS[0]
        assert "tools" not in body and "parallel_tool_calls" not in body
        return httpx.Response(200, json={
            "choices": [{"message": {"content": "<think>Private reasoning.</think>The chart has two candles."}}],
        })

    assert chat_response(httpx.MockTransport(respond), history) == (MODELS[0], {"content": "The chart has two candles."})


def test_invalid_workers_account_cannot_send_credentials_to_another_host(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CLOUDFLARE_ACCOUNT_ID", "invalid/account")

    def reject(_request: httpx.Request) -> httpx.Response:
        pytest.fail("Invalid configuration should fail before the HTTP request")

    async def run() -> None:
        async with httpx.AsyncClient(transport=httpx.MockTransport(reject)) as client:
            providers = Providers(client)
            assert not providers.llm_configured()
            with pytest.raises(ProviderUnavailable):
                await providers.complete(MODELS[0], [], [], False, 512)

    asyncio.run(run())


def test_workers_stream_keeps_number_fragments_in_backup_reply() -> None:
    def respond(request: httpx.Request) -> httpx.Response:
        if json.loads(request.content)["model"] == PRIMARY:
            return httpx.Response(429)
        chunks = [
            {"choices": [{"delta": {"content": "The total is "}}]},
            {"choices": [{"delta": {"content": 42}}]},
            {"choices": [{"delta": {"content": "."}, "finish_reason": "stop"}]},
        ]
        events = "".join(f"data: {json.dumps(chunk)}\n\n" for chunk in chunks) + "data: [DONE]\n\n"
        return httpx.Response(200, text=events, headers={"content-type": "text/event-stream"})

    assert chat_response(httpx.MockTransport(respond), []) == (
        BACKUP, {"role": "assistant", "content": "The total is 42."},
    )


def test_both_tts_routes_unavailable_return_no_audio() -> None:
    with httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(503))) as client:
        assert first_audio(client, "fixture", "Demo")[0] is None
