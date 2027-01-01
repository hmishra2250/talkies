"""One call, one meeting: a call that dropped and came back is one row in History.

The second part is recorded as a meeting of its own, in its own file, so nothing of the first is
touched while anything can still go wrong. Once both are saved and at rest, the second is joined
onto the first: the audio one after the other with a second of silence between, the lines moved
along, and the gap noted in ``metadata["pauses"]`` as a pause is (pauses.py), with ``"why":
"call"``. The first keeps its place, title, folder and chat, or gets the second's where it has
none; the write-ups of both are kept, and one that covers only a part says so.

Whether two calls are the same one is only decided here when something says so: the same Meet
room, the same calendar event, or a call whose window never closed. Zoom, Teams and the rest look
alike from one call to the next, and back-to-back meetings start within seconds of each other,
so for those the second says when the first ended and offers to join them.
"""

from __future__ import annotations

import contextlib
import fcntl
import json
import logging
import os
import re
import shutil
import struct
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from . import brief, fixed_lines, meeting_analysis, typed
from .diarize import combined, similarity
from .live import wav_data_offset
from .meetings import MEET_APP, MEET_ROOM, MeetingSignal
from .notefile import fingerprint, summary_is_stale
from .store import TranscriptStore

LOG = logging.getLogger(__name__)

# A call that comes back within this long of the last one's end can be the same call.
SAME_WITHIN = 300.0
# Without a room or an event to go by, only a call whose end was a guess (the microphone or the
# sound stopped, its window still open or unknown) and that is back this soon.
UNSURE_WITHIN = 60.0
SILENCE_SECONDS = 1.0  # between the two parts, as wavparts.JOIN_SECONDS
SAME_VOICE = 0.8  # as diarize.carry_names: a voice of the second part is one of the first's
# Said in a write-up once its meeting is joined. A heading, so that what follows it is not read
# as more of the first's last section (brief.py).
NEXT_WRITE_UP = "**The next part of the call, written up by itself**"
EARLIER_ONLY = (
    "_Written from the earlier part of the call only, before the later one was joined to it._"
)
LATER_ONLY = (
    "_Written from the later part of the call only, before it was joined to the earlier one._"
)
_ROOM = re.compile(r"[a-z]{3}-[a-z]{4}-[a-z]{3}", re.I)


@dataclass(frozen=True, slots=True)
class PastCall:
    """The call the last meeting recorded, once it ended."""

    transcript_id: int
    app: str
    ended: datetime
    room: str = ""  # the Meet code or name its window showed
    event: str = ""  # the calendar event it was (its id and start)
    evidence: str = ""  # what showed that it ended (call_signs.py)
    window_open: bool = False  # its meeting window was still there


def room_of(signal: MeetingSignal | None) -> str:
    """What a Meet window's title says the call is: the room's code, else its name."""

    title = (signal.title or "") if signal is not None else ""
    if not title or signal is None or signal.app != "Google Meet":
        return ""
    if MEET_ROOM.search(title):
        code = _ROOM.search(title)
        return code[0].casefold() if code else ""
    name = re.sub(MEET_APP + r"(?:Google\s+)?Meet\s+[-–—]\s+", "", title, flags=re.I)
    return re.split(r"\s+[-–—]\s+", name)[0].strip().casefold()


def event_key(calendar: dict[str, Any] | None) -> str:
    event = calendar or {}
    return f"{event['uid']} {event.get('start') or ''}" if event.get("uid") else ""


def same_call(last: PastCall, app: str, room: str, event: str, seconds: float) -> bool | None:
    """Whether a call that began ``seconds`` after ``last`` ended is the same one: None when it
    may be, and only the user can say."""

    if app != last.app or not 0 <= seconds <= SAME_WITHIN:
        return False
    if last.event and event:
        return last.event == event  # the next meeting on the calendar is not this one
    if last.room and room:
        # A room is used for one meeting after another too, but then the calendar says so.
        return last.room == room
    if last.window_open and last.evidence in ("sound", "microphone") and seconds <= UNSURE_WITHIN:
        return True
    return None


