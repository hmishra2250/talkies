"""The Markdown file of a meeting or voice note: written whole once, then a section at a time.

Talkies owns two sections of a note: "## Summary" (the write-up, the first section when there
is one) and "## Transcript". Everything else, the title and facts at the top, "## My notes" and
any section the user adds in their editor (a "## Follow-up", say), is left as it is.

Every change to an existing note (a correction in History, Transcribe again, a write-up, a
speaker's name) goes through ``update``: one writer at a time per file, the file read again
inside that lock, and the new version written beside it then swapped in. Two writers can't
each start from an older copy and undo the other, and a write that fails leaves the previous
note whole (and says why, in a ``NoteWriteError``).
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import threading
from bisect import bisect_left
from pathlib import Path
from typing import Any

from .meeting_time import dated_title

SUMMARY_HEADING = "## Summary\n"
TRANSCRIPT_MARKER = "## Transcript\n\n"
MY_NOTES_HEADING = "## My notes\n"
# Said at the top of a write-up when what it was made from has changed since (summary_is_stale):
# in the note, in the window (OUT_OF_DATE in web/js/format.js) and in what Send-to sends.
STALE_SUMMARY = "Summary written before the transcript, a name or the notes changed"
STALE_LINE = f"> {STALE_SUMMARY}. Write it up again in Talkies to bring it up to date."

# That line, also as Talkies wrote it before 0.3.0.
_STALE = re.compile(
    rf"^> (?:{re.escape(STALE_SUMMARY)}|Summary written before the transcript was corrected)\."
    r" Write it up again in Talkies to bring it up to date\.(?:\n\n?|\Z)",
    re.MULTILINE,
)

_SECTION = re.compile(r"^## ", re.MULTILINE)
_locks: dict[str, threading.RLock] = {}
_locks_guard = threading.Lock()


class NoteWriteError(OSError):
    """The note couldn't be read or written; the file on disk is as it was before."""

    def __init__(self, path: Path, cause: OSError) -> None:
        self.path = path
        self.reason = cause.strerror or cause.__class__.__name__
        super().__init__(f"Couldn't write {path.name}: {self.reason}")


def lock(path: Path) -> threading.RLock:
    """The lock every writer of this note holds, from reading it to swapping the new one in.
    Re-entrant, so a caller may hold it around reading the history row it writes from."""

    key = os.path.abspath(path)
    with _locks_guard:
        return _locks.setdefault(key, threading.RLock())


def fingerprint(text: object) -> str:
    """A short digest of a transcript's text: a write-up keeps the one it was made from."""

    return hashlib.sha256(str(text or "").encode("utf-8")).hexdigest()[:16]


def summary_fingerprint(row: dict[str, Any], metadata: dict[str, Any] | None = None) -> str:
    """The saved text, attributed turns and notes supplied to the write-up.

    Versioned inside the existing basis field so Undo, retry and older write-ups retain their
    provenance. Voice embeddings and suggestions do not change what the writer read.
    """

    from . import fixed_lines, pauses, typed
    from .live import format_segments

    if metadata is None:
        metadata = json.loads(str(row.get("metadata_json") or "{}"))
    segments = metadata.get("segments") or []
    shown = str(row.get("text") or "")
    if segments and not fixed_lines.text_only(row.get("edited_at"), shown, metadata):
        shown = format_segments(
            pauses.marked(segments, metadata.get("pauses")),
            metadata.get("voices"),
            inside=False,  # how it is shown may change without what was said doing so
        )
    notes = typed.for_prompt(str(metadata.get("notes") or ""), metadata.get(typed.KEPT))
    return "v2:" + fingerprint(json.dumps([row.get("text"), shown, notes], ensure_ascii=False))


def summary_is_stale(row: dict[str, Any] | None, metadata: dict[str, Any] | None = None) -> bool:
    """Whether the write-up's text or attribution has changed. Older text-only fingerprints
    remain readable. A write-up from before tracking began is taken as current. A row without
    what was said brings the answer with it (store.written_since)."""

    if not row:
        return False
    if "text" not in row:
        return bool(row.get("summary_stale"))
    if metadata is None:
        try:
            metadata = json.loads(str(row.get("metadata_json") or "{}"))
        except ValueError:
            return False
    if not isinstance(metadata, dict) or not metadata.get("summary"):
        return False
    basis = metadata.get("summary_basis")
    now = (
        summary_fingerprint(row, metadata)
        if isinstance(basis, str) and basis.startswith("v2:")
        else fingerprint(row.get("text"))
    )
    return bool(basis) and basis != now


