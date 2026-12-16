"""Run browser voice fixtures on loopback without registering a deployed route."""

import base64
import os
import re
import time
from pathlib import Path
from typing import Any, Literal

import httpx
import uvicorn
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import HTMLResponse
from starlette.middleware.trustedhost import TrustedHostMiddleware

from app.agent_providers import Providers
from app.probe_phase0_ai import GROQ, OPENROUTER, TTS_MODELS
from app.probe_phase0_failover import chart_intent, complete_with_fallback

PORT = 8765
ORIGIN = f"http://127.0.0.1:{PORT}"
MAX_AUDIO_BYTES = 3_000_000
FORMATS = {"audio/webm": "webm", "audio/mp4": "mp4", "audio/ogg": "ogg"}
EXPECTED = "Show me a fifteen minute chart for Reliance."
REPLY = "Okay, opening the chart."
Mode = Literal["provider", "backup", "browser", "text"]
probe = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
probe.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1"])


def word_error_rate(transcript: str, reference: str = EXPECTED) -> float:
    expected = re.findall(r"\w+", reference.lower().replace("15", "fifteen"))
    actual = re.findall(r"\w+", transcript.lower().replace("15", "fifteen"))
    previous = list(range(len(actual) + 1))
    for row, expected_word in enumerate(expected, start=1):
        current = [row]
        for column, actual_word in enumerate(actual, start=1):
            current.append(min(
                current[-1] + 1, previous[column] + 1,
                previous[column - 1] + int(expected_word != actual_word),
            ))
        previous = current
    return round(previous[-1] / len(expected), 3)


async def run_fixture(
    client: httpx.AsyncClient, audio: bytes, media_type: str, openrouter: str, groq: str, mode: Mode,
) -> dict[str, Any]:
    started = time.monotonic()
    stt = await client.post(
        f"{GROQ}/audio/translations",
        headers={"Authorization": f"Bearer {groq}"},
        data={
            "model": "whisper-large-v3", "response_format": "verbose_json", "temperature": "0",
            "prompt": "Stock chart, Reliance, trading timeframe.",
        },
        files={"file": (f"fixture.{FORMATS[media_type]}", audio, media_type)},
    )
    report: dict[str, Any] = {
        "stt_seconds": round(time.monotonic() - started, 3),
        "stt_status": stt.status_code,
        "stt_limits": {
            name: value for name, value in stt.headers.items()
            if name.startswith("x-ratelimit-") or name == "retry-after"
        },
    }
    if not stt.is_success:
        return report
    payload = stt.json()
    segments = payload["segments"]
    accepted = [
        segment["text"].strip() for segment in segments
        if segment["no_speech_prob"] <= 0.6 and segment["avg_logprob"] >= -1
    ]
    transcript = " ".join(filter(None, accepted))
    report.update(
        language=payload.get("language"),
        segments=[
            {"no_speech_prob": row["no_speech_prob"], "avg_logprob": row["avg_logprob"]}
            for row in segments
        ],
        transcript=transcript,
    )
    if not transcript:
        return report | {"status": "silence"}
    report["word_error_rate"] = word_error_rate(transcript)
    if not chart_intent(transcript):
        return report | {"status": "fixture intent missed"}

    # Only the fixed synthetic fixture reaches the LLM. The transcript stays local to the tester.
    llm_started = time.monotonic()
    model, completion = await complete_with_fallback(
        Providers(client), [
            {"role": "system", "content": f"Reply with exactly this sentence: {REPLY}"},
            {"role": "user", "content": EXPECTED},
        ], reasoning=False,
    )
    report.update(llm_model=model, llm_seconds=round(time.monotonic() - llm_started, 3))
    if not completion or completion["content"].strip().rstrip(".").lower() != REPLY.rstrip(".").lower():
        return report | {"status": "fixture reply missed"}

    report.update(status="reply", reply=REPLY)
    if mode in {"browser", "text"}:
        return report | {"playback": mode}

    tts_started = time.monotonic()
    models = TTS_MODELS[1:] if mode == "backup" else TTS_MODELS
    for candidate in models:
        try:
            async with client.stream(
                "POST", f"{OPENROUTER}/audio/speech",
                headers={"Authorization": f"Bearer {openrouter}"},
                json={
                    "model": candidate, "input": REPLY, "response_format": "mp3",
                    "provider": {"only": ["fish-audio"]},
                },
            ) as response:
                if not response.is_success or not response.headers.get("content-type", "").startswith("audio/"):
                    continue
                chunks = response.aiter_bytes()
                first = await anext(chunks, b"")
                if not first:
                    continue
                first_byte = round(time.monotonic() - tts_started, 3)
                content = first + b"".join([chunk async for chunk in chunks])
                return report | {
                    "playback": "provider", "tts_model": candidate, "tts_first_byte_seconds": first_byte,
                    "generation_id_present": "x-generation-id" in response.headers,
                    "audio": base64.b64encode(content).decode("ascii"),
                }
        except httpx.RequestError:
            continue
    return report | {"playback": "browser"}


@probe.get("/", response_class=HTMLResponse)
def page() -> HTMLResponse:
    html = Path(__file__).with_name("probe_phase0_voice.html").read_text(encoding="utf-8")
    return HTMLResponse(html, headers={"Cache-Control": "no-store", "X-Frame-Options": "DENY"})


@probe.post("/fixture")
async def fixture(
    request: Request, response: Response, mode: Mode, seconds: Literal["5", "25"],
) -> dict[str, Any]:
    if request.headers.get("origin") != ORIGIN:
        raise HTTPException(403)
    media_type = request.headers.get("content-type", "").split(";", 1)[0]
    if media_type not in FORMATS:
        raise HTTPException(415)
    data = bytearray()
    async for chunk in request.stream():
        if len(data) + len(chunk) >= MAX_AUDIO_BYTES:
            raise HTTPException(413)
        data.extend(chunk)
    if not data:
        raise HTTPException(400)
    openrouter = os.getenv("OPENROUTER_API_KEY")
    groq = os.getenv("GROQ_API_KEY")
    if not openrouter or not groq or not Providers.llm_configured():
        raise HTTPException(503, "Provider configuration missing")

    try:
        async with httpx.AsyncClient(timeout=90, follow_redirects=False) as client:
            result = await run_fixture(client, bytes(data), media_type, openrouter, groq, mode)
    except (httpx.RequestError, AttributeError, KeyError, TypeError, ValueError):
        raise HTTPException(502, "Provider fixture failed") from None
    response.headers["Cache-Control"] = "no-store"
    return result | {"recording_target_seconds": int(seconds)}


def main() -> int:
    missing = [name for name in ("CLOUDFLARE_ACCOUNT_ID", "CLOUDFLARE_API_TOKEN", "OPENROUTER_API_KEY", "GROQ_API_KEY")
               if not os.getenv(name)]
    if missing:
        print(f"Missing environment variables: {', '.join(missing)}")
        return 1
    uvicorn.run(probe, host="127.0.0.1", port=PORT, access_log=False)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