class CannotJoin(ValueError):
    """Why two meetings stay two, as a sentence for the user."""


def check(first: dict[str, Any] | None, second: dict[str, Any] | None) -> None:
    """Refuse what joining would lose or mix up."""

    if first is None or second is None:
        raise CannotJoin("One of the two meetings was deleted")
    if first["id"] == second["id"] or {first["mode"], second["mode"]} != {"meeting"}:
        raise CannotJoin("Only two meetings can be joined")
    if {first["status"], second["status"]} != {"saved"}:
        raise CannotJoin("Both meetings must be saved and transcribed first")
    chats = [_metadata(row).get("chat_thread") for row in (first, second)]
    if all(chats):
        raise CannotJoin("Both meetings have a chat, and one meeting has one. Clear one first")
    if any(
        fixed_lines.text_only(row.get("edited_at"), row.get("text"), _metadata(row))
        for row in (first, second)
    ):
        raise CannotJoin("One of them was corrected by hand, so its lines no longer have times")


def join(
    store: TranscriptStore, first_id: int, second_id: int, *, automatic: bool = False
) -> dict[str, Any]:
    """Join the meeting ``second_id`` onto ``first_id``. The first's row, whole; the second's row
    is gone, its files are left for the caller to remove. Raises CannotJoin, with both as they
    were, when that can't be done."""

    first, second = store.get(first_id), store.get(second_id)
    check(first, second)
    assert first is not None and second is not None
    one, two = _metadata(first), _metadata(second)
    audio, other = _audio(first), _audio(second)
    recorded = float(first.get("duration_seconds") or 0.0)
    joined = before = None
    if audio is not None:
        before = audio.with_name(audio.name + ".before")
        if before.exists():  # a quit came before the last try was saved
            before.replace(audio)
    if audio is not None and other is not None:
        recorded, joined = _joined_audio(audio, other)
    metadata = merged(one, two, at=recorded, gap=gap(first, second, one, automatic=automatic))
    text = "\n".join(t for t in (str(first["text"]), str(second["text"])) if t.strip())
    metadata |= _write_ups(first, second, text)
    metadata.pop(meeting_analysis.WRITTEN, None)
    # What the record of what left this computer calls the second (receipt.py).
    metadata["joined"] = [
        *(one.get("joined") or []),
        [second["id"], str(second["created_at"])],
        *(two.get("joined") or []),
    ]
    written = [part for part in (one, two) if part.get("summary")]
    if written and all(meeting_analysis.untouched(part) for part in written):
        # Nobody has changed them: a write-up of the whole call may take their place.
        titles = [meeting_analysis.given_title(part) for part in written]
        title = str(metadata.get("title") or "")
        metadata |= meeting_analysis.mark(
            str(metadata["summary"]), title if title in titles else ""
        )
    if fixed_lines.KEPT in metadata:  # a word was fixed in one, in its lines as well
        metadata[fixed_lines.KEPT] = fingerprint(text)
    row = None
    try:
        if joined is not None and audio is not None and before is not None:
            # On the disk before the row changes and the second part is deleted: a laptop that
            # runs empty just after must not have lost both.
            to_disk(joined)
            os.link(audio, before)  # the first part as it was, until the row says otherwise
            joined.replace(audio)
            to_disk(audio.parent)
        row = store.join(
            first_id,
            second_id,
            text=text,
            raw_text="\n".join(str(r.get("raw_text") or "") for r in (first, second)),
            metadata=metadata,
            duration_seconds=recorded
            + SILENCE_SECONDS
            + float(second.get("duration_seconds") or 0.0),
            unchanged=(str(first["metadata_json"]), str(second["metadata_json"])),
        )
    except OSError as exc:
        raise CannotJoin(f"Their recordings couldn’t be joined: {exc.strerror or exc}") from exc
    finally:
        if joined is not None:
            joined.unlink(missing_ok=True)
        if before is not None and before.exists() and audio is not None:
            before.unlink() if row is not None else before.replace(audio)
    if row is None:
        raise CannotJoin("One of the two meetings was changed or deleted meanwhile")
    with contextlib.suppress(OSError):
        to_disk(store.database)  # the row as well, before the caller deletes the second's files
    LOG.info("Joined meeting %s onto %s, at %.0f s", second_id, first_id, recorded)
    return row