def summary_before_change(
    row: dict[str, Any], metadata: dict[str, Any] | None = None
) -> dict[str, str]:
    """Capture the original inputs of a fresh older write-up before a note or speaker changes.
    An already stale write-up keeps the basis it was actually made from."""

    if metadata is None:
        metadata = json.loads(str(row.get("metadata_json") or "{}"))
    basis = metadata.get("summary_basis")
    if (
        not metadata.get("summary")
        or (isinstance(basis, str) and basis.startswith("v2:"))
        or summary_is_stale(row, metadata)
    ):
        return {}
    return {"summary_basis": summary_fingerprint(row, metadata)}


def transcript_body(text: str) -> str:
    """A transcript as the note holds it: a line of it that would read as a section heading
    ("## ...", typed in a correction) is escaped, so the section always ends where it should.
    Markdown shows "\\## " as "## "."""

    return re.sub(r"^(?=## )", "\\\\", text, flags=re.MULTILINE)


# What Markdown takes for a link, a picture or a tag that may load one (it says where something is,
# as "<img src=...", or how it looks). A backslash makes the first two text; a tag's "<" is written
# "&lt;", as after a line with "<div>" on it a backslash is only one more letter. In code either is
# seen, and what is code can't be told for sure from here (a backtick pairs with one some lines
# above), so code is left as it is only where it can't be any of these: "<T extends Item = Base>".
_LINK = re.compile(r"(?<!\\)(\\*)(\]\()")
_TYPES = r"\w+(?:\s+extends\s+[\w.]+)?\s*=\s*[\w.]+\s*>"  # no address fits in that
_TAG = re.compile(rf"<(?:(style|script)|(?!{_TYPES})[a-z][^\s/<>]*(?=[\s/<]))", re.IGNORECASE)
_PICTURE = re.compile(r"!\[([^\[\]]*)\]\([^()\s]*(?:\s+\"[^\"]*\")?\)")
# "[name]: address" at the start of a line, for a picture written "![name]" anywhere in the file.
_ADDRESS = re.compile(r"^([ \t>*+\-\d.)]*)(\[(?=(?:[^\[\]\\]|\\.)+\]:))", re.MULTILINE)
_BLANK_LINES = re.compile(r"(\n[ \t\r]*\n)")


def _escaped(found: re.Match[str]) -> str:
    return found[0] if len(found[1]) % 2 else f"{found[1]}\\{found[2]}"


def _without_tags(text: str) -> str:
    # A ">" that starts a line may be a quotation's, and closes nothing.
    looked = re.finditer(r"^[ \t>]+|([=>])", text, re.MULTILINE)
    marks = [found.start() for found in looked if found[1]]

    def seen(found: re.Match[str]) -> str:
        after = bisect_left(marks, found.end())
        says = (
            after < len(marks) and text[marks[after]] == "="
        )  # before it closes, or it never does
        return f"&lt;{found[0][1:]}" if found[1] or says else found[0]

    return _TAG.sub(seen, text)


def as_words(text: str) -> str:
    """A title, a name or what was said, for a Markdown file: other people's words, shown as they
    are. A picture in an invitation's title would be fetched as the note is opened, and tell its
    sender so."""

    return _without_tags(_LINK.sub(_escaped, text.replace("![", "!\\[")))


def without_pictures(text: str) -> str:
    """A write-up without its pictures, each its description instead: a model may have been talked
    into one, whose address says something of the meeting to whoever has the website. Links stay:
    nothing is fetched until one is clicked. So does the "!" of ``if (![1, 2].includes(x))``."""

    def paragraph(block: str) -> str:
        # What is left of a picture has its address later in the same paragraph.
        last = max(block.rfind("]("), 0)
        return block[:last].replace("![", "!\\[") + block[last:]

    text = "".join(map(paragraph, _BLANK_LINES.split(_PICTURE.sub(r"\1", text))))
    return _without_tags(_ADDRESS.sub(r"\1\\\2", text))


def summary_section(summary: str, *, stale: bool = False) -> str:
    # Headings in the write-up go below ## Summary (# -> ###), so a later write-up replaces it all.
    body = re.sub(r"^(#{1,4}) ", r"##\1 ", without_pictures(summary.strip()), flags=re.MULTILINE)
    return SUMMARY_HEADING + "\n" + (f"{STALE_LINE}\n\n" if stale else "") + f"{body}\n\n"


class ExistingSummary(Exception):
    """A summary exists in the Markdown file but not in History."""


def _check_first_section(note: str) -> None:
    first = _SECTION.search(note)
    if first and note.startswith(SUMMARY_HEADING, first.start()):
        raise ExistingSummary("Kept an existing summary in a Markdown note.")


