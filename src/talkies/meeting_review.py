"""Review one saved meeting line locally, without ever replacing its neighbours.

The window supplies a line index, never a path, time range or model identifier. The review
key binds the subsequent suggestion and correction to the exact recording and speaker
timeline shown. No draft, sound clip or second copy of the meeting is stored here.
"""

from __future__ import annotations

import hashlib
import logging
import math
import os
import stat
import time
from pathlib import Path
from typing import Any

from . import (
    earlier_text,
    fixed_lines,
    meeting_joins,
    meeting_review_model,
    nano_policy,
    own_words,
    passage_edit,
    redaction,
    speech_model,
)
from .live import wav_data_offset

LOG = logging.getLogger(__name__)
_RATE = meeting_review_model.SAMPLE_RATE
_OFFLINE = "The meeting model needs offline mode for local review."
_BUSY = "Talkies is still working on this recording. Try again when it finishes."
_NO_AUDIO = "No recording is available. You can still correct the passage by hand."
_UNSUPPORTED = "This passage needs a 16 kHz Talkies recording with one or two channels."


def _identity(path: Path | None) -> tuple[int, ...] | None:
    if path is None:
        return None
    try:
        info = path.lstat()
    except OSError:
        return None
    if not stat.S_ISREG(info.st_mode):
        return None
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def _key(row: dict[str, Any], index: int, audio: tuple[int, ...] | None) -> str:
    return hashlib.sha256(f"{redaction.source_key(row)}:{index}:{audio}".encode()).hexdigest()


def _interval(segment: dict[str, Any]) -> tuple[float, float]:
    try:
        start, end = float(segment["start"]), float(segment["end"])
    except (KeyError, TypeError, ValueError, OverflowError):
        raise ValueError("This line has no playback time.") from None
    if not 0 <= start < end or not math.isfinite(end) or not str(segment.get("text") or "").strip():
        raise ValueError("This line has no playback time.")
    return start, end


def _samples(path: Path, start: float, end: float, speaker: str | None) -> Any:
    """Seek to the selected passage only. A separated side never hears the opposite track."""
    import numpy as np

    if not 0 <= start < end or end - start > meeting_review_model.MAX_SECONDS:
        raise ValueError("Choose a passage up to 25 seconds long.")

    def local_file(name: str, flags: int) -> int:
        return os.open(name, flags | os.O_NOFOLLOW | os.O_NONBLOCK)

    try:
        with open(path, "rb", opener=local_file) as f:
            if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
                raise ValueError(_NO_AUDIO)
            header = wav_data_offset(f.read(4096))
            if not header or header[2] != _RATE or header[1] not in (1, 2):
                raise ValueError(_UNSUPPORTED)
            offset, channels, rate = header
            frames = (os.fstat(f.fileno()).st_size - offset) // (channels * 2)
            if end > frames / rate + 0.05:
                raise ValueError("The recording ends before this passage.")
            pos = round(start * rate)
            f.seek(offset + pos * channels * 2)
            size = (min(frames, round(end * rate)) - pos) * channels * 2
            if size <= 0:
                raise ValueError("There is no audio in this passage.")
            raw = f.read(size)
            if len(raw) != size:
                raise ValueError(earlier_text.CHANGED)
    except OSError:
        raise ValueError(_NO_AUDIO) from None
    samples = np.frombuffer(raw, dtype="<i2").reshape(-1, channels).astype(np.float32) / 32768
    if channels == 2 and speaker in ("them", "mic", "you"):
        mono = samples[:, int(speaker == "them")]
    else:
        mono = samples.mean(axis=1)
    if np.ptp(mono) == 0:
        raise ValueError("There is no sound in this passage.")
    return np.ascontiguousarray(mono)


def _row(service: Any, number: int) -> dict[str, Any]:
    row = service.store.get(number)
    if not row or row["mode"] != "meeting" or row["status"] != "saved":
        raise ValueError("Choose a saved meeting with a timed transcript.")
    if number in service._deleting | service._separating | service._writing_up:
        raise ValueError(_BUSY)
    return row


def _suggest(service: Any, row: dict[str, Any], samples: Any, model: str) -> dict[str, Any]:
    """Yield recognition to dictation and use only the installed local speech engines."""

    def check() -> None:
        if service.active or service._ending or service._finishing:
            raise ValueError("Finish recording before reviewing this passage.")

    with service.model_turns.turn(check):
        config = service.config.transcription
        if model != "large" and not config.offline:
            raise ValueError(_OFFLINE)
        try:
            if model == "large":
                with service._compare_lock:
                    result = meeting_review_model.transcribe(samples, config)
                notice = (
                    "Parakeet retried this passage after Large repeated words."
                    if result["fallback_used"]
                    else ""
                )
                text, name = result["text"], result["model"]
            else:
                engine, notice = service._engine_for(row)
                try:
                    with own_words.listening_for(service._words_to_hear(row)):
                        lines = engine.transcribe_samples(samples)
                        text = " ".join(line[2] for line in lines).strip()
                finally:
                    service._last_model_activity = time.monotonic()
                name = service._name_of(engine)
                notice = getattr(engine, "notice", None) or notice
        except meeting_review_model.ReviewError as exc:
            raise ValueError(str(exc)) from None
        except Exception as exc:  # noqa: BLE001 - no decoder output or paths
            LOG.warning("Passage recognition failed (%s)", type(exc).__name__)
            raise ValueError(
                "Couldn’t transcribe this passage. Check the model in Speech settings."
            ) from None
    if not text or nano_policy.check(text, len(samples) / _RATE):
        raise ValueError("No reliable wording was found. The original is unchanged.")
    return {
        "ok": True,
        "text": text,
        "model": speech_model.version_label(speech_model.disk_name(name)),
        "notice": notice or "",
    }


