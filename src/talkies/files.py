"""Audio and video files added in the window, transcribed and kept in History.

A file goes through these states, one file at a time after the first:

    receiving     the window is sending it (dashboard.py); it is written to a folder of its own
    waiting       another file is ahead of it
    reading       its sound is being decoded (decode.py), and the copy sent is then deleted
    transcribing  in pieces of at most 25 s, with a progress and a measured time left
    saving        for a moment
    voices        it is in History; the people speaking are being told apart
    done          or ``failed``, with why

The speech model is shared with dictation, and dictation comes first: model_turns.py.

Nothing is kept of a file that is cancelled or fails, nor of one under way when Talkies stops:
the user has it, and can add it again.
"""

from __future__ import annotations

import errno
import logging
import os
import re
import secrets
import shutil
import sqlite3
import threading
import time
from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, BinaryIO

from . import decode, fixed_lines, model_turns, own_words, speech_model
from .config import data_dir
from .live import LiveTranscript, format_segments, speech_finder
from .seams import ABBREVIATIONS
from .store import write_note
from .transcriber import in_language

LOG = logging.getLogger(__name__)

# The most one file may be. Only its sound is kept (115 MB an hour), but the whole file has to
# arrive first: 4 GB is about two hours of a screen recording or a phone's video in 1080p.
MAX_BYTES = 4 * 1024**3
# The longest: more than any meeting or lecture, and telling voices apart holds all of a
# recording in memory (230 MB an hour).
MAX_SECONDS = 6 * 3600.0
SPARE_BYTES = 1024**3  # left free on the disk, whatever the file's size
BLOCK_BYTES = 1024 * 1024
STALL_SECONDS = 60.0  # a file announced and not sent, or stopped half way, is given up
KEPT_JOBS = 30  # finished ones listed until dismissed, the oldest dropped first

_PHONE_EXPORT = (
    r"Talkies_([0-9]{8}T[0-9]{6}Z)_"
    r"(?i:[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})"
)
_PHONE_NAME = re.compile(
    _PHONE_EXPORT + r"(?: (?:[0-9]+|[(][0-9]+[)]))?[.]wav"  # Files and AirDrop number duplicates.
)


# The names recorders give by themselves: "New Recording 4", "Voice 012", "PTT-20260305-WA0003",
# "20260305_111000", "WhatsApp Audio 2026-03-05 at 11.10.00 AM". A word of anybody's own in it,
# and it is a name.
_GIVEN_BY_RECORDER = re.compile(
    r"(?:(?:new|my)[ _-]|whatsapp[ _-](?=audio|ptt|video|voice))?"
    r"(?:recording|recorder|record|rec|aud|ptt|(?:voice|audio|sound)"
    r"(?:[ _-]?(?:memo|note|recorder|recording))?|(?<=whatsapp[ _-])video|memo|note|untitled)?"
    r"(?:[\W\d_]|(?<=\d)[tz](?![a-z])|wa(?=\d)|copy$"
    r"|(?<=\d[\W_])at(?=[\W_]\d)|(?:(?<=\d)|(?<=\d[\W_]))[ap]m(?![a-z]))*",
    re.IGNORECASE,
)
TITLE_LENGTH = 60
TITLE_WORDS = 4  # fewer, such as "Okay", tell no recording from another


# Each piece ends at the quietest moment of its last 4 s, as a meeting's do (live.py). The first
# are the length a meeting's live transcript uses. Where the model takes them quickly (on a GPU),
# the rest are longer, which gives it more to go on; where one takes more than SLOW_SECONDS (on a
# processor) they stay short, so that a dictation never waits long for one.
PIECE_SECONDS = (10.0, 12.0)  # (enough for a piece, the most)
LONG_PIECE_SECONDS = (20.0, 25.0)
SLOW_SECONDS = 1.5
READ_SECONDS = 60.0  # read from the WAV at a time
ESTIMATE_AFTER_SECONDS = 2.0  # measured for this long before a time left is given

WORKING = ("receiving", "waiting", "reading", "transcribing", "saving", "voices")
CANCELLABLE = ("receiving", "waiting", "reading", "transcribing")


class FileError(ValueError):
    """A file that can't be taken or transcribed, said for the user."""


class _Cancelled(BaseException):
    """Not an Exception: the transcript keeps what it has heard when a part of it fails."""