def gap(
    first: dict[str, Any], second: dict[str, Any], metadata: dict[str, Any], *, automatic: bool
) -> dict[str, Any]:
    """The time between the two, as a pause has it: {"seconds", "from", "to", "why"}."""

    follows = _metadata(second).get("follows") or {}
    if follows.get("id") == first["id"]:
        left, began = (datetime.fromisoformat(str(follows[key])) for key in ("ended", "began"))
    else:  # joined by hand, from before Talkies noted it: rows are made moments after the stop
        ended = (metadata.get("call_ended") or {}).get("at") or first["created_at"]
        left = datetime.fromisoformat(str(ended))
        length = timedelta(seconds=float(second.get("duration_seconds") or 0.0))
        began = datetime.fromisoformat(str(second["created_at"])) - length
    return {
        "seconds": round(max(0.0, (began - left).total_seconds()), 1),
        "from": left.isoformat(timespec="seconds"),
        "to": began.isoformat(timespec="seconds"),
        "why": "call",
        **({"automatic": True} if automatic else {}),
    }


def merged(
    one: dict[str, Any], two: dict[str, Any], *, at: float, gap: dict[str, Any]
) -> dict[str, Any]:
    """The two meetings' metadata as one's, the second's times moved past the first's."""

    offset = at + SILENCE_SECONDS
    names, voices = _voices(one.get("voices") or {}, two.get("voices") or {})
    later = [_moved(segment, offset, names) for segment in two.get("segments") or []]
    pauses = [
        *(one.get("pauses") or []),
        {"at": round(at, 2), **gap},
        *({**p, "at": round(float(p["at"]) + offset, 2)} for p in two.get("pauses") or []),
    ]
    out = {
        # What only the second has (a calendar event found late, a title); the first's else.
        **{key: value for key, value in two.items() if key not in ("follows", "timing")},
        **one,
        "segments": [*(one.get("segments") or []), *later],
        "pauses": pauses,
        # Private for either is private for both.
        "private": bool(one.get("private") or two.get("private")),
    }
    # Of both, or of neither: it isn't known of the whole when it isn't of a part.
    noted = [part.get("never_send") or [None] for part in (one, two)]
    if noted != [[None], [None]]:
        out["never_send"] = [*noted[0], *noted[1]]
    if two.get("call_ended"):
        out["call_ended"] = two["call_ended"]
    # What is kept by the words of a write-up's lines (corrections.py): of both write-ups.
    for key in ("ticked", "ticked_by", "due", "reworded"):
        if any(isinstance(m.get(key), dict) for m in (one, two)):
            out[key] = {**(two.get(key) or {}), **(one.get(key) or {})}
    if voices:
        out["voices"] = voices
    notes = [str(m.get("notes") or "").strip() for m in (one, two)]
    if any(notes):
        out["notes"] = "\n\n".join(note for note in notes if note)
        if typed.known(times := typed.joined(one, two, offset)):
            out[typed.KEPT] = times
    ended = [*(one.get("inputs_ended") or []), *(two.get("inputs_ended") or [])]
    if ended:
        out["inputs_ended"] = ended
    if short := [m["audio_missing"] for m in (one, two) if m.get("audio_missing")]:
        out["audio_missing"] = _missing_of_both(short, one, two)
    lengths = [m.get("duration") for m in (one, two)]
    if all(isinstance(length, int | float) for length in lengths):
        out["duration"] = sum(lengths) + SILENCE_SECONDS
    return out


