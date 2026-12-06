"""Import local Wispr Flow data as a Talkies benchmark set and vocabulary.

Wispr Flow keeps its history in a SQLite database that the running app may hold open. Every
read here opens it read-only with ``immutable=1``, so nothing is written to it and no locks
are taken. Only the columns needed are selected, so large screenshot blobs are never read.
"""

from __future__ import annotations

import argparse
import io
import json
import re
import sqlite3
import sys
import wave
from collections.abc import Iterable
from contextlib import closing
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote

from .config import data_dir

DEFAULT_DATABASE = Path("~/Library/Application Support/Wispr Flow/flow.sqlite")
SKIPPED_STATUSES = frozenset({"dismissed", "error", "failed", "processing", "cancelled"})
REFERENCE_CHOICES = ("auto", "edited", "asr", "formatted")
MANIFEST_NAME = "manifest.json"
AUDIO_DIR_NAME = "audio"
# Whisper keeps only the last ~224 prompt tokens; stay well inside that.
MAX_PROMPT_CHARS = 600

_WORD = re.compile(r"[a-z0-9]+(?:'[a-z0-9]+)?")
_UNSAFE_NAME = re.compile(r"[^A-Za-z0-9_-]+")


@dataclass(frozen=True, slots=True)
class WisprClip:
    entity_id: str
    audio: bytes
    reference: str
    reference_source: str
    duration_seconds: float | None


@dataclass(frozen=True, slots=True)
class ExportSummary:
    manifest_path: Path
    exported: int
    skipped: dict[str, int]
    reference_sources: dict[str, int]
    audio_seconds: float


@dataclass(frozen=True, slots=True)
class WisprDictionary:
    vocabulary: list[str] = field(default_factory=list)
    replacements: dict[str, str] = field(default_factory=dict)
    snippets: dict[str, str] = field(default_factory=dict)

    def initial_prompt(self, max_chars: int = MAX_PROMPT_CHARS) -> str:
        """Return a Whisper ``initial_prompt`` that names the custom vocabulary."""
        terms = self.vocabulary + [value for value in self.replacements.values() if value]
        return build_initial_prompt(terms, max_chars=max_chars)

    def talkies_replacements(self, *, include_snippets: bool = False) -> dict[str, str]:
        """Return entries suitable for the Talkies ``[replacements]`` table."""
        merged = dict(self.replacements)
        if include_snippets:
            merged.update(self.snippets)
        return merged


def default_database() -> Path:
    return DEFAULT_DATABASE.expanduser()


def default_benchmark_dir() -> Path:
    return data_dir() / "benchmark" / "wispr"


def connect_readonly(database: Path) -> sqlite3.Connection:
    """Open the Wispr database without writing to it or locking it."""
    path = database.expanduser().resolve()
    if not path.is_file():
        raise FileNotFoundError(f"Wispr Flow database not found: {path}")
    connection = sqlite3.connect(f"file:{quote(str(path))}?immutable=1", uri=True)
    connection.execute("PRAGMA query_only = ON")
    return connection


# Bundle identifiers Wispr records, as the app names Talkies shows (Talkies records the name).
APP_NAMES = {
    "com.apple.Terminal": "Terminal",
    "com.googlecode.iterm2": "iTerm2",
    "com.apple.Safari": "Safari",
    "com.google.Chrome": "Google Chrome",
    "org.chromium.Chromium": "Chromium",
    "company.thebrowser.Browser": "Arc",
    "org.mozilla.firefox": "Firefox",
    "com.tinyspeck.slackmacgap": "Slack",
    "net.whatsapp.WhatsApp": "WhatsApp",
    "com.apple.MobileSMS": "Messages",
    "com.apple.mail": "Mail",
    "com.apple.Notes": "Notes",
    "com.microsoft.VSCode": "Code",
    "com.todesktop.230313mzl4w4u92": "Cursor",
    "com.microsoft.Powerpoint": "Microsoft PowerPoint",
    "com.microsoft.Word": "Microsoft Word",
    "com.microsoft.Outlook": "Microsoft Outlook",
    "com.microsoft.teams2": "Microsoft Teams",
    "com.hnc.Discord": "Discord",
    "notion.id": "Notion",
    "com.sublimetext.4": "Sublime Text",
    "com.openai.codex": "Codex",
    "com.openai.chat": "ChatGPT",
    "com.anthropic.claudefordesktop": "Claude",
    "com.electron.wispr-flow": "Wispr Flow",
}


