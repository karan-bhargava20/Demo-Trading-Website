"""Exercise provider fallback and latency without enabling public voice."""

import asyncio
import json
import logging
import os
import re
import time
from typing import Any

import httpx

from app.agent_providers import EmptyReply, Providers, ProviderUnavailable
from app.probe_phase0_ai import (
    BACKUP,
    GROQ,
    OPENROUTER,
    PRIMARY,
    TTS_MODELS,
    completion,
)


def strip_reasoning(history: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {name: value for name, value in message.items() if name != "reasoning_details"}
        for message in history
    ]


async def complete_with_fallback(
    providers: Providers, history: list[dict[str, Any]],
    *, reasoning: bool = True,
) -> tuple[str | None, dict[str, Any] | None]:
    if not reasoning:
        history = strip_reasoning(history)
    for model, messages in ((PRIMARY, history), (BACKUP, strip_reasoning(history))):
        try:
            try:
                result = await providers.complete(model, messages, [], reasoning, 2048)
            except EmptyReply:
                result = await providers.complete(model, strip_reasoning(messages), [], False, 4096)
        except ProviderUnavailable:
            continue
        if isinstance(result.get("content"), str) and result["content"]:
            return model, result
    return None, None


def chart_intent(text: str) -> bool:
    return all(re.search(pattern, text, re.IGNORECASE) for pattern in (
        r"\bchart\b", r"\b(open|show|display|pull up)\b", r"\breliance\b",
        r"\b(15|fifteen)[ -]+minutes?\b",
    ))


def first_audio(client: httpx.Client, key: str, text: str) -> tuple[str | None, float]:
    started = time.monotonic()
    for model in TTS_MODELS:
        try:
            with client.stream(
                "POST", f"{OPENROUTER}/audio/speech",
                headers={"Authorization": f"Bearer {key}"},
                json={
                    "model": model, "input": text, "response_format": "mp3",
                    "provider": {"only": ["fish-audio"]},
                },
            ) as response:
                print(f"{model} streaming speech: HTTP {response.status_code}", flush=True)
                if not response.is_success or not response.headers.get(
                    "content-type", ""
                ).startswith("audio/"):
                    continue
                if next((chunk for chunk in response.iter_bytes() if chunk), None):
                    return model, time.monotonic() - started
        except httpx.RequestError as error:
            print(f"{model} streaming speech: {type(error).__name__}", flush=True)
    return None, time.monotonic() - started


async def stream_voice_reply(transcript: str) -> str:
    async with httpx.AsyncClient() as client:
        answer = await Providers(client).complete(PRIMARY, [
            {"role": "system", "content": "Reply only: Okay, opening the chart."},
            {"role": "user", "content": transcript},
        ], [], False, 512)
        return str(answer.get("content", ""))


async def run_forced_failovers() -> bool:
    prompt = {"role": "user", "content": "Remember number 17 and reply ready."}
    async with httpx.AsyncClient() as client:
        primary = await completion(
            Providers(client), "Live primary history", PRIMARY, [prompt], reasoning=True,
        )
        if not primary:
            print("Forced failover blocked: no live primary reply.")
            return False
    history = [prompt, primary, {"role": "user", "content": "Which number did I give you?"}]
    seen: list[str] = []
    async with httpx.AsyncHTTPTransport() as live:
        async def inject(request: httpx.Request) -> httpx.Response:
            payload = json.loads(request.content)
            model = payload["model"]
            seen.append(model)
            if model in (PRIMARY, TTS_MODELS[0]):
                return httpx.Response(429)
            if model == BACKUP and payload["messages"] != strip_reasoning(history):
                return httpx.Response(400)
            return await live.handle_async_request(request)

        async with httpx.AsyncClient(transport=httpx.MockTransport(inject), timeout=90) as client:
            providers = Providers(client)
            model, reply = await complete_with_fallback(providers, history)
            llm_ok = seen == [PRIMARY, BACKUP] and model == BACKUP and bool(
                reply and "17" in reply["content"]
            )
            print(f"Injected LLM 429 + live backup stripped history: {'PASS' if llm_ok else 'FAIL'}")
            started = time.monotonic()
            try:
                audio = await providers.speech("This is a paper trading test.")
            except ProviderUnavailable:
                audio = b""
            seconds = time.monotonic() - started
    tts_ok = bool(audio) and seen[-len(TTS_MODELS):] == list(TTS_MODELS)
    print(f"Injected Fish S2 429 + live Fish S3 audio: {'PASS' if tts_ok else 'FAIL'} ({seconds:.2f}s)")
    return llm_ok and tts_ok