def _write_ups(first: dict[str, Any], second: dict[str, Any], text: str) -> dict[str, Any]:
    """The write-up of the joined meeting, whose transcript is ``text``: both parts' one after
    the other, or the only one with a line saying which part it covers. Marked as made from an
    older transcript (notefile.summary_is_stale) unless both are there and neither was."""

    written = [
        (row, metadata, line)
        for row, line in ((first, EARLIER_ONLY), (second, LATER_ONLY))
        if (metadata := _metadata(row)).get("summary")
    ]
    if not written:
        return {}
    # The part whose write-up is the older, else the first written.
    row, metadata, line = next((part for part in written if summary_is_stale(part[0])), written[0])
    basis = metadata.get("summary_basis") or fingerprint(row["text"])
    if len(written) == 1:
        summary = str(metadata["summary"])
        if not summary.startswith(line):  # a third part, and still only the first is written up
            summary = f"{line}\n\n{summary}"
        return {"summary": summary, "summary_partial": True, "summary_basis": basis}
    parts = [metadata for _row, metadata, _line in written]
    summaries = [str(part["summary"]).strip() for part in parts]
    if len({_has_heading(summary) for summary in summaries}) == 2:
        summaries = [_with_headings(summary) for summary in summaries]
    models = dict.fromkeys(str(part.get("summary_model") or "a local model") for part in parts)
    templates = {str(part.get("summary_template") or "") for part in parts}
    return {
        "summary": f"\n\n{NEXT_WRITE_UP}\n\n".join(summaries),
        "summary_model": " and ".join(models),
        "summary_template": templates.pop() if len(templates) == 1 else "",
        "summary_partial": any(part.get("summary_partial") for part in parts),
        "summary_basis": basis if summary_is_stale(row) else fingerprint(text),
    }


def _has_heading(summary: str) -> bool:
    """Whether its to-dos are under a heading for them, not just any "- [ ]" lines."""

    return any(kind == "actions" for _number, kind, _text, _done in brief._items(summary))


def _with_headings(summary: str) -> str:
    """The write-up with a heading over each "- [ ]" list, if it has none for its to-dos: beside
    a write-up with one, they would no longer be read as to-dos (brief._actions)."""

    if _has_heading(summary):
        return summary
    lines = summary.splitlines()
    boxes = {
        n for n, kind, _text, done in brief._items(summary) if kind is None and done is not None
    }
    out: list[str] = []
    above = None  # the last line with anything on it
    for number, line in enumerate(lines):
        if number in boxes and above not in boxes:
            out.append(f"**{brief.CHECKLIST}**")
        out.append(line)
        if line.strip():
            above = number
    return "\n".join(out)


def _missing_of_both(
    short: list[dict[str, float]], one: dict[str, Any], two: dict[str, Any]
) -> dict[str, float]:
    """The sound that never reached either file (shortfall.py), as one recording's."""

    missing = sum(part["missing_seconds"] for part in short)
    whole = sum(
        (part.get("audio_missing") or {}).get("recorded_seconds") or part.get("duration") or 0.0
        for part in (one, two)
    )
    return {
        "recorded_seconds": round(whole, 2),
        "missing_seconds": round(missing, 2),
        "missing_percent": round(100 * missing / whole, 1) if whole else 0.0,
    }


def _voices(
    one: dict[str, Any], two: dict[str, Any]
) -> tuple[dict[str, str], dict[str, dict[str, Any]]]:
    """The second part's voices under the first's numbers: (its key -> the joined key, all the
    voices). A voice whose print matches one of the first's is that person; the others follow
    on, so "Speaker 2" of one part is never taken for "Speaker 2" of the other."""

    names: dict[str, str] = {}
    out = {key: dict(value) for key, value in one.items()}
    pairs = sorted(
        (
            (similarity(new.get("embedding"), old.get("embedding")), key, old_key)
            for key, new in two.items()
            for old_key, old in one.items()
            if key.rsplit("-", 1)[0] == old_key.rsplit("-", 1)[0]  # them-, room-
            and new.get("embedding")
            and old.get("embedding")
        ),
        reverse=True,
    )
    for score, key, old_key in pairs:
        if score < SAME_VOICE:
            break
        if key not in names and old_key not in names.values():
            names[key] = old_key
    for key, value in two.items():
        if key in names:
            kept = combined(out[names[key]], value)
            if not kept.get("name") and value.get("name"):
                kept["name"] = value["name"]
            out[names[key]] = kept
            continue
        side = key.rsplit("-", 1)[0]
        taken = [int(k.rsplit("-", 1)[1]) for k in out if re.fullmatch(rf"{side}-\d+", k)]
        names[key] = f"{side}-{max(taken, default=0) + 1}"
        out[names[key]] = dict(value)
    return names, out


