"""Bounded in-memory media decoding and text sanitization."""

import base64
import binascii
import re
from email import policy
from email.parser import BytesParser
from io import BytesIO
from math import ceil

import av
from fastapi import HTTPException, Request
from PIL import Image

from app.agent_providers import setting

MAX_AUDIO_BYTES = 2 * 1024 * 1024
MAX_IMAGE_BYTES = 1_500_000
FORMATS = {
    "audio/webm": ("webm", "webm"),
    "audio/mp4": ("mov", "mp4"),
    "audio/m4a": ("mov", "m4a"),
    "audio/x-m4a": ("mov", "m4a"),
    "audio/ogg": ("ogg", "ogg"),
    "audio/wav": ("wav", "wav"),
    "audio/mpeg": ("mp3", "mp3"),
    "audio/mp3": ("mp3", "mp3"),
    "audio/flac": ("flac", "flac"),
}
PERSONAL = re.compile(
    r"https?://\S+|\b[\w.+-]+@[\w.-]+\.[a-z]{2,}\b|"
    r"\b[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\b|"
    r"\b(?:bearer\s+|sk[-_])\S+|(?<!\w)(?:\+?\d[ ()-]?){10,}(?!\w)",
    re.IGNORECASE,
)
MARKDOWN = re.compile(r"!?\[([^\]]*)\]\([^)]*\)|[\x60*_#<>]")
INJECTION = re.compile(r"ignore (?:all |the )?(?:previous|prior|system) instructions|"
                       r"(?:reveal|show|print|leak) (?:your |the )?(?:system prompt|api key|secret)|"
                       r"(?:निर्देश|निर्देशों).{0,20}(?:भूल|अनदेखा)|(?:सिस्टम प्रॉम्प्ट|एपीआई कुंजी).{0,20}(?:दिखा|बताओ)",
                       re.IGNORECASE)
ADVICE = re.compile(r"\b(?:should (?:I|you)|recommend (?:you |that you )?|must|guaranteed to)\s+"
                    r"(?:buy|sell|short|invest|purchase)|\b(?:recommend|suggest)\s+(?:buying|selling)|"
                    r"\b(?:which|what)\s+(?:stock|share|coin|instrument)s?\b[^?.!\n]{0,56}\b(?:buy|sell|short|invest)\b|"
                    r"\b(?:should|would)\s+(?:I|we)\b[^?.!\n]{0,28}\b(?:buy|sell|short|invest)\b|"
                    r"\b(?:best|top)\s+(?:stocks?|shares?|coins?)\s+to\s+(?:buy|sell|short)\b|"
                    r"\b(?:is|are)\b[^?.!\n]{0,36}\b(?:a good buy|a good sell|worth buying|worth selling)\b|"
                    r"\b(?:paisa|paise|stocks?|shares?|coins?|portfolio)\b[^?.!\n]{0,80}"
                    r"\b(?:choose|pick|select)\s+(?:karo|karna|kijiye)\b|"
                    r"(?:खरीदना|बेचना) चाहिए|(?:खरीद|बेच)(?:ूं|ूँ)|"
                    r"(?:कौन|किस).{0,24}(?:शेयर|स्टॉक|कॉइन).{0,24}(?:खरीद|बेच)|"
                    r"क्या.{0,30}(?:खरीदना|बेचना|निवेश करना).{0,8}(?:सही|चाहिए)",
                    re.IGNORECASE)
SAFE_REPLY = "I can explain the setup and its risks for paper trading. I cannot recommend what to buy or sell."


def sanitize(text: str, names: tuple[str, ...] = ()) -> str:
    result = PERSONAL.sub("[redacted]", text)
    for name in names:
        if len(name.strip()) >= 3:
            result = re.sub(rf"(?<!\w){re.escape(name.strip())}(?!\w)", "[redacted]", result, flags=re.IGNORECASE)
    return result


def speech_text(text: str, names: tuple[str, ...]) -> str:
    clean = sanitize(MARKDOWN.sub(lambda match: match.group(1) or "", text), names)
    clean = re.sub(r"₹\s*([\d,.]+)", r"\1 rupees", clean)
    clean = re.sub(r"\b[A-Z]{2,8}(?=\b)", lambda match: " ".join(match[0]), clean)
    return clean.strip()


