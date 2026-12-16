"""Provider requests and in-process circuit breakers for the agent."""

import asyncio
import json
import logging
import os
import re
from collections import OrderedDict, deque
from collections.abc import Awaitable, Callable
from functools import partial
from hashlib import sha256
from math import ceil
from random import uniform
from time import monotonic
from typing import Any, TypeVar

import httpx

OPENROUTER = "https://openrouter.ai/api/v1"
GROQ = "https://api.groq.com/openai/v1"
WORKERS_AI = "https://api.cloudflare.com/client/v4/accounts"
MODELS = ("@cf/qwen/qwen3.8-27b", "@cf/meta/llama-4-scout-17b-16e-instruct")
VOICES = ("fish-audio/s2.1-pro-free:free", "fish-audio/s3-pro:free")
THINKING = re.compile(r"<think\b[^>]*>.*?(?:</think\s*>|$)", re.IGNORECASE | re.DOTALL)
THINKING_END = re.compile(r"</think\s*>", re.IGNORECASE)
logger = logging.getLogger("uvicorn.error.agent.providers")
Result = TypeVar("Result")


def setting(name: str, default: int) -> int:
    try:
        return max(1, int(os.getenv(name, str(default))))
    except ValueError:
        return default


def enabled(name: str, default: bool = False) -> bool:
    return os.getenv(name, str(default)).lower() in {"true", "1"}


def configured_models(name: str, defaults: tuple[str, ...]) -> tuple[str, ...]:
    values = tuple(item.strip() for item in os.getenv(name, "").split(",") if item.strip())
    return values[:2] or defaults


class ProviderUnavailable(Exception):
    def __init__(self, retry_after: int | None = None) -> None:
        super().__init__("AI provider unavailable")
        self.retry_after = retry_after


class EmptyReply(ProviderUnavailable):
    pass


class Breaker:
    def __init__(self) -> None:
        self.failures: deque[float] = deque()
        self.open_until = 0.0
        self.probing = False

    async def run(self, operation: Callable[[], Awaitable[Result]]) -> Result:
        now = monotonic()
        if self.open_until > now or self.probing:
            raise ProviderUnavailable(max(1, ceil(self.open_until - now)))
        probe = self.open_until > 0
        self.probing = probe
        try:
            result = await operation()
        except ProviderUnavailable as exc:
            now = monotonic()
            while self.failures and now - self.failures[0] > setting("AI_BREAKER_WINDOW_S", 60):
                self.failures.popleft()
            self.failures.append(now)
            if exc.retry_after or probe or len(self.failures) >= setting("AI_BREAKER_FAILS", 5):
                self.open_until = now + max(exc.retry_after or 0, setting("AI_BREAKER_COOLDOWN_S", 120)) + uniform(0, 1)
                if exc.retry_after:
                    exc.retry_after = ceil(self.open_until - now)
            raise
        else:
            if probe or not self.open_until:
                self.failures.clear()
                self.open_until = 0
            return result
        finally:
            if probe:
                self.probing = False


def authorization(key_name: str) -> dict[str, str]:
    key = os.getenv(key_name)
    if not key:
        raise ProviderUnavailable()
    return {"Authorization": f"Bearer {key}"}


def workers_ai_url() -> str | None:
    account = os.getenv("CLOUDFLARE_ACCOUNT_ID", "").strip()
    return f"{WORKERS_AI}/{account}/ai/v1/chat/completions" if re.fullmatch(r"[a-fA-F0-9]{32}", account) else None


def visible_reply(content: str) -> str:
    reply = THINKING.sub("", content)
    return THINKING_END.split(reply)[-1].strip()


def reply_fragment(content: Any) -> str:
    if isinstance(content, str) or type(content) in (int, float):
        return str(content)
    return ""