@dataclass(frozen=True, slots=True)
class WisprDictation:
    wispr_id: str
    created_at: datetime
    text: str
    raw_text: str | None
    app_name: str | None
    duration_seconds: float | None


def app_name(bundle_id: str | None) -> str | None:
    """The name an app goes by, from its bundle identifier."""

    if not bundle_id:
        return None
    if bundle_id in APP_NAMES:
        return APP_NAMES[bundle_id]
    try:  # the installed app's own name, on macOS
        from AppKit import NSWorkspace

        url = NSWorkspace.sharedWorkspace().URLForApplicationWithBundleIdentifier_(bundle_id)
        if url is not None:
            return Path(str(url.path())).stem
    except Exception:
        pass
    return bundle_id.rsplit(".", 1)[-1]


def read_history(database: Path) -> list[WisprDictation]:
    """Wispr Flow's finished dictations, oldest first. Dismissed, failed, unfinished and empty
    ones are left out; the text is what Wispr delivered (the user's edit if there is one)."""

    with closing(connect_readonly(database)) as connection:
        rows = connection.execute(
            """SELECT transcriptEntityId, timestamp, editedText, formattedText, asrText, app,
                      duration
               FROM History
               WHERE status IN ('formatted', 'raw_transcript') AND COALESCE(isArchived, 0) = 0
               ORDER BY timestamp"""
        ).fetchall()
    out: list[WisprDictation] = []
    for wispr_id, stamp, edited, formatted, asr, bundle, duration in rows:
        text = next(
            (value.strip() for value in (edited, formatted, asr) if value and value.strip()), ""
        )
        if not text or not wispr_id or not stamp:
            continue
        try:
            created = datetime.fromisoformat(str(stamp).replace(" +00:00", "+00:00"))
        except ValueError:
            continue
        if created.tzinfo is None:
            created = created.replace(tzinfo=UTC)
        out.append(
            WisprDictation(
                str(wispr_id),
                created.astimezone(),
                text,
                asr.strip() if asr and asr.strip() else None,
                app_name(bundle),
                float(duration) if duration else None,
            )
        )
    return out


def import_history(store: Any, database: Path, *, dry_run: bool = False) -> tuple[int, int]:
    """Copy Wispr Flow's dictations into Talkies' history: (imported, already there).

    Each keeps its time, app, length, raw and final text, marked ``source: wispr``; run again,
    it adds only what is new. Audio stays in Wispr. Nothing is sent anywhere.
    """

    dictations = read_history(database)
    known = store.imported_ids("wispr")
    new = [item for item in dictations if item.wispr_id not in known]
    if not dry_run and new:
        store.save_many(
            [
                {
                    "mode": "dictation",
                    "text": item.text,
                    "status": "pasted",
                    "raw_text": item.raw_text,
                    "duration_seconds": item.duration_seconds,
                    "app_name": item.app_name,
                    "created_at": item.created_at,
                    "metadata": {
                        "source": "wispr",
                        "source_id": item.wispr_id,
                        "model": "Wispr Flow",
                    },
                }
                for item in new
            ]
        )
    return len(new), len(dictations) - len(new)


def iter_clips(
    database: Path,
    *,
    reference: str = "auto",
    skipped: dict[str, int] | None = None,
) -> Iterable[WisprClip]:
    """Yield usable History rows that carry audio, oldest first.

    ``reference`` picks the reference text: ``auto`` uses ``editedText`` only when the user
    actually changed the words of Wispr's formatted output, else the raw cloud ``asrText``.
    Wispr also fills ``editedText`` for unedited dictations, a copy of the LLM-polished
    ``formattedText``, which is further from what was said than ``asrText``.
    """
    if reference not in REFERENCE_CHOICES:
        raise ValueError(f"reference must be one of {', '.join(REFERENCE_CHOICES)}")
    counts = skipped if skipped is not None else {}

    def skip(reason: str) -> None:
        counts[reason] = counts.get(reason, 0) + 1

    with closing(connect_readonly(database)) as connection:
        rows = connection.execute(
            """SELECT transcriptEntityId, audio, asrText, formattedText, editedText,
                      status, isArchived, duration
               FROM History
               WHERE audio IS NOT NULL AND length(audio) > 0
               ORDER BY timestamp, rowid"""
        )
        for entity_id, audio, asr, formatted, edited, status, archived, duration in rows:
            if archived:
                skip("archived")
                continue
            if status is None or str(status).casefold() in SKIPPED_STATUSES:
                skip(f"status:{status}")
                continue
            if not _is_wav(audio):
                skip("not_wav")
                continue
            text, source = choose_reference(asr, formatted, edited, reference)
            if not text:
                skip("empty_reference")
                continue
            yield WisprClip(
                entity_id=str(entity_id or ""),
                audio=bytes(audio),
                reference=text,
                reference_source=source,
                duration_seconds=_wav_seconds(audio) or _float_or_none(duration),
            )


