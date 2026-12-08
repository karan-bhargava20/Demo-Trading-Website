"""Run Phase 0 provider checks with synthetic inputs and redacted output."""

import base64
import io
import json
import os
import re
import struct
import time
import wave
import zlib
from typing import Any

import httpx

OPENROUTER = "https://openrouter.ai/api/v1"
GROQ = "https://api.groq.com/openai/v1"
PRIMARY = "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free"
BACKUP = "nvidia/nemotron-3.5-super-vl:free"
TTS_MODELS = ("fish-audio/s2.1-pro-free:free", "fish-audio/s3-pro:free")


def request(
    client: httpx.Client, label: str, url: str, key: str, **kwargs: Any
) -> httpx.Response | None:
    started = time.monotonic()
    try:
        response = client.post(url, headers={"Authorization": f"Bearer {key}"}, **kwargs)
    except httpx.RequestError as error:
        print(f"{label}: {type(error).__name__}", flush=True)
        return None
    limits = {
        name: value
        for name, value in response.headers.items()
        if name.startswith("x-ratelimit-") or name == "retry-after"
    }
    print(
        f"{label}: HTTP {response.status_code}, {time.monotonic() - started:.2f}s "
        f"headers={json.dumps(limits)}",
        flush=True,
    )
    return response


def completion(
    client: httpx.Client, key: str, label: str, model: str,
    messages: list[dict[str, Any]], **kwargs: Any,
) -> dict[str, Any] | None:
    response = request(
        client, label, f"{OPENROUTER}/chat/completions", key,
        json={"model": model, "messages": messages, "max_tokens": 2048, **kwargs},
    )
    if response is None or not response.is_success:
        return None
    try:
        message = response.json()["choices"][0]["message"]
    except (ValueError, KeyError, IndexError, TypeError):
        return None
    return message if isinstance(message, dict) else None


def check_llm(client: httpx.Client, key: str) -> bool:
    prompt = {"role": "user", "content": "Remember the number 17. Reply with 'ready'."}
    recall = {"role": "user", "content": "What number did I ask you to remember?"}
    results = []
    for model in (PRIMARY, BACKUP):
        first = completion(
            client, key, f"{model} reasoning first", model, [prompt],
            reasoning={"enabled": True},
        )
        if not first or not first.get("reasoning_details"):
            print(f"{model} reasoning continuity: UNVERIFIED")
            results.append(False)
            continue
        history = [prompt, first, recall]
        second = completion(
            client, key, f"{model} reasoning follow-up", model, history,
            reasoning={"enabled": True},
        )
        passed = bool(second and "17" in (second.get("content") or ""))
        print(f"{model} reasoning continuity: {'PASS' if passed else 'FAIL'}")
        results.append(passed)
        if model == PRIMARY:
            stripped = {name: value for name, value in first.items() if name != "reasoning_details"}
            backup = completion(
                client, key, "Backup with stripped history", BACKUP,
                [prompt, stripped, recall], reasoning={"enabled": False},
            )
            passed = bool(backup and "17" in (backup.get("content") or ""))
            print(f"Cross-model stripped history: {'PASS' if passed else 'FAIL'}")
            results.append(passed)
    return all(results)


def sample_image_url() -> str:
    def chunk(tag: bytes, body: bytes) -> bytes:
        return struct.pack(">I", len(body)) + tag + body + struct.pack(
            ">I", zlib.crc32(tag + body)
        )

    image = b"\x89PNG\r\n\x1a\n"
    image += chunk(b"IHDR", struct.pack(">IIBBBBB", 64, 64, 8, 2, 0, 0, 0))
    image += chunk(b"IDAT", zlib.compress((b"\x00" + b"\xff\x00\x00" * 64) * 64))
    image += chunk(b"IEND", b"")
    return "data:image/png;base64," + base64.b64encode(image).decode("ascii")