def check_status(response: httpx.Response, provider: str) -> None:
    if response.is_success:
        logger.info("AI upstream provider=%s status=%d", provider, response.status_code)
        return
    header = response.headers.get("Retry-After", "")
    retry = (int(header) if re.fullmatch(r"[0-9]{1,8}", header) else 30) if response.status_code == 429 else None
    logger.warning("AI upstream provider=%s status=%d", provider, response.status_code)
    raise ProviderUnavailable(retry)


async def completion_message(response: httpx.Response, model: str, start: float) -> dict[str, Any]:
    if "text/event-stream" not in response.headers.get("Content-Type", ""):
        data = bytearray()
        async for part in response.aiter_bytes():
            data.extend(part)
            if len(data) > 512_000:
                raise ProviderUnavailable()
        return dict(json.loads(data)["choices"][0]["message"])
    content: list[str] = []
    reasoning: list[dict[str, Any]] = []
    calls: dict[int, dict[str, Any]] = {}
    event_size = 0
    async for line in response.aiter_lines():
        if not line.startswith("data:"):
            continue
        payload = line.removeprefix("data:").strip()
        if payload == "[DONE]":
            break
        event_size += len(payload)
        if len(payload) > 160_000 or event_size > 512_000:
            raise ProviderUnavailable()
        event = json.loads(payload)
        if event.get("error"):
            raise ProviderUnavailable()
        for choice in event.get("choices", []):
            delta = choice.get("delta") or {}
            fragment = reply_fragment(delta.get("content"))
            if fragment:
                if not content:
                    logger.info("AI first text model=%s elapsed_ms=%d", model, (monotonic() - start) * 1000)
                content.append(fragment)
            reasoning.extend(delta.get("reasoning_details") or [])
            for part in delta.get("tool_calls") or []:
                index = int(part["index"])
                if not 0 <= index < 4:
                    raise ProviderUnavailable()
                call = calls.setdefault(index, {"id": "", "type": "function", "function": {"name": "", "arguments": ""}})
                call["id"] += part.get("id") or ""
                function = part.get("function") or {}
                for key in ("name", "arguments"):
                    call["function"][key] += function.get(key) or ""
    message: dict[str, Any] = {"role": "assistant", "content": "".join(content)}
    if reasoning:
        message["reasoning_details"] = reasoning
    if calls:
        message["tool_calls"] = [calls[index] for index in sorted(calls)]
    return message