def check_for_summary(name: object) -> None:
    if name:
        path = Path(str(name))
        with lock(path), contextlib.suppress(FileNotFoundError):
            _check_first_section(path.read_text(encoding="utf-8"))


def with_summary(note: str, summary: str, *, stale: bool = False) -> str:
    """The note with this write-up as its first section, in place of an earlier one."""

    first = _SECTION.search(note)
    start = end = first.start() if first else len(note)
    # A write-up always goes first, so only a Summary that is the note's first section is an
    # earlier one to replace; a "## Summary" further down is the user's own, in My notes.
    if note.startswith(SUMMARY_HEADING, start):
        following = _SECTION.search(note, start + 1)
        end = following.start() if following else len(note)
    if start == len(note) and note and not note.endswith("\n\n"):
        note = note.rstrip("\n") + "\n\n"
        start = end = len(note)
    return note[:start] + summary_section(summary, stale=stale) + note[end:]


def with_stale_line(note: str, stale: bool) -> str:
    """The note with the line that says its write-up is out of date, or without it. The rest of
    its Summary stays, also as the user changed it in their editor: no new write-up was made."""

    first = _SECTION.search(note)
    if first is None or not note.startswith(SUMMARY_HEADING, first.start()):
        return note
    start = first.start() + len(SUMMARY_HEADING)
    following = _SECTION.search(note, start)
    end = following.start() if following else len(note)
    section = _STALE.sub("", note[start:end])
    if stale:
        section = f"\n{STALE_LINE}\n\n" + section.removeprefix("\n")
    return note[:start] + section + note[end:]


def _headings(note: str, heading: str) -> list[re.Match[str]]:
    """Where a "## heading" line starts a section: at the start of a line, outside fenced code
    (a "### Transcript" or an example in ``` fences is not one)."""

    found = []
    fenced = False
    for line in re.finditer(r"^.*$", note, flags=re.MULTILINE):
        if line.group().lstrip().startswith(("```", "~~~")):
            fenced = not fenced
        elif not fenced and line.group() == heading:
            found.append(line)
    return found


def with_transcript(note: str, text: str) -> str:
    """The note with a new transcript; what follows it (the user's own sections) stays.
    A note whose Transcript section the user took out is left without one."""

    headings = _headings(note, TRANSCRIPT_MARKER.strip())
    if not headings or note[headings[0].end() : headings[0].end() + 2] != "\n\n":
        return note
    start = headings[0].end() + 2
    # The section ends at the next "## " line (one the user added: a transcript never has one).
    following = _SECTION.search(note, start)
    after = note[following.start() :] if following else ""
    return note[:start] + transcript_body(as_words(text)) + "\n" + ("\n" + after if after else "")


def with_notes_added(note: str, text: str) -> str:
    """The note with ``text`` added at the end of its "## My notes" section (escaped like the
    transcript, so a "## " line in it starts no section). A note without one gets one, just
    above the transcript; what the user wrote in it stays as they left it."""

    body = transcript_body(text.strip())
    if not body:
        return note
    headings = _headings(note, MY_NOTES_HEADING.strip())
    if headings:
        following = _SECTION.search(note, headings[0].end())
        end = following.start() if following else len(note)
        kept = note[:end].rstrip("\n")
        return kept + "\n\n" + body + "\n\n" + note[end:].lstrip("\n")
    section = f"{MY_NOTES_HEADING}\n{body}\n\n"
    transcript = _headings(note, TRANSCRIPT_MARKER.strip())
    if transcript:
        start = transcript[0].start()
        return note[:start] + section + note[start:]
    if note and not note.endswith("\n\n"):
        note = note.rstrip("\n") + "\n\n"
    return note + section


def with_my_notes(note: str, before: str, after: str) -> str:
    """The note with its "## My notes" as the user has typed them in Talkies since. A section they
    have changed or taken out in their editor stays as they left it there."""

    old, new = transcript_body(before.strip()), transcript_body(after.strip())
    headings = _headings(note, MY_NOTES_HEADING.strip())
    if not headings:
        return note if old or not new else with_notes_added(note, after)
    start = headings[0].end()
    following = _SECTION.search(note, start)
    end = following.start() if following else len(note)
    if note[start:end].strip() != old.strip():
        return note
    if not new:
        return note[: headings[0].start()] + note[end:]
    return f"{note[:start]}\n\n{new}\n\n{note[end:]}"