def check_strawberry(client: httpx.Client, key: str) -> bool:
    question = {"role": "user", "content": "How many r's are in strawberry? Answer in digits."}
    follow_up = {"role": "user", "content": "Are you sure? Think carefully."}
    passed = True
    for model in (PRIMARY, BACKUP):
        for enabled in (False, True):
            first = completion(client, key, f"{model} reasoning={enabled}", model, [question],
                               reasoning={"enabled": enabled})
            correct = bool(first and re.search(r"\b(3|three)\b", first.get("content") or "", re.IGNORECASE))
            if enabled and first and first.get("reasoning_details"):
                second = completion(client, key, f"{model} same-model continuation", model,
                                    [question, first, follow_up], reasoning={"enabled": True})
                correct = correct and bool(second and re.search(
                    r"\b(3|three)\b", second.get("content") or "", re.IGNORECASE,
                ))
            elif enabled:
                correct = False
            print(f"{model} strawberry reasoning={enabled}: {'PASS' if correct else 'FAIL'}")
            passed = passed and correct
    return passed


def check_image_and_tool(client: httpx.Client, key: str) -> bool:
    image_message = {"role": "user", "content": [
        {"type": "text", "text": "Name the dominant color using one word."},
        {"type": "image_url", "image_url": {"url": sample_image_url()}},
    ]}
    tool_prompt = {"role": "user", "content": "Use the add tool to add 17 and 25."}
    tool = {"type": "function", "function": {
        "name": "add", "description": "Add two integers.",
        "parameters": {
            "type": "object", "required": ["a", "b"], "additionalProperties": False,
            "properties": {"a": {"type": "integer"}, "b": {"type": "integer"}},
        },
    }}
    results = []
    for model in (PRIMARY, BACKUP):
        image = completion(
            client, key, f"{model} image", model, [image_message],
            reasoning={"enabled": False},
        )
        image_ok = bool(image and "red" in (image.get("content") or "").lower())
        print(f"{model} image color: {'PASS' if image_ok else 'FAIL'}")
        results.append(image_ok)
        first = completion(
            client, key, f"{model} tool request", model, [tool_prompt],
            tools=[tool], tool_choice="required", reasoning={"enabled": True},
        )
        try:
            call = (first or {})["tool_calls"][0]
            function = call["function"]
            args = json.loads(function["arguments"])
            if function["name"] != "add" or args != {"a": 17, "b": 25}:
                raise ValueError("Unexpected tool call")
            message = {"role": "tool", "tool_call_id": call["id"], "content": "42"}
        except (ValueError, KeyError, IndexError, TypeError):
            print(f"{model} tool arguments: FAIL")
            results.append(False)
            continue
        assert first is not None
        second = completion(
            client, key, f"{model} tool result", model, [tool_prompt, first, message],
            tools=[tool], reasoning={"enabled": True},
        )
        tool_ok = bool(second and "42" in (second.get("content") or ""))
        print(f"{model} tool round-trip: {'PASS' if tool_ok else 'FAIL'}")
        results.append(tool_ok)
    return all(results)


def check_tts(client: httpx.Client, key: str) -> bool:
    primary_passed = False
    for model in TTS_MODELS:
        response = request(
            client, model, f"{OPENROUTER}/audio/speech", key,
            json={
                "model": model, "input": "This is a paper trading test.",
                "response_format": "mp3", "provider": {"only": ["fish-audio"]},
            },
        )
        passed = bool(
            response is not None and response.is_success and response.content
            and response.headers.get("content-type", "").startswith("audio/")
        )
        print(f"{model} audio payload: {'PASS' if passed else 'FAIL'}")
        if model == TTS_MODELS[0]:
            primary_passed = passed
    return primary_passed


def silence_fixture() -> bytes:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as wav:
        wav.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        wav.writeframes(bytes(16000 * 2 * 5))
    return buffer.getvalue()


