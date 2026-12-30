"""Explicit transcription of one external WAV using a caller's provider credentials.

Contracts checked on 2026-12-31 against Cloudflare's Whisper model input/output schemas,
Workers AI REST API reference, and Groq's speech-to-text documentation.
The fixed HTTPS endpoints bypass AI Gateway and do not follow redirects. A provider's
retention settings still apply. No billed request is retried and no key is persisted.
"""

from __future__ import annotations

import base64
import http.client
import io
import json
import re
import secrets
import time
import wave
from dataclasses import dataclass
from typing import Any

from . import outbound

WHISPER = "@cf/openai/whisper"
TURBO = "@cf/openai/whisper-large-v3-turbo"
GROQ = "whisper-large-v3-turbo"
MODELS = (WHISPER, TURBO, GROQ)
MAX_WAV = 24 * 1024 * 1024
MAX_RESPONSE = 4 * 1024 * 1024
REQUEST_TIMEOUT = 35.0
_ACCOUNT = re.compile(r"[0-9a-fA-F]{32}\Z")


@dataclass(frozen=True, slots=True)
class Result:
    text: str
    model: str
    seconds: float
    vtt: str | None = None


class Error(RuntimeError):
    """A short local code, with no provider response, key or transcript in the message."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(f"Speech API request failed ({code}).")


def trip(model: str) -> outbound.Trip:
    if model not in MODELS:
        raise Error("unsupported_model")
    return outbound.Trip(
        outbound.SENT,
        "Groq" if model == GROQ else "Cloudflare",
        why="speech_api",
        what="one external recording",
    )


def _audio(wav: bytes) -> bytes:
    """Verify the bounded PCM recording and discard all non-audio WAV chunks."""

    if not isinstance(wav, bytes) or not 44 <= len(wav) <= MAX_WAV:
        raise Error("invalid_wav")
    try:
        with wave.open(io.BytesIO(wav), "rb") as audio:
            channels, rate = audio.getnchannels(), audio.getframerate()
            frames = audio.getnframes()
            if (
                channels not in (1, 2)
                or audio.getsampwidth() != 2
                or not 8000 <= rate <= 48000
                or audio.getcomptype() != "NONE"
            ):
                raise Error("invalid_wav")
            if not 0.08 <= frames / rate <= 120:
                raise Error("duration_out_of_range")
            data = audio.readframes(frames)
            if len(data) != frames * channels * 2:
                raise Error("invalid_wav")
        clean = io.BytesIO()
        with wave.open(clean, "wb") as audio:
            audio.setparams((channels, 2, rate, 0, "NONE", ""))
            audio.writeframes(data)
        return clean.getvalue()
    except (EOFError, OSError, wave.Error):
        raise Error("invalid_wav") from None


def _multipart(wav: bytes) -> tuple[bytes, str]:
    boundary = "talkies-" + secrets.token_hex(24)
    while boundary.encode() in wav:
        boundary = "talkies-" + secrets.token_hex(24)
    fields = {"model": GROQ, "response_format": "json", "temperature": "0"}
    body = b"".join(
        (
            f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'
        ).encode()
        for name, value in fields.items()
    )
    body += (
        f'--{boundary}\r\nContent-Disposition: form-data; name="file"; '
        'filename="recording.wav"\r\nContent-Type: audio/wav\r\n\r\n'
    ).encode()
    body += wav + f"\r\n--{boundary}--\r\n".encode()
    return body, f"multipart/form-data; boundary={boundary}"


def _request(
    going: outbound.Going, model: str, account_id: str, key: str, wav: bytes
) -> dict[str, Any]:
    if model == GROQ:
        host, path = "api.groq.com", "/openai/v1/audio/transcriptions"
        body, content_type = _multipart(wav)
    else:
        host = "api.cloudflare.com"
        path = f"/client/v4/accounts/{account_id}/ai/run/{model}"
        if model == WHISPER:
            body, content_type = wav, "application/octet-stream"
        else:
            body = json.dumps(
                {"audio": base64.b64encode(wav).decode("ascii"), "task": "transcribe"}
            ).encode()
            content_type = "application/json"
    destination = trip(model)
    outbound.check(destination)
    connection = None
    try:
        connection = outbound.https(host, timeout=REQUEST_TIMEOUT)
        going.stop = connection.close
        connection.connect()
        outbound.check(destination)
        going.left = True  # A partial write can already have disclosed audio.
        connection.request(
            "POST",
            path,
            body=body,
            headers={
                "Authorization": f"Bearer {key}",
                "Content-Type": content_type,
                "Content-Length": str(len(body)),
                "Accept": "application/json",
            },
        )
        answer = connection.getresponse()
        if not 200 <= answer.status < 300:
            raise Error(f"http_{answer.status}")
        raw = answer.read(MAX_RESPONSE + 1)
        if len(raw) > MAX_RESPONSE:
            raise Error("response_too_large")
        try:
            result = json.loads(raw)
        except (ValueError, UnicodeDecodeError, RecursionError):
            raise Error("invalid_response") from None
        if not isinstance(result, dict):
            raise Error("invalid_response")
        if model != GROQ:
            if result.get("success") is not True or result.get("errors"):
                raise Error("provider_failed")
            result = result.get("result")
            if not isinstance(result, dict):
                raise Error("invalid_response")
        return result
    except outbound.Blocked:
        raise
    except (OSError, http.client.HTTPException):
        raise Error("connection_failed") from None
    finally:
        going.stop = None
        if connection is not None:
            connection.close()


def _string(value: Any) -> str:
    if not isinstance(value, str):
        raise Error("invalid_response")
    try:
        if len(value.encode("utf-8")) > MAX_RESPONSE:
            raise Error("response_too_large")
    except UnicodeError:
        raise Error("invalid_response") from None
    return value


def transcribe(wav: bytes, *, model: str, key: str, account_id: str = "") -> Result:
    """Send one explicitly authorized PCM16 WAV. Caller owns choosing and disclosing the file.

    The provider key is used only in its authorization header. Optional VTT is returned as
    untrusted provider content for the caller to validate before rendering or writing it.
    """

    destination = trip(model)
    if (
        not isinstance(key, str)
        or not 1 <= len(key) <= 512
        or any(ord(char) < 33 or ord(char) > 126 for char in key)
    ):
        raise Error("invalid_key")
    if model != GROQ and (not isinstance(account_id, str) or not _ACCOUNT.fullmatch(account_id)):
        raise Error("invalid_account_id")
    outbound.check(destination)
    wav = _audio(wav)
    started = time.monotonic()
    with outbound.leave(destination, left=False) as going:
        answer = _request(going, model, account_id, key, wav)
        text = _string(answer.get("text"))
        vtt = answer.get("vtt") if model != GROQ else None
        return Result(
            text,
            model,
            time.monotonic() - started,
            _string(vtt) if vtt is not None else None,
        )