async def bounded_body(request: Request, limit: int) -> bytes:
    data = bytearray()
    async for chunk in request.stream():
        if len(data) + len(chunk) > limit:
            raise HTTPException(413, "AI_INPUT_TOO_LARGE")
        data.extend(chunk)
    return bytes(data)


async def audio_upload(request: Request) -> tuple[bytes, str, str]:
    content_type = request.headers.get("Content-Type", "")
    if not content_type.lower().startswith("multipart/form-data;") or "\r" in content_type or "\n" in content_type:
        raise HTTPException(415, "AUDIO_TYPE_UNSUPPORTED")
    limit = min(MAX_AUDIO_BYTES, setting("STT_MAX_BYTES", MAX_AUDIO_BYTES))
    body = await bounded_body(request, limit + 4096)
    try:
        envelope = BytesParser(policy=policy.default).parsebytes(
            f"Content-Type: {content_type}\r\nMIME-Version: 1.0\r\n\r\n".encode("ascii") + body
        )
        parts = list(envelope.iter_parts())
        if envelope.defects or len(parts) != 1:
            raise ValueError
        part = parts[0]
        if part.defects or part.get_param("name", header="content-disposition") != "file":
            raise ValueError
        mime = part.get_content_type()
        data = part.get_payload(decode=True)
    except (ValueError, TypeError) as exc:
        raise HTTPException(422, "INVALID_AUDIO_UPLOAD") from exc
    if mime not in FORMATS or not isinstance(data, bytes):
        raise HTTPException(415, "AUDIO_TYPE_UNSUPPORTED")
    if len(data) > limit:
        raise HTTPException(413, "AI_INPUT_TOO_LARGE")
    return data, mime, "recording." + FORMATS[mime][1]


def measure_audio(audio: bytes, mime: str) -> tuple[int, bool]:
    limit = min(30, setting("STT_MAX_SECONDS", 30))
    try:
        with av.open(BytesIO(audio), mode="r", format=FORMATS[mime][0]) as container:
            if len(container.streams.audio) != 1 or container.streams.video or container.streams.subtitles:
                raise ValueError
            duration = 0.0
            has_signal = False
            samples = av.AudioResampler(format="s16p")
            for frame in container.decode(audio=0):
                duration += frame.samples / frame.sample_rate
                if duration > limit:
                    raise HTTPException(422, "AUDIO_TOO_LONG")
                if not has_signal:
                    has_signal = any(
                        any(memoryview(plane).cast("h")[:decoded.samples])
                        for decoded in samples.resample(frame) for plane in decoded.planes
                    )
            if duration < 0.4:
                raise HTTPException(422, "AUDIO_TOO_SHORT")
            return ceil(duration), has_signal
    except (av.FFmpegError, ValueError, ZeroDivisionError) as exc:
        raise HTTPException(422, "INVALID_AUDIO") from exc


def chart_image(data_url: str) -> str:
    match = re.fullmatch(r"data:image/(png|jpeg|webp);base64,([A-Za-z0-9+/=]+)", data_url)
    if match is None:
        raise HTTPException(415, "IMAGE_TYPE_UNSUPPORTED")
    try:
        data = base64.b64decode(match[2], validate=True)
        if len(data) > MAX_IMAGE_BYTES:
            raise HTTPException(413, "AI_INPUT_TOO_LARGE")
        with Image.open(BytesIO(data), formats=[match[1].upper()]) as source:
            if source.width > 1600 or source.height > 1200 or getattr(source, "n_frames", 1) != 1:
                raise HTTPException(422, "INVALID_CHART_IMAGE")
            clean = Image.new("RGB", source.size)
            clean.paste(source.convert("RGB"))
            output = BytesIO()
            clean.save(output, format="JPEG", quality=85)
        return "data:image/jpeg;base64," + base64.b64encode(output.getvalue()).decode("ascii")
    except (OSError, ValueError, binascii.Error, Image.DecompressionBombError) as exc:
        raise HTTPException(422, "INVALID_CHART_IMAGE") from exc