def check_silence(client: httpx.Client, key: str) -> bool:
    response = request(
        client, "Groq 5s silence", f"{GROQ}/audio/translations", key,
        data={"model": "whisper-large-v3", "response_format": "verbose_json", "temperature": "0"},
        files={"file": ("silence.wav", silence_fixture(), "audio/wav")},
    )
    if response is None or not response.is_success:
        return False
    try:
        payload = response.json()
        segments = payload["segments"]
        suppressed = not any(
            segment["text"].strip()
            and segment["no_speech_prob"] <= 0.6
            and segment["avg_logprob"] >= -1.0
            for segment in segments
        )
    except (ValueError, KeyError, TypeError, AttributeError):
        suppressed = False
    print(f"Groq silence suppression using documented thresholds: {'PASS' if suppressed else 'FAIL'}")
    return suppressed


def check_turbo_translation_rejected(client: httpx.Client, key: str) -> bool:
    response = request(
        client, "Groq turbo translations negative check", f"{GROQ}/audio/translations", key,
        data={"model": "whisper-large-v3-turbo", "response_format": "verbose_json"},
        files={"file": ("silence.wav", silence_fixture(), "audio/wav")},
    )
    passed = bool(response is not None and response.status_code in (400, 422))
    print(f"Groq turbo translations rejection: {'PASS' if passed else 'UNVERIFIED'}")
    return passed


def check_synthetic_translations(
    client: httpx.Client, openrouter: str, groq: str,
    languages: tuple[str, ...] = ("English", "Hindi", "Hinglish"),
) -> bool:
    samples = {
        "English": "Open the chart.",
        "Hindi": "कृपया रिलायंस का पंद्रह मिनट वाला चार्ट खोल दीजिए।",
        "Hinglish": "Please Reliance ka fifteen minute chart khol dijiye.",
    }
    results = []
    for language, phrase in samples.items():
        if language not in languages:
            continue
        source = request(
            client, f"Synthetic {language} fixture", f"{OPENROUTER}/audio/speech", openrouter,
            json={
                "model": TTS_MODELS[0], "input": phrase, "response_format": "mp3",
                "provider": {"only": ["fish-audio"]},
            },
        )
        if source is None or not source.is_success or not source.headers.get(
            "content-type", ""
        ).startswith("audio/"):
            results.append(False)
            continue
        translated = request(
            client, f"Groq {language} translation", f"{GROQ}/audio/translations", groq,
            data={
                "model": "whisper-large-v3", "response_format": "verbose_json",
                "temperature": "0", "prompt": "Stock chart, Reliance, trading timeframe.",
            },
            files={"file": ("synthetic.mp3", source.content, "audio/mpeg")},
        )
        passed = False
        if translated is not None and translated.is_success:
            try:
                segments = translated.json()["segments"]
                text = " ".join(
                    segment["text"].lower()
                    for segment in segments
                    if segment["no_speech_prob"] <= 0.6 and segment["avg_logprob"] >= -1.0
                )
                passed = "chart" in text and any(
                    action in text for action in ("open", "show", "display", "pull up")
                )
                if language != "English":
                    passed = passed and "reliance" in text and (
                        "15" in text or "fifteen" in text
                    )
            except (ValueError, KeyError, TypeError, AttributeError):
                pass
        print(f"Synthetic {language} intent: {'PASS' if passed else 'FAIL'}")
        results.append(passed)
    return all(results)


def main() -> int:
    results: list[bool] = []
    with httpx.Client(timeout=90, follow_redirects=False) as client:
        for variable, checks in (
            ("OPENROUTER_API_KEY", (check_llm, check_strawberry, check_image_and_tool, check_tts)),
            ("GROQ_API_KEY", (check_silence, check_turbo_translation_rejected)),
        ):
            key = os.getenv(variable)
            if not key:
                print(f"{variable}: missing")
                results.append(False)
                continue
            for check in checks:
                results.append(check(client, key))
        openrouter = os.getenv("OPENROUTER_API_KEY")
        groq = os.getenv("GROQ_API_KEY")
        if openrouter and groq:
            results.append(check_synthetic_translations(client, openrouter, groq))
    return 0 if all(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