def choose_reference(
    asr: str | None,
    formatted: str | None,
    edited: str | None,
    preference: str = "auto",
) -> tuple[str, str]:
    """Return ``(text, source)``; text is empty when the chosen source has nothing."""
    asr, formatted, edited = (_clean(asr), _clean(formatted), _clean(edited))
    if preference == "asr":
        return asr, "asr"
    if preference == "formatted":
        return formatted, "formatted"
    if preference == "edited":
        return (edited, "edited") if edited else (asr, "asr")
    if edited and _words(edited) != _words(formatted):
        return edited, "edited"
    return asr, "asr"


def export_benchmark(
    out_dir: Path,
    database: Path | None = None,
    *,
    reference: str = "auto",
) -> ExportSummary:
    """Write Wispr clips as WAV files plus a Talkies benchmark manifest in ``out_dir``.

    The manifest is a JSON array of ``{"audio", "reference"}`` objects, the format
    ``TranscriptStore.corrected_pairs()`` emits and ``benchmark.load_pairs()`` reads. Audio
    paths are relative to the manifest, so the directory can be moved. Each item also has
    ``reference_source``, ``wispr_id`` and ``duration_seconds``, which the loader ignores.
    """
    out_dir = out_dir.expanduser()
    audio_dir = out_dir / AUDIO_DIR_NAME
    audio_dir.mkdir(parents=True, exist_ok=True)
    skipped: dict[str, int] = {}
    sources: dict[str, int] = {}
    items: list[dict[str, object]] = []
    total_seconds = 0.0
    used_names: set[str] = set()
    for index, clip in enumerate(
        iter_clips(database or default_database(), reference=reference, skipped=skipped)
    ):
        name = _audio_name(clip.entity_id, index, used_names)
        (audio_dir / name).write_bytes(clip.audio)
        items.append(
            {
                "audio": f"{AUDIO_DIR_NAME}/{name}",
                "reference": clip.reference,
                "reference_source": clip.reference_source,
                "wispr_id": clip.entity_id,
                "duration_seconds": clip.duration_seconds,
            }
        )
        sources[clip.reference_source] = sources.get(clip.reference_source, 0) + 1
        total_seconds += clip.duration_seconds or 0.0
    manifest = out_dir / MANIFEST_NAME
    manifest.write_text(json.dumps(items, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return ExportSummary(manifest, len(items), skipped, sources, total_seconds)


def read_dictionary(database: Path | None = None) -> WisprDictionary:
    """Read the Wispr custom dictionary, skipping deleted rows.

    Entries without a replacement are vocabulary hints (for ``initial_prompt``). Entries with
    one become replacements, and snippets (spoken triggers for longer text) are kept apart.
    """
    vocabulary: list[str] = []
    seen: set[str] = set()
    replacements: dict[str, str] = {}
    snippets: dict[str, str] = {}
    with closing(connect_readonly(database or default_database())) as connection:
        rows = connection.execute(
            """SELECT phrase, replacement, isSnippet FROM Dictionary
               WHERE coalesce(isDeleted, 0) = 0
               ORDER BY coalesce(frequencyUsed, 0) DESC, createdAt, rowid"""
        ).fetchall()
    for phrase, replacement, is_snippet in rows:
        phrase = _clean(phrase)
        replacement = _clean(replacement)
        if not phrase:
            continue
        if replacement and replacement != phrase:
            (snippets if is_snippet else replacements)[phrase] = replacement
        elif phrase.casefold() not in seen:
            seen.add(phrase.casefold())
            vocabulary.append(phrase)
    return WisprDictionary(vocabulary, replacements, snippets)


def build_initial_prompt(terms: Iterable[str], max_chars: int = MAX_PROMPT_CHARS) -> str:
    """Join distinct single-line terms into a short glossary sentence for Whisper."""
    chosen: list[str] = []
    seen: set[str] = set()
    for term in terms:
        term = " ".join(str(term).split())
        if not term or term.casefold() in seen:
            continue
        candidate = ", ".join([*chosen, term])
        if len("Glossary: " + candidate + ".") > max_chars:
            break
        seen.add(term.casefold())
        chosen.append(term)
    return f"Glossary: {', '.join(chosen)}." if chosen else ""


def replacements_toml(replacements: dict[str, str]) -> str:
    lines = "".join(
        f"{json.dumps(source, ensure_ascii=False)} = {json.dumps(target, ensure_ascii=False)}\n"
        for source, target in sorted(replacements.items(), key=lambda pair: pair[0].casefold())
    )
    return "[replacements]\n" + lines


def _clean(value: object) -> str:
    return str(value).strip() if value is not None else ""


def _words(text: str) -> list[str]:
    return _WORD.findall(text.casefold())


def _is_wav(audio: bytes) -> bool:
    return len(audio) > 44 and audio[:4] == b"RIFF" and audio[8:12] == b"WAVE"


def _wav_seconds(audio: bytes) -> float | None:
    try:
        with wave.open(io.BytesIO(audio)) as handle:
            return handle.getnframes() / handle.getframerate()
    except (wave.Error, EOFError, ZeroDivisionError):
        return None


def _float_or_none(value: object) -> float | None:
    try:
        return float(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _audio_name(entity_id: str, index: int, used: set[str]) -> str:
    stem = _UNSAFE_NAME.sub("", entity_id)[:64] or f"clip-{index:04d}"
    name = f"wispr-{stem}.wav"
    if name in used:
        name = f"wispr-{stem}-{index:04d}.wav"
    used.add(name)
    return name


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m talkies.wispr", description="Use local Wispr Flow data with Talkies"
    )
    parser.add_argument("--database", type=Path, default=None, help="Wispr flow.sqlite path")
    commands = parser.add_subparsers(dest="command", required=True)
    export = commands.add_parser("export-benchmark", help="write WAV clips and a manifest")
    export.add_argument("out_dir", type=Path, nargs="?", default=None)
    export.add_argument("--reference", choices=REFERENCE_CHOICES, default="auto")
    dictionary = commands.add_parser("dictionary", help="print vocabulary as Talkies config")
    dictionary.add_argument("--json", action="store_true", help="print JSON instead of TOML")
    dictionary.add_argument("--include-snippets", action="store_true")
    args = parser.parse_args(argv)
    database = args.database or default_database()
    try:
        if args.command == "export-benchmark":
            summary = export_benchmark(
                args.out_dir or default_benchmark_dir(), database, reference=args.reference
            )
            print(
                f"Wrote {summary.exported} clips ({summary.audio_seconds / 60:.1f} min) "
                f"to {summary.manifest_path}"
            )
            print(f"Reference sources: {summary.reference_sources}")
            if summary.skipped:
                print(f"Skipped: {summary.skipped}")
            return 0
        entries = read_dictionary(database)
        replacements = entries.talkies_replacements(include_snippets=args.include_snippets)
        prompt = entries.initial_prompt()
        if args.json:
            payload = {
                "vocabulary": entries.vocabulary,
                "replacements": replacements,
                "snippets": entries.snippets,
                "initial_prompt": prompt,
            }
            print(json.dumps(payload, indent=2, ensure_ascii=False))
        else:
            print("[transcription]")
            print(f"initial_prompt = {json.dumps(prompt, ensure_ascii=False)}")
            print()
            print(replacements_toml(replacements), end="")
            if entries.snippets and not args.include_snippets:
                print(f"# {len(entries.snippets)} snippets omitted; add --include-snippets")
        return 0
    except (OSError, sqlite3.Error, ValueError) as exc:
        print(f"talkies: wispr import failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