def from_phone(name: str) -> bool:
    """Whether the native phone apps exported it. It stays private however it was copied or
    converted since: "… copy.wav", "Copy of …", "… (1).m4a"."""

    return re.search(_PHONE_EXPORT, name, re.IGNORECASE) is not None


def phone_recording_time(name: str) -> datetime | None:
    """The UTC start preserved in the native phone apps' original WAV export names."""

    if not (match := _PHONE_NAME.fullmatch(name)):
        return None
    try:
        made = datetime.strptime(match[1], "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC)
    except ValueError:
        return None
    return decode.recording_time(made.isoformat())


def unnamed(name: str) -> bool:
    """Whether a phone's recording has only the name its recorder gave it."""

    return from_phone(name) or _GIVEN_BY_RECORDER.fullmatch(Path(name).stem.strip()) is not None


def title_from(text: str) -> str:
    """A title for a recording nobody named: how it begins. No model is asked."""

    from .landing import first_words

    said: list[str] = []
    for sentence in re.split(r"(?<=[.!?\u0964\u3002])\s+", " ".join(text.split())):
        said += sentence.split()
        if len(said) >= TITLE_WORDS and said[-1].rstrip(".").lower() not in ABBREVIATIONS:
            break
    return first_words(" ".join(said), TITLE_LENGTH).rstrip(" .,;:\u0964\u3002")


@dataclass(slots=True)
class Job:
    id: str
    name: str  # as the user knows it: "Interview with Asha.mp4"
    bytes: int
    path: Path  # the copy the window sent
    state: str = "receiving"
    received: int = 0
    progress: float | None = None  # of this state, 0 to 1
    seconds: float | None = None  # how long it plays
    eta: float | None = None  # seconds left to transcribe
    transcript_id: int | None = None
    error: str = ""
    inbox_sha256: str | None = None  # explicit recording inbox import, private by default
    made: datetime | None = None  # when it was recorded, where its file says so
    phone: bool = False  # native phone export, including a direct upload: private by default
    own: bool = False  # from a folder of the user's own thoughts: a voice note, and not private
    sending: bool = False  # the window's request for it is open
    touched: float = field(default_factory=time.monotonic)
    cancelled: threading.Event = field(default_factory=threading.Event)
    stop: Callable[[], None] | None = None  # kills the process decoding it

    @property
    def title(self) -> str:
        if self.phone:
            return "Phone recording"
        return Path(self.name).stem.strip() or self.name

    @property
    def private(self) -> bool:
        return not self.own and (bool(self.inbox_sha256) or self.phone)

    @property
    def mode(self) -> str:
        return "note" if self.own else "meeting"

    def check(self) -> None:
        if self.cancelled.is_set():
            raise _Cancelled

    def public(self) -> dict[str, Any]:
        progress = self.progress
        if self.state == "receiving":
            progress = self.received / self.bytes
        return {
            "id": self.id,
            "name": self.name,
            "bytes": self.bytes,
            "state": self.state,
            "progress": None if progress is None else round(min(progress, 1.0), 3),
            "seconds": self.seconds,
            "eta": None if self.eta is None else round(self.eta),
            "transcript_id": self.transcript_id,
            "error": self.error,
            "can_cancel": self.state in CANCELLABLE,
            "private": self.private,
        }


class FileJobs:
    """The files added since Talkies started: what the window lists, and the thread that works
    through them. The thread is there only while there is something to do."""

    def __init__(self, service: Any, folder: Path) -> None:
        self.service = service
        self.folder = folder  # Talkies' own, emptied when it starts serving (clear_leftovers)
        self._lock = threading.Lock()
        self._jobs: dict[str, Job] = {}  # in the order added
        self._thread: threading.Thread | None = None
        self._speed: float | None = None  # seconds of sound a second, by the last file
        self._closed = False

    def clear_leftovers(self) -> None:
        """Delete what a crash or a forced quit left. Only for the Talkies that serves, before a
        window can send it a file: another process may make a service of its own, and must not
        delete what this one is working on."""

        shutil.rmtree(self.folder, ignore_errors=True)

    # ---- what the window asks ------------------------------------------------------------------

    @property
    def busy(self) -> bool:
        """Something would be lost if Talkies restarted now."""

        self._expire()
        with self._lock:
            return any(job.state in WORKING for job in self._jobs.values())

    def listing(self) -> dict[str, Any]:
        self._expire()
        with self._lock:
            jobs = [job.public() for job in self._jobs.values()]
        return {"ok": True, "files": jobs, "max_bytes": MAX_BYTES}

    def add(
        self,
        name: Any,
        size: Any,
        *,
        inbox_sha256: str | None = None,
        made: datetime | None = None,
        own: bool = False,
    ) -> dict[str, Any]:
        """Make room for a file the window is about to send, or say why it can't come."""

        if not isinstance(size, int) or isinstance(size, bool) or size <= 0:
            raise FileError("This file is empty")
        if size > MAX_BYTES:
            raise FileError(
                f"This file is {_size(size)}, and the most Talkies takes is {_size(MAX_BYTES)}. "
                "Save only its sound first (Export As, Audio Only, in most players)."
            )
        if not self.service.model_ready():
            raise FileError("Download the speech model first")
        if time.monotonic() < self.service._held_until:
            raise FileError("Talkies is being updated. Add the file again in a minute.")
        self.folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        if shutil.disk_usage(self.folder).free < size + SPARE_BYTES:
            raise FileError(f"There isn’t enough free space on the disk for {_size(size)}")
        label = " ".join(re.sub(r"[\x00-\x1f\x7f/\\]+", " ", str(name or "")).split())[-200:]
        suffix = Path(label).suffix.lower()
        key = secrets.token_hex(8)
        path = self.folder / f"{key}{suffix if re.fullmatch(r'[.][a-z0-9]{1,5}', suffix) else ''}"
        name = label or "Recording"
        # Clock skew can invalidate a timestamp without revoking the privacy default.
        phone = from_phone(name)
        job = Job(
            key, name, size, path, inbox_sha256=inbox_sha256,
            made=phone_recording_time(name) or made, phone=phone, own=own,
        )  # fmt: skip
        with self._lock:
            if self._closed:
                raise FileError("Talkies is stopping")
            self._jobs[key] = job
            finished = [k for k, j in self._jobs.items() if j.state not in WORKING]
            for old in finished[: max(0, len(self._jobs) - KEPT_JOBS)]:
                del self._jobs[old]
        return {"ok": True, "file": job.public()}

    def receive(self, key: str, stream: BinaryIO, length: int) -> dict[str, Any]:
        """The file itself, ``length`` bytes of ``stream``, written as they come."""

        with self._lock:
            job = self._jobs.get(key)
            if job is None or job.state != "receiving" or job.sending:
                raise FileError("Talkies isn’t expecting this file")
            if length != job.bytes:
                raise FileError("This file changed while it was being added")
            job.sending = True
        try:
            handle = os.open(job.path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(handle, "wb") as out:
                while job.received < length:
                    job.check()
                    block = stream.read(min(BLOCK_BYTES, length - job.received))
                    if not block:
                        raise FileError("The whole file didn’t arrive. Add it again.")
                    out.write(block)
                    job.received += len(block)
                    job.touched = time.monotonic()
        except _Cancelled as exc:
            self._forget(job)
            raise FileError("Cancelled") from exc
        except Exception as exc:
            problem = _said(exc, "The whole file didn’t arrive. Add it again.")
            self._fail(job, problem)
            raise FileError(problem) from exc
        with self._lock:
            # Cancelled after the last block's check: while it is being sent, the copy is left
            # to be cleaned up here, and from here on it isn't.
            cancelled = job.cancelled.is_set()
            job.sending = False
            if not cancelled:
                job.state = "waiting"
                if self._thread is None:
                    self._thread = threading.Thread(target=self._work, name="talkies-files")
                    self._thread.daemon = True
                    self._thread.start()
        if cancelled:
            self._forget(job)
            raise FileError("Cancelled")
        return {"ok": True, "file": job.public()}

    def cancel(self, key: str) -> dict[str, Any]:
        """Stop a file, or take a finished one off the list."""

        with self._lock:
            job = self._jobs.get(key)
            if job is None:
                return {"ok": True}
            if job.state in ("saving", "voices"):
                raise FileError("It’s in History already; its voices are being told apart")
            under_way = job.sending or job.state in ("reading", "transcribing")
            job.cancelled.set()
            stop = job.stop
            del self._jobs[key]
        if stop is not None:
            stop()
        if not under_way:  # else whoever has it cleans up when it notices
            self._forget(job)
        return {"ok": True}

    def close(self) -> None:
        """Talkies is stopping: nothing half done stays behind."""

        with self._lock:
            self._closed = True
            jobs, self._jobs = list(self._jobs.values()), {}
            thread = self._thread
        for job in jobs:
            job.cancelled.set()
            if job.stop is not None:
                job.stop()
        if thread is not None:
            thread.join(timeout=5)
        shutil.rmtree(self.folder, ignore_errors=True)

    # ---- the thread ----------------------------------------------------------------------------

    def _work(self) -> None:
        while True:
            with self._lock:
                job = next((job for job in self._jobs.values() if job.state == "waiting"), None)
                if job is None or self._closed:
                    self._thread = None
                    return
                job.state = "reading"
            wav = self.folder / f"{job.id}-sound.wav"
            try:
                self._run(job, wav)
            except _Cancelled:
                self._forget(job)
            except Exception as exc:
                if job.cancelled.is_set():  # killed while it was read
                    self._forget(job)
                else:
                    LOG.warning("File not transcribed: %s", exc, exc_info=not _expected(exc))
                    self._fail(job, _said(exc, "Something went wrong"))
            finally:
                wav.unlink(missing_ok=True)

    def _run(self, job: Job, wav: Path) -> None:
        clock = time.monotonic()

        def read(done: float, total: float | None) -> None:
            job.progress = done / total if total else None

        def started(kill: Callable[[], None]) -> None:
            job.stop = kill
            if job.cancelled.is_set():
                kill()

        def recorded(made: datetime) -> None:
            job.made = made

        try:
            job.seconds = decode.to_wav(
                job.path,
                wav,
                max_seconds=MAX_SECONDS,
                progress=read,
                started=started,
                recorded=recorded if job.inbox_sha256 or job.phone else None,
            )
        finally:
            job.stop = None
            job.path.unlink(missing_ok=True)
        job.check()
        LOG.info("File read: %.0f s of sound in %.1f s", job.seconds, time.monotonic() - clock)
        job.progress = 0.0
        job.eta = job.seconds / self._speed if self._speed else None
        job.state = "transcribing"
        clock = time.monotonic()
        transcript = _Transcript(self, job, wav)
        transcript.run()
        took = time.monotonic() - clock
        LOG.info(
            "File transcribed: %.0f s of sound in %.1f s, waiting %.1f s of them for recordings",
            job.seconds,
            took,
            transcript.waited,
        )
        sound = self._save(job, wav, transcript, took)
        job.progress = job.eta = None
        if sound is not None:
            job.state = "voices"
            _tell_voices_apart(self.service, job.transcript_id, sound)
        job.state = "done"
        if job.own:
            return  # notes are written up when somebody asks
        try:
            # This path saves a new meeting. Retrying a saved transcript does not queue it again.
            self.service._auto_analyze_meeting(job.transcript_id)
        except Exception:  # analysis cannot undo a successfully imported recording
            LOG.exception("Could not queue automatic file meeting analysis")

    def _save(self, job: Job, wav: Path, transcript: _Transcript, took: float) -> Path | None:
        """Put it in History; its sound, when voices are to be told apart in it."""

        if not transcript.segments():
            raise FileError("No speech was heard in this file")
        with self._lock:
            job.check()
            job.state = "saving"
        now = datetime.now().astimezone()
        stamp = now.strftime("%Y-%m-%d_%H-%M-%S-%f")
        sound = data_dir() / "recordings" / f"{stamp}-{job.mode}.wav"
        sound.parent.mkdir(parents=True, exist_ok=True)
        os.replace(wav, sound)
        try:
            return _keep(self.service, job, sound, transcript, job.made or now, took)
        except BaseException:
            sound.unlink(missing_ok=True)
            raise

    # ---- taking turns with recordings ----------------------------------------------------------

    def turn(self, job: Job) -> AbstractContextManager[float]:
        """Have the model for one piece of a file, once it may; how long that took to come."""

        def check() -> None:
            job.check()
            if self._closed:
                raise _Cancelled

        return self.service.model_turns.turn(check)

    def measured(self, speed: float) -> None:
        self._speed = speed

    # ---- ends ----------------------------------------------------------------------------------

    def _fail(self, job: Job, problem: str) -> None:
        job.path.unlink(missing_ok=True)
        with self._lock:
            job.sending = False
            job.state, job.error = "failed", problem
            job.progress = job.eta = None

    def _forget(self, job: Job) -> None:
        job.path.unlink(missing_ok=True)
        with self._lock:
            self._jobs.pop(job.id, None)

    def _expire(self) -> None:
        """A file announced whose sending never began: the window was closed."""

        now = time.monotonic()
        with self._lock:
            for job in list(self._jobs.values()):
                announced = job.state == "receiving" and not job.sending
                if announced and now - job.touched > STALL_SECONDS:
                    del self._jobs[job.id]


class _Transcript(LiveTranscript):
    """A decoded file, transcribed as a meeting's live transcript is, as fast as it is let."""

    def __init__(self, jobs: FileJobs, job: Job, wav: Path) -> None:
        self.jobs, self.job = jobs, job
        self.waited = 0.0
        self._began = 0.0
        self.language: tuple[str, float] | None = None  # heard, where that is left to the model
        engine, _notice = self.engine()
        careful = getattr(engine, "transcribe_words", None) is not None
        super().__init__(
            wav,
            self._hear,
            chunk_seconds=PIECE_SECONDS[0],
            max_chunk_seconds=PIECE_SECONDS[1],
            fill_holes=self._hear_again if careful else None,
            retry_tail=not careful,
            speech=self._speech_in,
            read_seconds=READ_SECONDS,
        )

    def engine(self) -> tuple[Any, str | None]:
        """The model meetings are transcribed with, asked for each piece: Settings may change
        it meanwhile, and a file shouldn't keep the old one in memory for an hour."""

        service = self.jobs.service
        with service._capture_lock:  # it may let go of one that a meeting is starting with
            return service._meeting_engine()

    def run(self) -> None:
        engine, _notice = self.engine()
        load = getattr(engine, "load", None)
        if load is not None and not getattr(engine, "loaded", True):
            with self.jobs.turn(self.job):
                load()  # before the clock starts: a slow start says nothing about the rest
        self.language = model_turns.one_language(
            engine, model_turns.stretches(self.path), lambda: self.jobs.turn(self.job)
        )
        began = time.monotonic()
        self._began = began
        while self.unread():
            self.step()
        self.step(final=True)
        done = time.monotonic() - began - self.waited
        if self.job.seconds and done >= ESTIMATE_AFTER_SECONDS:
            self.jobs.measured(self.job.seconds / done)

    def _estimate(self) -> None:
        took, total = time.monotonic() - self._began, self.job.seconds
        done = self._pending_start  # up to where the next piece starts
        if not total:
            return
        self.job.progress = done / total
        if done and took >= ESTIMATE_AFTER_SECONDS:
            self.job.eta = max(0.0, total - done) * took / done

    def _transcribe_chunk(self, chunk: Any, start: float) -> None:
        waited, clock = self.waited, time.monotonic()
        super()._transcribe_chunk(chunk, start)
        took = time.monotonic() - clock - (self.waited - waited)
        quick = took * LONG_PIECE_SECONDS[1] / max(len(chunk) / self.rate, 1.0)
        length = LONG_PIECE_SECONDS if quick <= SLOW_SECONDS else PIECE_SECONDS
        self.chunk_seconds, self.max_chunk_seconds = length
        self.jobs.service._last_model_activity = time.monotonic()
        self._estimate()

    def _hear(self, mono: Any, *, careful: bool = False) -> list[tuple[Any, ...]]:
        listed = own_words.listening_for(self.jobs.service._words_to_hear())
        with self.jobs.turn(self.job) as waited, listed:
            self.waited += waited
            engine, _notice = self.engine()
            if self.language and model_turns.hears_the_language(engine):  # as Settings are now
                return in_language(engine, self.language[0]).transcribe_samples(mono)
            words = getattr(engine, "transcribe_words", None)
            if words is None:
                return [] if careful else engine.transcribe_samples(mono)
            return words(mono, careful=True) if careful else words(mono)

    def _hear_again(self, mono: Any) -> list[tuple[Any, ...]]:
        return self._hear(mono, careful=True)

    def _speech_in(self, mono: Any, rate: int) -> list[tuple[float, float]]:
        with self.jobs.turn(self.job) as waited:  # it may be the model's process that is asked
            self.waited += waited
            return speech_finder(self.engine()[0])(mono, rate)


# ---- the service's part ----------------------------------------------------------------------


def _keep(
    service: Any, job: Job, sound: Path, transcript: _Transcript, now: datetime, took: float
) -> Path | None:
    """The History row and Markdown note of a transcribed file, as a meeting's are made: what
    was said, with the user's dictionary applied and nothing reformatted. ``now``: its date.
    The user's own thoughts are kept as a voice note is, and cleaned as one."""

    engine, notice = transcript.engine()
    spoken = transcript.language[0] if transcript.language else None
    heard = [segment.as_dict() for segment in transcript.segments()]
    raw_text = " ".join(str(segment["text"]) for segment in heard)
    text = service._clean_retranscription({"mode": job.mode}, raw_text)
    if job.own:
        segments = service._kept_segments("note", raw_text, heard, {"mode": "note"})
    else:
        segments, text = fixed_lines.agreed(service._clean_segments(heard), text)
    if not text.strip():
        raise FileError("No speech was heard in this file")
    behavior = service.config.behavior
    keep = behavior.keep_note_audio if job.own else behavior.keep_meeting_audio
    voices = not job.own and service._can_separate_voices([{"speaker": "them"}])
    model = service._name_of(engine)
    file = {"name": job.name, "bytes": job.bytes, **({"phone": True} if job.phone else {})}
    title = job.title
    if (job.phone or job.inbox_sha256) and unnamed(job.name) and (begins := title_from(text)):
        # "titled" says that nobody chose it, so a write-up may still name it better.
        title = file["titled"] = begins
    note = write_note(
        job.mode, text if job.own else format_segments(segments), sound if keep else None, now,
        model=speech_model.version_label(model), title=title, file=job.name,
        recorded=job.made is not None,
        meeting_timezone=service.config.behavior.meeting_timezone,
    )  # fmt: skip
    metadata = {
        "file": file,
        **({"inbox_sha256": job.inbox_sha256} if job.inbox_sha256 else {}),
        **({"private": True} if job.private else {}),
        "title": title,
        **({"segments": segments} if segments else {}),
        "model": model,
        "backend": getattr(engine, "backend", ""),
        "language": spoken or service.config.transcription.language,
        "timing": {"transcribe": round(took, 1)},
        **({"model_notice": notice} if notice else {}),
        # Kept only until the voices are told apart: a restart meanwhile deletes it.
        **({"voices_audio": str(sound)} if voices and not keep else {}),
    }
    job.transcript_id = service.store.save(
        mode=job.mode,
        text=text,
        raw_text=raw_text,
        audio_path=sound if keep else None,
        note_path=note,
        metadata=metadata,
        duration_seconds=job.seconds,
        created_at=now,
    )
    if job.inbox_sha256:
        from .recording_inbox import remember

        try:
            remember(service.store, job.inbox_sha256)
        except (OSError, sqlite3.Error):
            # Its hash is in the saved row too; the next scan repairs this receipt.
            LOG.exception("Recording inbox receipt could not be saved")
    if not job.own and "titled" not in file:  # a folder's rule is about names people gave
        service._file_meeting(job.transcript_id)
    if voices:
        return sound
    if not keep:
        sound.unlink(missing_ok=True)
    return None


def _tell_voices_apart(service: Any, transcript_id: int, sound: Path) -> None:
    """In this thread, so that the next file waits: both would want every core."""

    service._separating.add(transcript_id)
    try:
        service._separate_voices(transcript_id, sound)
    except Exception:  # the transcript is in History, which says that this failed
        LOG.exception("Telling the voices in a file apart failed")
    finally:
        row = service.store.get(transcript_id)
        if row is None or not row.get("audio_path"):  # kept only for this, or deleted meanwhile
            sound.unlink(missing_ok=True)
            if row is not None:
                service.store.update_metadata(transcript_id, {}, drop=("voices_audio",))
        service._separating.discard(transcript_id)


def with_side(metadata: dict[str, Any]) -> list[dict[str, Any]]:
    """A saved transcript's lines; a file's as those of a call's other side, which is where
    voices are told apart."""

    lines = metadata.get("segments") or []
    if not metadata.get("file"):
        return lines
    return [{**line, "speaker": "them"} for line in lines]


def without_side(metadata: dict[str, Any], lines: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """And back: nobody in a file is "Them", as nobody in it is "You". ``metadata`` is that of
    the transcript the lines are of."""

    return [{**line, "speaker": None} for line in lines] if metadata.get("file") else lines


def _size(count: int) -> str:
    if count >= 1024**3:
        return f"{count / 1024**3:.1f} GB".replace(".0 GB", " GB")
    return f"{max(1, round(count / 1024**2))} MB"


def _expected(exc: BaseException) -> bool:
    return isinstance(exc, FileError | decode.DecodeError)


def _said(exc: BaseException, otherwise: str) -> str:
    if _expected(exc):
        return str(exc)
    if isinstance(exc, OSError) and exc.errno == errno.ENOSPC:
        return "The disk is full"
    if isinstance(exc, OSError):
        return otherwise
    return str(exc) or otherwise