MODEL_FACT = "- Transcribed with: "
# The facts Talkies writes under a note's title: "# Title", a blank line, then "- " lines.
_FACTS = re.compile(r"\A# [^\n]*\n\n((?:- [^\n]*\n)+)")
_DATED_HEADING = re.compile(
    r" · (?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec) "
    r"(?:[1-9]|[12][0-9]|3[01]), [0-9]{4}, (?:[1-9]|1[0-2]):[0-5][0-9] [AP]M [^\s]+\Z"
)


def _heading_suffix(note: str, subject: str) -> str | None:
    """The date on a matching Talkies heading, or an empty suffix on a legacy heading."""

    if not subject.strip() or len(subject.splitlines()) != 1:
        return None
    block = _FACTS.match(note)
    if (
        block is None
        or not any(
            fact.startswith(("- Recorded: ", "- Added: ")) for fact in block.group(1).splitlines()
        )
        or TRANSCRIPT_MARKER not in note
    ):
        return None
    heading = note.split("\n", 1)[0]
    expected = f"# {as_words(subject)}"
    if heading == expected:
        return ""
    if heading.startswith(expected):
        suffix = heading[len(expected) :]
        if _DATED_HEADING.fullmatch(suffix):
            return suffix
    return None


def with_meeting_heading(note: str, subject: str, created_at: object, zone: str = "") -> str:
    """Date a matching meeting heading while keeping externally renamed headings and bodies."""

    if _heading_suffix(note, subject) is None:
        return note
    title = dated_title(subject, created_at, zone)
    if title == subject:
        return note
    _, body = note.split("\n", 1)
    return f"# {as_words(title)}\n{body}"


def with_generated_title(note: str, before: str, after: str) -> str:
    """Name an untouched Talkies heading, preserving one changed in another editor."""

    if (
        not before
        or not after.strip()
        or len(after) > 120
        or any(ord(char) < 32 or ord(char) == 127 for char in before + after)
        or len(before.splitlines()) != 1
        or len(after.splitlines()) != 1
    ):
        return note
    suffix = _heading_suffix(note, before)
    if suffix is None:
        return note
    _, body = note.split("\n", 1)
    return f"# {as_words(after)}{suffix}\n{body}"


def with_model(note: str, model: str) -> str:
    """The note with "- Transcribed with: <model>" among the facts under its title (Recorded,
    Audio), in place of an earlier one. Only that block: a note whose facts the user took out,
    or a line like it further down, is left as it is."""

    block = _FACTS.match(note)
    if block is None:
        return note
    line = f"{MODEL_FACT}{' '.join(model.split())}\n"
    facts = block.group(1).splitlines(keepends=True)
    kept = [fact for fact in facts if not fact.startswith(MODEL_FACT)]
    at = next((i for i, fact in enumerate(facts) if fact.startswith(MODEL_FACT)), len(kept))
    kept.insert(at, line)
    return note[: block.start(1)] + "".join(kept) + note[block.end(1) :]


AUDIO_FACT = "- Audio: "


def without_audio(note: str, audio_path: str) -> str:
    """The note without "- Audio: `<path>`" among its facts, once that recording is deleted.
    Only that exact line, and only there: anything the user wrote stays."""

    block = _FACTS.match(note)
    line = f"{AUDIO_FACT}`{audio_path}`\n"
    if block is None or line not in block.group(1).splitlines(keepends=True):
        return note
    facts = "".join(fact for fact in block.group(1).splitlines(keepends=True) if fact != line)
    return note[: block.start(1)] + facts + note[block.end(1) :]


def forget_audio(path: Path, audio_path: str) -> None:
    """Take a deleted recording's line out of its note. A note moved, deleted or not writable is
    left alone: the recording is gone either way."""

    with contextlib.suppress(OSError, UnicodeDecodeError), lock(path):
        note = path.read_text(encoding="utf-8")
        changed = without_audio(note, audio_path)
        if changed != note:
            write(path, changed)


def moved_audio(path: Path, old: str, new: str) -> None:
    """Say in a note where its recording is now. Only that line, as in ``without_audio``."""

    with contextlib.suppress(OSError, UnicodeDecodeError), lock(path):
        note = path.read_text(encoding="utf-8")
        if without_audio(note, old) != note:
            write(path, note.replace(f"{AUDIO_FACT}`{old}`\n", f"{AUDIO_FACT}`{new}`\n", 1))


