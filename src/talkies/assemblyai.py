"""Explicit, billed EU AssemblyAI transcription of one WAV. Never used by local transcription.

Wire formats verified against AssemblyAI's Sync STT and v2 transcript references on
2026-12-31. Sync has no delete endpoint. Async deletion also removes its uploaded audio,
but an interrupted upload or submission can leave remote data without a known job ID.
No API key, response body or uploaded-audio URL is saved or included in errors.
"""

from __future__ import annotations

import contextlib
import http.client
import io
import json
import re
import secrets
import time
import wave
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

from . import outbound

SYNC = "universal-3-6-pro"
ASYNC = "assemblyai-stt-3-7"
MODELS = (SYNC, ASYNC)
MAX_WAV = 64 * 1024 * 1024
MAX_RESPONSE = 4 * 1024 * 1024
REQUEST_TIMEOUT = 35.0
POLL_TIMEOUT = 300.0
POLL_INTERVAL = 2.0
_ID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\Z")
TRIP = outbound.Trip(
    outbound.SENT, "AssemblyAI", why="compare_cloud", what="one external recording"
)


@dataclass(frozen=True, slots=True)
class Result:
    text: str
    model: str
    cleanup: str
    seconds: float
    remote_id: str = ""


class Error(RuntimeError):
    """Safe short codes for the CLI. ``remote_id`` is a validated UUID, when known."""

    def __init__(self, code: str, *, cleanup: str = "not_sent", remote_id: str = "") -> None:
        self.code = code
        self.cleanup = cleanup
        self.remote_id = remote_id
        super().__init__(f"AssemblyAI transcription failed ({code}). Cloud cleanup: {cleanup}.")


def _wav_seconds(wav: bytes) -> float:
    if not isinstance(wav, bytes) or not 44 <= len(wav) <= MAX_WAV:
        raise Error("invalid_wav")
    try:
        with wave.open(io.BytesIO(wav), "rb") as audio:
            frames = audio.getnframes()
            width = audio.getsampwidth() * audio.getnchannels()
            if (
                audio.getcomptype() != "NONE"
                or audio.getnchannels() not in (1, 2)
                or audio.getsampwidth() not in (1, 2, 3, 4)
                or not 8000 <= audio.getframerate() <= 192000
                or frames < 1
                or frames * width > len(wav)
                or len(audio.readframes(frames)) != frames * width
            ):
                raise Error("invalid_wav")
            return frames / audio.getframerate()
    except (wave.Error, EOFError, OSError):
        raise Error("invalid_wav") from None


def _request(
    going: outbound.Going,
    host: str,
    method: str,
    path: str,
    key: str,
    body: bytes = b"",
    *,
    content_type: str = "application/json",
    model: str = "",
    timeout: float = REQUEST_TIMEOUT,
) -> dict[str, Any]:
    """A fresh direct TLS connection. Redirects and proxy environment variables are unused."""

    outbound.check(TRIP)
    connection = outbound.https(host, timeout=timeout)
    going.stop = connection.close
    try:
        connection.connect()
        outbound.check(TRIP)  # also honor a switch changed while waiting for a prior request
        going.left = True  # a partial write can already have disclosed audio
        headers = {
            "Authorization": key,
            "Content-Type": content_type,
            "Content-Length": str(len(body)),
            "Accept": "application/json",
        }
        if model:
            headers["X-AAI-Model"] = model
        connection.request(method, path, body=body, headers=headers)
        answer = connection.getresponse()
        if not 200 <= answer.status < 300:
            # Never echo response content, status reason or Location, which may contain secrets.
            raise Error(f"http_{answer.status}")
        data = answer.read(MAX_RESPONSE + 1)
        if len(data) > MAX_RESPONSE:
            raise Error("response_too_large")
        try:
            result = json.loads(data)
        except (ValueError, UnicodeDecodeError, RecursionError):
            raise Error("invalid_response") from None
        if not isinstance(result, dict):
            raise Error("invalid_response")
        return result
    except outbound.Blocked:
        raise
    except (OSError, http.client.HTTPException):
        raise Error("connection_failed") from None
    finally:
        going.stop = None
        connection.close()


def _text(answer: dict[str, Any]) -> str:
    text = answer.get("text")
    if not isinstance(text, str):
        raise Error("invalid_response")
    try:
        if len(text.encode("utf-8")) > MAX_RESPONSE:
            raise Error("invalid_response")
    except UnicodeError:
        raise Error("invalid_response") from None
    return text


def _upload_url(answer: dict[str, Any]) -> str:
    value = answer.get("upload_url")
    if not isinstance(value, str) or len(value) > 200:
        raise Error("invalid_upload_response")
    try:
        parts = urlsplit(value)
    except ValueError:
        raise Error("invalid_upload_response") from None
    if (
        parts.scheme != "https"
        or parts.netloc not in ("cdn.eu.assemblyai.com", "cdn.assemblyai.com")
        or parts.query
        or parts.fragment
        or not parts.path.startswith("/upload/")
        or not _ID.fullmatch(parts.path.removeprefix("/upload/"))
    ):
        raise Error("invalid_upload_response")
    return value