def run_voice_latency(openrouter: str, groq: str) -> bool:
    with httpx.Client(timeout=90) as client:
        sample = client.post(
            f"{OPENROUTER}/audio/speech", headers={"Authorization": f"Bearer {openrouter}"},
            json={
                "model": TTS_MODELS[0], "input": "Please open the chart.",
                "response_format": "mp3", "provider": {"only": ["fish-audio"]},
            },
        )
        if not sample.is_success or not sample.headers.get("content-type", "").startswith("audio/"):
            print(f"Latency sample could not obtain fixture audio: HTTP {sample.status_code}")
            return False
        started = time.monotonic()
        stt = client.post(
            f"{GROQ}/audio/translations", headers={"Authorization": f"Bearer {groq}"},
            data={"model": "whisper-large-v3", "response_format": "verbose_json"},
            files={"file": ("synthetic.mp3", sample.content, "audio/mpeg")},
        )
        stt_seconds = time.monotonic() - started
        if not stt.is_success:
            print(f"Latency sample STT: HTTP {stt.status_code}")
            return False
        transcript = " ".join(
            part["text"].strip() for part in stt.json().get("segments", [])
            if part["no_speech_prob"] <= 0.6 and part["avg_logprob"] >= -1.0
        )
        if "chart" not in transcript.lower() or "open" not in transcript.lower():
            print("Latency sample STT did not preserve the fixture intent.")
            return False
        llm_start = time.monotonic()
        response = asyncio.run(stream_voice_reply(transcript))
        llm_seconds = time.monotonic() - llm_start
        response = response.strip()
        if response.rstrip(".").lower() != "okay, opening the chart":
            print("Latency sample response differed from the approved synthetic phrase.")
            return False
        model, audio_seconds = first_audio(client, openrouter, response)
        total = time.monotonic() - started
        print(
            f"Synthetic provider timing: STT {stt_seconds:.2f}s, LLM full reply {llm_seconds:.2f}s, "
            f"TTS first bytes {audio_seconds:.2f}s, "
            f"end-to-end {total:.2f}s; audio={'PASS' if model else 'FAIL'}"
        )
        return model is not None


def diagnose_hinglish(
    openrouter: str, groq: str, *, short_fixture: bool = False,
) -> bool:
    phrase = (
        "Chart kholo." if short_fixture
        else "Please Reliance ka fifteen minute chart khol dijiye."
    )
    with httpx.Client(timeout=30) as client:
        sample = client.post(
            f"{OPENROUTER}/audio/speech", headers={"Authorization": f"Bearer {openrouter}"},
            json={
                "model": TTS_MODELS[0],
                "input": phrase,
                "response_format": "mp3", "provider": {"only": ["fish-audio"]},
            },
        )
        if not sample.is_success or not sample.headers.get("content-type", "").startswith("audio/"):
            print(f"Hinglish synthetic fixture failed: HTTP {sample.status_code}")
            return False

        def intent(text: str) -> dict[str, bool]:
            text = text.lower()
            return {
                "instrument": any(token in text for token in ("reliance", "रिलायंस", "रिलायन्स")),
                "timeframe": any(token in text for token in ("15", "fifteen", "पंद्रह", "पन्द्रह")),
                "chart": any(token in text for token in ("chart", "चार्ट")),
                "action": any(token in text for token in (
                    "open", "show", "display", "pull up", "khol", "खोल", "दिखा",
                )),
            }

        translated_ok = False
        for endpoint in ("transcriptions", "translations"):
            response = client.post(
                f"{GROQ}/audio/{endpoint}", headers={"Authorization": f"Bearer {groq}"},
                data={
                    "model": "whisper-large-v3", "response_format": "verbose_json",
                    "temperature": "0", "prompt": "Stock chart, Reliance, trading timeframe.",
                },
                files={"file": ("hinglish.mp3", sample.content, "audio/mpeg")},
            )
            if not response.is_success:
                print(f"Hinglish {endpoint}: HTTP {response.status_code}")
                continue
            payload = response.json()
            clean = " ".join(
                part["text"].strip() for part in payload.get("segments", [])
                if part["no_speech_prob"] <= 0.6 and part["avg_logprob"] >= -1.0
            )
            raw_fields = intent(payload.get("text", ""))
            clean_fields = intent(clean)
            language = payload.get("language", "unreported")
            safe_language = language if language in ("english", "hindi", "en", "hi") else "other"
            print(f"Hinglish {endpoint}: language={safe_language}, raw={raw_fields}, filtered={clean_fields}")
            if endpoint == "translations":
                english = clean.lower()
                translated_ok = "chart" in english and any(
                    action in english for action in ("open", "show", "display", "pull up")
                )
                if not short_fixture:
                    translated_ok = translated_ok and "reliance" in english and (
                        "15" in english or "fifteen" in english
                    )
        print(f"Hinglish English intent: {'PASS' if translated_ok else 'FAIL'}")
        return translated_ok


def main() -> int:
    if not Providers.llm_configured():
        print("Set CLOUDFLARE_ACCOUNT_ID and CLOUDFLARE_API_TOKEN in the private environment.")
        return 1
    logging.basicConfig(level=logging.WARNING)
    logging.getLogger("uvicorn.error.agent").setLevel(logging.INFO)
    openrouter = os.getenv("OPENROUTER_API_KEY")
    groq = os.getenv("GROQ_API_KEY")
    if not openrouter or not groq:
        for name in ("OPENROUTER_API_KEY", "GROQ_API_KEY"):
            if not os.getenv(name):
                print(f"{name}: missing")
        return 1
    try:
        fallback_ok = asyncio.run(run_forced_failovers())
        voice_ok = run_voice_latency(openrouter, groq)
        hinglish_ok = diagnose_hinglish(openrouter, groq)
    except (httpx.RequestError, ProviderUnavailable, TypeError, ValueError, KeyError, AttributeError) as error:
        print(f"Provider probe failed: {type(error).__name__}")
        return 1
    return 0 if fallback_ok and voice_ok and hinglish_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