def _models(config: Any, audio: bool, seconds: float, join: bool) -> list[dict[str, Any]]:
    missing = "" if audio else _NO_AUDIO
    current = "" if config.offline else _OFFLINE
    why = missing
    if audio and seconds > meeting_review_model.MAX_SECONDS:
        why = "Choose a passage up to 25 seconds long."
    large = why or meeting_review_model.unavailable(config.language) or ""
    choices = [("current", "Meeting model", why or current), ("large", "Cohere Large", large)]
    if join:
        choices.append(("join", "Check the sentence break", missing or current))
    return [
        {"value": value, "label": label, "available": not problem, "why": problem}
        for value, label, problem in choices
    ]


def review(service: Any, number: int, request: dict[str, Any]) -> dict[str, Any]:
    action, index, shown = request.get("do"), request.get("index"), request.get("shown")
    if action not in ("options", "suggest", "apply") or type(index) is not int or index < 0:
        raise ValueError("Choose a passage to review.")
    with service._writing_lock, service._voices_lock:
        row = _row(service, number)
        if number in service._retrying:
            raise ValueError(_BUSY)
        if not shown or shown != earlier_text.shown(row):
            raise ValueError(earlier_text.CHANGED)
        meta = earlier_text.metadata_of(row)
        segments = meta.get("segments")
        if (
            meta.get("redacted")
            or meta.get("voices_status") == "working"
            or fixed_lines.text_only(row.get("edited_at"), row["text"], meta)
            or not isinstance(segments, list)
            or index >= len(segments)
            or not all(isinstance(s, dict) for s in segments)
        ):
            raise ValueError("Choose a saved meeting with a timed transcript.")
        line = segments[index]
        start, end = _interval(line)
        path = Path(str(row["audio_path"])) if row.get("audio_path") else None
        audio = _identity(path)
        key = _key(row, index, audio)
        if action != "options" and request.get("review") != key:
            raise ValueError(earlier_text.CHANGED)
        if action == "apply":
            text, voice = request.get("text"), request.get("voice")
            if (
                not isinstance(text, str)
                or not text.strip()
                or len(text) > passage_edit.MOST
                or (voice is not None and not isinstance(voice, str))
            ):
                raise ValueError("Check the text and speaker for this passage.")
            result = passage_edit.apply(service, row, index, text, voice)
    if action == "apply":
        error = service._sync_note(number)
        return {**result, **({"note_error": error} if error else {})}

    joins = meeting_joins.candidates(
        segments,
        [index + 1],
        pauses=meta.get("pauses") or (),
        duration=meta.get("duration"),
        names=(
            v["name"]
            for v in (meta.get("voices") or {}).values()
            if isinstance(v, dict) and v.get("name")
        ),
    )
    if action == "options":
        return {
            "ok": True,
            "shown": shown,
            "index": index,
            "review": key,
            "original": line["text"],
            "start": start,
            "end": end,
            "voice": passage_edit.voice_of(meta, line),
            "voices": passage_edit.voice_choices(meta, line),
            "models": _models(service.config.transcription, bool(audio), end - start, bool(joins)),
        }
    model = request.get("model")
    if model not in ("current", "large", "join") or (model == "join" and not joins):
        raise ValueError("Choose an available review option.")
    if not audio or path is None:
        raise ValueError(_NO_AUDIO)
    if model == "join":
        start, end = joins[0].start, joins[0].end

    # Protect the in-use engine from idle release just like a whole recording retry.
    # Never hold a write lock or capture lock across a model load or recognition.
    with service._writing_lock:
        if (
            number in service._retrying
            or _key(_row(service, number), index, _identity(path)) != key
        ):
            raise ValueError(earlier_text.CHANGED)
        service._retrying.add(number)
    try:
        samples = _samples(path, start, end, line.get("heard") or line.get("speaker"))
        if audio != _identity(path):
            raise ValueError(earlier_text.CHANGED)
        answer = _suggest(service, row, samples, model)
        if model == "join":
            proposal = meeting_joins.propose(joins[0], answer["text"])
            if not proposal:
                raise ValueError(
                    "The surrounding words didn’t confirm a change to this sentence break."
                )
            answer["text"] = proposal["after"]
            answer["notice"] = " ".join(
                filter(
                    None, [answer["notice"], "Only punctuation was checked against the next line."]
                )
            )
        with service._writing_lock:
            if _key(_row(service, number), index, _identity(path)) != key:
                raise ValueError(earlier_text.CHANGED)
            return answer
    finally:
        with service._writing_lock:
            service._retrying.discard(number)