def _moved(segment: dict[str, Any], offset: float, names: dict[str, str]) -> dict[str, Any]:
    out = {
        **segment,
        "start": round(float(segment["start"]) + offset, 3),
        "end": round(float(segment["end"]) + offset, 3),
    }
    if segment.get("voice"):
        out["voice"] = names.get(segment["voice"], segment["voice"])
    if segment.get("words"):
        out["words"] = [round(float(start) + offset, 2) for start in segment["words"]]
    return out


# ---- the audio ---------------------------------------------------------------------------------


def _joined_audio(first: Path, second: Path) -> tuple[float, Path]:
    """(seconds in the first, a file beside it with both and the silence between). The two
    recordings stay as they are."""

    shapes = [_shape(path) for path in (first, second)]
    if None in shapes or shapes[0][1:3] != shapes[1][1:3]:  # type: ignore[index]
        raise CannotJoin("Their recordings were made with different settings")
    (offset, channels, rate, size), (offset_2, _c, _r, size_2) = shapes  # type: ignore[misc]
    frame = 2 * channels
    quiet = int(SILENCE_SECONDS * rate) * frame
    total = size + quiet + size_2
    if shutil.disk_usage(first.parent).free < total + 100_000_000:
        raise CannotJoin("There isn’t enough free space to join their recordings")
    out = first.with_name(first.name + ".joining")  # not a .wav: never taken for a recording
    try:
        with out.open("wb") as sink:
            sink.write(_header(channels, rate, total))
            for path, start, length in ((first, offset, size), (second, offset_2, size_2)):
                if path is second:
                    sink.write(b"\0" * quiet)
                with path.open("rb") as source:
                    source.seek(start)
                    left = length
                    while left > 0 and (block := source.read(min(left, 1 << 20))):
                        sink.write(block)
                        left -= len(block)
                if left:
                    raise CannotJoin(f"{path.name} couldn’t be read to its end")
    except BaseException:
        out.unlink(missing_ok=True)
        raise
    return size / frame / rate, out


def to_disk(path: Path) -> None:
    """Wait until ``path``, a file or a folder's names, is on the disk itself."""

    handle = os.open(path, os.O_RDONLY)
    try:
        # On a Mac fsync stops at the drive's own cache, which a power cut empties.
        full = getattr(fcntl, "F_FULLFSYNC", None)
        if full is not None:
            with contextlib.suppress(OSError):  # not every file system has it
                fcntl.fcntl(handle, full)
                return
        os.fsync(handle)
    finally:
        os.close(handle)


def _shape(path: Path) -> tuple[int, int, int, int] | None:
    """(offset of the audio, channels, rate, bytes of whole frames)."""

    with path.open("rb") as handle:
        found = wav_data_offset(handle.read(4096))
        if found is None:
            return None
        offset, channels, rate = found
        size = handle.seek(0, 2) - offset
    return offset, channels, rate, max(0, size - size % (2 * channels))


def _header(channels: int, rate: int, size: int) -> bytes:
    known = min(size, 0xFFFFFFFF - 36)  # over 4 GB, readers go on to the file's end
    return struct.pack(
        "<4sI4s4sIHHIIHH4sI",
        b"RIFF",
        36 + known,
        b"WAVE",
        b"fmt ",
        16,
        1,
        channels,
        rate,
        rate * channels * 2,
        channels * 2,
        16,
        b"data",
        known,
    )


# ---- rows --------------------------------------------------------------------------------------


def _metadata(row: dict[str, Any]) -> dict[str, Any]:
    return json.loads(str(row.get("metadata_json") or "{}"))


def _audio(row: dict[str, Any]) -> Path | None:
    path = Path(str(row["audio_path"])) if row.get("audio_path") else None
    return path if path is not None and path.exists() else None