def _sync(going: outbound.Going, wav: bytes, key: str) -> str:
    boundary = "talkies-" + secrets.token_hex(24)
    while boundary.encode() in wav:
        boundary = "talkies-" + secrets.token_hex(24)
    body = (
        (
            f'--{boundary}\r\nContent-Disposition: form-data; name="config"\r\n'
            'Content-Type: application/json\r\n\r\n{"language_codes":["en"]}\r\n'
            f'--{boundary}\r\nContent-Disposition: form-data; name="audio"; '
            'filename="benchmark.wav"\r\nContent-Type: audio/wav\r\n\r\n'
        ).encode()
        + wav
        + f"\r\n--{boundary}--\r\n".encode()
    )
    answer = _request(
        going,
        "sync.eu.assemblyai.com",
        "POST",
        "/v1/transcribe",
        key,
        body,
        content_type=f"multipart/form-data; boundary={boundary}",
        model=SYNC,
    )
    return _text(answer)


def _async(going: outbound.Going, wav: bytes, key: str) -> tuple[str, str, str]:
    remote_id = ""
    cleanup = "upload_unknown"
    error: Error | None = None
    text = ""
    try:
        url = _upload_url(
            _request(
                going,
                "api.eu.assemblyai.com",
                "POST",
                "/v2/upload",
                key,
                wav,
                content_type="application/octet-stream",
            )
        )
        cleanup = "job_unknown"
        body = json.dumps(
            {
                "audio_url": url,
                "speech_models": [ASYNC],
                "language_code": "en",
                "language_detection": False,
                "disfluencies": False,
            }
        ).encode()
        answer = _request(going, "api.eu.assemblyai.com", "POST", "/v2/transcript", key, body)
        candidate = answer.get("id")
        if not isinstance(candidate, str) or not _ID.fullmatch(candidate):
            raise Error("invalid_job_id")
        remote_id = candidate
        cleanup = "delete_failed"
        deadline = time.monotonic() + POLL_TIMEOUT
        while True:
            if answer.get("id") != remote_id:
                raise Error("job_mismatch")
            status = answer.get("status")
            if status == "completed":
                if answer.get("speech_model_used") != ASYNC:
                    raise Error("model_mismatch")
                text = _text(answer)
                break
            if status == "error":
                raise Error("transcription_failed")
            if status not in ("queued", "processing"):
                raise Error("invalid_job_status")
            remaining = deadline - time.monotonic()
            if remaining <= POLL_INTERVAL:
                raise Error("poll_timeout")
            time.sleep(POLL_INTERVAL)
            answer = _request(
                going,
                "api.eu.assemblyai.com",
                "GET",
                f"/v2/transcript/{remote_id}",
                key,
                timeout=min(REQUEST_TIMEOUT, remaining - POLL_INTERVAL),
            )
    except Error as caught:
        error = caught
    except outbound.Blocked:
        error = Error("sending_blocked")
    except KeyboardInterrupt:
        error = Error("cancelled")
    finally:
        if remote_id:
            # Also run on cancellation. A changed Never send switch can block this request.
            with contextlib.suppress(Error, outbound.Blocked):
                deleted = _request(
                    going,
                    "api.eu.assemblyai.com",
                    "DELETE",
                    f"/v2/transcript/{remote_id}",
                    key,
                )
                if deleted.get("id") == remote_id and not deleted.get("error"):
                    # DELETE returns the transcript object, not a new status enum.
                    cleanup = "deleted"
        if cleanup != "deleted":
            going.failed = True
    if error is not None:
        raise Error(error.code, cleanup=cleanup, remote_id=remote_id) from None
    return text, cleanup, remote_id


def transcribe(wav: bytes, *, key: str, model: str) -> Result:
    """Transcribe one explicitly chosen English WAV using a caller-supplied, unpersisted key.

    ``seconds`` includes transfer, polling and deletion. ``model`` identifies the requested
    Sync route or the validated async model used. ``not_applicable`` for Sync makes no
    retention guarantee. Async cleanup failures preserve the known ID for manual recovery.
    No billed request is retried. Unknown uploads/jobs need checking in the provider account.
    """

    if model not in MODELS:
        raise Error("unsupported_model")
    if (
        not isinstance(key, str)
        or not 1 <= len(key) <= 512
        or any(ord(char) < 33 or ord(char) > 126 for char in key)
    ):
        raise Error("invalid_key")
    duration = _wav_seconds(wav)
    if duration < 0.08 or (model == SYNC and duration > 1200):
        raise Error("duration_out_of_range")
    start = time.monotonic()
    with outbound.leave(TRIP, left=False) as going:
        if model == SYNC:
            try:
                text = _sync(going, wav, key)
            except Error as error:
                raise Error(error.code, cleanup="not_applicable") from None
            return Result(text, SYNC, "not_applicable", time.monotonic() - start)
        text, cleanup, remote_id = _async(going, wav, key)
        return Result(text, ASYNC, cleanup, time.monotonic() - start, remote_id)