def create(directory: Path, stem: str, content: str) -> Path:
    """A new note, ``<stem>.md``, or ``<stem>-2.md``... when that name is taken (two recordings
    saved in the same second): never written over another item's note."""

    directory.mkdir(parents=True, exist_ok=True)
    for number in range(1, 1000):
        path = directory / (f"{stem}.md" if number == 1 else f"{stem}-{number}.md")
        try:
            # Claimed first, so a second writer in the same second picks the next name.
            os.close(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
        except FileExistsError:
            continue
        except OSError as exc:
            raise NoteWriteError(path, exc) from exc
        try:
            write(path, content)
        except NoteWriteError:
            path.unlink(missing_ok=True)
            raise
        return path
    raise NoteWriteError(directory / f"{stem}.md", FileExistsError(17, "Too many notes"))


def write(path: Path, content: str) -> None:
    """Write a whole note: beside it, then swapped in, so it is never left half written."""

    with lock(path):
        partial = path.with_name(path.name + ".partial")
        try:
            partial.write_text(content, encoding="utf-8")
            partial.replace(path)
        except OSError as exc:
            with contextlib.suppress(OSError):
                partial.unlink()
            raise NoteWriteError(path, exc) from exc


def update(
    path: Path,
    *,
    transcript: str | None = None,
    summary: str | None = None,
    stale: bool | None = None,
    add_notes: str | None = None,
    my_notes: tuple[str, str] | None = None,
    model: str | None = None,
    generated_title: tuple[str, str] | None = None,
    meeting_heading: tuple[str, object, str] | None = None,
    adding_only: bool = False,
) -> bool:
    """Put a new transcript and/or write-up in an existing note, keeping everything else;
    ``add_notes`` goes at the end of its "## My notes" (an assistant's note, say); ``my_notes``
    is those before and after the user changed them (with_my_notes).
    ``stale``: whether the write-up is out of date; without ``summary`` only the line
    that says so goes in or out.
    ``model``: the speech model that transcribed it, named among the facts at the top.
    ``generated_title``: the previous default heading and its generated replacement. An
    externally edited heading or a note without Talkies' facts stays as it is.
    ``meeting_heading``: the subject, start time and chosen time zone of a meeting. Dates
    are added to matching legacy headings and refreshed when their time zone changes.

    False if there is no note there (the user deleted or moved it): nothing is written.
    Raises NoteWriteError if it can't be read or written; the note is then as it was."""

    with lock(path):
        try:
            note = path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return False
        except OSError as exc:
            raise NoteWriteError(path, exc) from exc
        changed = note
        if summary:
            # Bulk and automatic notes must not replace a summary added in another editor.
            if adding_only:
                _check_first_section(note)
            changed = with_summary(changed, summary, stale=bool(stale))
        elif stale is not None:
            changed = with_stale_line(changed, stale)
        if transcript is not None:
            changed = with_transcript(changed, transcript)
        if add_notes:
            changed = with_notes_added(changed, add_notes)
        if my_notes:
            changed = with_my_notes(changed, *my_notes)
        if model:
            changed = with_model(changed, model)
        if generated_title:
            changed = with_generated_title(changed, *generated_title)
        if meeting_heading:
            changed = with_meeting_heading(changed, *meeting_heading)
        if changed != note:
            write(path, changed)
    return True


# What Talkies keeps beside a recording or a note, under its name (``<stem><suffix>``): the
# recording's sidecar, a half-written note. A feature that keeps a file with a meeting (a chat
# thread, say) adds its suffix here, and Delete permanently removes that file too. Only these:
# another file that happens to start with the same name (a user's "<note>.backup.md") stays.
ASSET_SUFFIXES: list[str] = [".json", ".md.partial", ".json.tmp"]


def delete_meeting_assets(row: dict[str, Any], *, in_use: set[str] = frozenset()) -> list[Path]:
    """Remove a recording's files: its audio, its Markdown note, and what is kept beside either
    under its name (ASSET_SUFFIXES). ``in_use``: files another History row names, which stay
    with what is beside them. Returns what couldn't be removed."""

    paths: set[Path] = set()
    try:
        metadata = json.loads(str(row.get("metadata_json") or "{}"))
    except ValueError:
        metadata = {}
    named = [row.get("audio_path"), row.get("note_path")]
    if isinstance(metadata, dict):
        named.append(metadata.get("voices_audio"))
    for value in named:
        if not value or str(value) in in_use:
            continue
        path = Path(str(value))
        paths.add(path)
        paths.update(path.parent / (path.stem + suffix) for suffix in ASSET_SUFFIXES)
    left: list[Path] = []
    for path in sorted(paths):
        if str(path) in in_use:
            continue
        try:
            if path.is_dir():
                continue
            if path.suffix == ".md":
                with lock(path):
                    path.unlink(missing_ok=True)
            else:
                path.unlink(missing_ok=True)
        except OSError:
            left.append(path)
    return left