class Providers:
    def __init__(self, client: httpx.AsyncClient) -> None:
        self.client = client
        self.models = MODELS
        self.voices = configured_models("TTS_MODELS", VOICES)
        self.llm = {model: Breaker() for model in self.models}
        self.stt = Breaker()
        self.tts = {model: Breaker() for model in self.voices}
        self.audio_cache: OrderedDict[bytes, bytes] = OrderedDict()

    @staticmethod
    def llm_configured() -> bool:
        return workers_ai_url() is not None and bool(os.getenv("CLOUDFLARE_API_TOKEN", "").strip())

    async def complete(self, model: str, messages: list[dict[str, Any]], tools: list[dict[str, Any]],
                       reasoning: bool, max_tokens: int, *, parallel_tools: bool = False) -> dict[str, Any]:
        async def call() -> dict[str, Any]:
            start = monotonic()
            endpoint = workers_ai_url()
            if endpoint is None:
                raise ProviderUnavailable()
            payload: dict[str, Any] = {
                "model": model, "messages": messages, "stream": True, "max_tokens": max_tokens, "temperature": 0.2,
            }
            if tools:
                payload.update(tools=tools, parallel_tool_calls=parallel_tools)
            if model == MODELS[0]:
                payload["reasoning_effort"] = "medium" if reasoning else "low"
            try:
                timeout = min(90, setting("LLM_TIMEOUT_S", 90))
                async with asyncio.timeout(timeout), self.client.stream(
                    "POST", endpoint, headers=authorization("CLOUDFLARE_API_TOKEN"),
                    json=payload, timeout=timeout, follow_redirects=False,
                ) as result:
                    check_status(result, model)
                    message = await completion_message(result, model, start)
                    message["content"] = visible_reply(reply_fragment(message.get("content")))
                    if not message.get("content") and not message.get("tool_calls"):
                        raise EmptyReply()
                    logger.info("AI completion model=%s elapsed_ms=%d", model, (monotonic() - start) * 1000)
                    return dict(message)
            except (httpx.HTTPError, TimeoutError, ValueError, TypeError, KeyError, IndexError, AttributeError) as exc:
                raise ProviderUnavailable() from exc

        if model not in self.llm:
            raise ProviderUnavailable()
        return await self.llm[model].run(call)

    async def transcribe(self, audio: bytes, mime: str, filename: str) -> tuple[str, int]:
        async def call() -> tuple[str, int]:
            start = monotonic()
            try:
                response = await self.client.post(
                    f"{GROQ}/audio/translations", headers=authorization("GROQ_API_KEY"),
                    files={"file": (filename, audio, mime)},
                    data={"model": "whisper-large-v3", "response_format": "verbose_json", "temperature": "0",
                          "prompt": "RiskFree Desk paper trading: chart, timeframe, candle, RSI, Nifty, Reliance, "
                                    "buy, sell, quantity, limit, stop loss, target, Binance, portfolio."},
                    timeout=30,
                )
                check_status(response, "groq")
                segments = response.json()["segments"]
                words = [str(segment["text"]).strip() for segment in segments
                         if float(segment["no_speech_prob"]) <= 0.6 and float(segment["avg_logprob"]) >= -1.0]
                logger.info("AI transcription elapsed_ms=%d", (monotonic() - start) * 1000)
                return " ".join(words).strip()[:4000], len(segments) - len(words)
            except (httpx.HTTPError, ValueError, TypeError, KeyError, IndexError) as exc:
                raise ProviderUnavailable() from exc

        return await self.stt.run(call)

    async def speech(self, text: str) -> bytes:
        voice = os.getenv("TTS_VOICE_ID", "").strip()
        if voice and not re.fullmatch(r"[a-fA-F0-9]{32}", voice):
            raise ProviderUnavailable()
        cache_key = sha256(("\0".join((*self.voices, voice, text))).encode()).digest()
        if cache_key in self.audio_cache:
            self.audio_cache.move_to_end(cache_key)
            return self.audio_cache[cache_key]
        failure = ProviderUnavailable()
        for model in self.voices:
            try:
                audio = await self.tts[model].run(partial(self._speech, model, text, voice))
            except ProviderUnavailable as exc:
                failure = exc
                continue
            self.audio_cache[cache_key] = audio
            if len(self.audio_cache) > 16:
                self.audio_cache.popitem(last=False)
            return audio
        raise failure

    async def _speech(self, model: str, text: str, voice: str) -> bytes:
        payload: dict[str, Any] = {"model": model, "input": text, "speed": 1.0, "response_format": "mp3",
                                   "provider": {"only": ["fish-audio"]}}
        if voice:
            payload["voice"] = voice
        start = monotonic()
        try:
            async with asyncio.timeout(30), self.client.stream(
                "POST", f"{OPENROUTER}/audio/speech", headers=authorization("OPENROUTER_API_KEY"), json=payload,
                timeout=30,
            ) as response:
                check_status(response, model)
                if response.status_code != 200 or not response.headers.get("Content-Type", "").lower().startswith("audio/"):
                    raise ProviderUnavailable()
                data = bytearray()
                async for part in response.aiter_bytes():
                    if not data and part:
                        generation = response.headers.get("X-Generation-Id", "")
                        logger.info("AI speech model=%s first_audio_ms=%d generation=%s", model,
                                    (monotonic() - start) * 1000,
                                    generation if re.fullmatch(r"[\w-]{1,96}", generation) else "-")
                    data.extend(part)
                    if len(data) > 512_000:
                        raise ProviderUnavailable()
                if not data:
                    raise ProviderUnavailable()
                return bytes(data)
        except (httpx.HTTPError, TimeoutError) as exc:
            raise ProviderUnavailable() from exc
