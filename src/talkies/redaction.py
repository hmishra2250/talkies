"""Preview and permanently remove a phrase from a saved meeting and its local derivatives."""

from __future__ import annotations

import contextlib
import hashlib
import hmac
import json
import sqlite3
import uuid
from pathlib import Path
from typing import Any

from . import collections, notefile

# Search filling and the folder's display name do not change the source the person approved.
_SOURCE = (
    "id",
    "created_at",
    "mode",
    "status",
    "text",
    "raw_text",
    "metadata_json",
    "edited_at",
    "audio_path",
    "note_path",
    "app_name",
    "folder_id",
)
EFFECTS = [
    "Replace every exact, case-sensitive occurrence in this transcript with [removed].",
    "Delete the entire linked recording and Markdown note, including changes made to the note. "
    "Shared files remain and are reported.",
    "Remove earlier transcripts, timed lines, the meeting title, speaker labels and samples, "
    "generated write-ups, your typed notes, linked to-dos and this meeting’s local chat.",
    "Clear this meeting’s Undo and local search copies. New write-ups use the remaining text. "
    "The original recording will no longer be available to transcribe again.",
]
WARNING = (
    "This cannot be undone. Published reading pages, exported clips, backups, original imported "
    "files and text already sent to other apps or providers can still contain the removed words. "
    "Talkies cannot recall those copies. Failed file deletions are reported."
)


def source_key(row: dict[str, Any]) -> str:
    return hashlib.sha256(
        json.dumps([row.get(key) for key in _SOURCE], ensure_ascii=False).encode("utf-8")
    ).hexdigest()


def _token(row: dict[str, Any], phrase: str) -> str:
    files = []
    for path in _files(row):
        try:
            info = path.lstat()
            files.append(
                [
                    str(path),
                    info.st_dev,
                    info.st_ino,
                    info.st_size,
                    info.st_mtime_ns,
                    info.st_ctime_ns,
                ]
            )
        except FileNotFoundError:
            files.append([str(path), None])
    return hashlib.sha256(
        json.dumps([source_key(row), phrase, files], ensure_ascii=False).encode("utf-8")
    ).hexdigest()


def _row(service: Any, number: int) -> dict[str, Any]:
    row = service.store.get(number)
    if row is None or row.get("mode") != "meeting":
        raise ValueError("Choose a saved meeting")
    if row.get("status") in {"cancelled", "failed"}:
        raise ValueError("Restore the meeting or finish its transcription first")
    return row


def _busy(service: Any, row: dict[str, Any]) -> None:
    number = int(row["id"])
    about = json.loads(str(row.get("metadata_json") or "{}"))
    if service.takeout.running:
        raise ValueError(
            "Talkies is taking everything out. Finish or stop that export before removing text"
        )
    if (
        number in service._retrying | service._writing_up | service._separating | service._deleting
        or about.get("voices_status") == "working"
        or service._finishing
        or service.files.busy
    ):
        raise ValueError("Talkies is still working on recordings. Try again when that finishes")


def _files(row: dict[str, Any]) -> list[Path]:
    about = json.loads(str(row.get("metadata_json") or "{}"))
    paths: set[Path] = set()
    for value in (row.get("audio_path"), row.get("note_path"), about.get("voices_audio")):
        if value:
            path = Path(str(value))
            paths.add(path)
            paths.update(path.parent / (path.stem + suffix) for suffix in notefile.ASSET_SUFFIXES)
    return sorted(paths)


def _protected_files(paths: list[Path], used: set[str]) -> set[str]:
    """Keep every alias of another row's source and the sidecars beside it."""

    linked = set()
    identities = set()
    for value in used:
        path = Path(value)
        for candidate in [path, *(path.parent / (path.stem + s) for s in notefile.ASSET_SUFFIXES)]:
            linked.add(candidate.resolve())
            with contextlib.suppress(FileNotFoundError):
                info = candidate.stat()
                identities.add((info.st_dev, info.st_ino))
    protected = set(used)
    for path in paths:
        same = path.resolve() in linked
        with contextlib.suppress(FileNotFoundError):
            info = path.stat()
            same |= (info.st_dev, info.st_ino) in identities
        if same:
            protected.add(str(path))
    return protected


def command(service: Any, request: dict[str, Any]) -> dict[str, Any]:
    phrase = request.get("phrase")
    if not isinstance(phrase, str) or not phrase.strip() or len(phrase) > 1000:
        raise ValueError("Choose between 1 and 1,000 characters from the transcript")
    if phrase == "[removed]":
        raise ValueError("Choose the original words, rather than a removal marker")
    number = request.get("id")
    if isinstance(number, bool) or not isinstance(number, int) or number <= 0:
        raise ValueError("Choose a saved meeting")
    with service._writing_lock:
        row = _row(service, number)
        _busy(service, row)
        matches = str(row["text"]).count(phrase)
        if not matches:
            raise ValueError("Those exact words are no longer in the transcript. Select them again")
        paths = _files(row)
        if request["command"] == "redact_preview":
            return {
                "ok": True,
                "token": _token(row, phrase),
                "matches": matches,
                "text": str(row["text"]).replace(phrase, "[removed]"),
                "effects": EFFECTS,
                "files": [str(path) for path in paths if path.exists() or path.is_symlink()],
                "pages": collections.showing(number),
                "warning": WARNING,
            }
        supplied = request.get("token")
        if (
            request.get("confirm") is not True
            or not isinstance(supplied, str)
            or len(supplied) != 64
            or any(char not in "0123456789abcdef" for char in supplied)
        ):
            raise ValueError("Preview the removal and confirm its consequences first")
        if not hmac.compare_digest(supplied, _token(row, phrase)):
            raise ValueError("The meeting changed. Preview the removal again")
        service._deleting.add(number)
    about = json.loads(str(row.get("metadata_json") or "{}"))
    try:
        with service._privacy_lock:
            for cancel in service._sending.pop(number, set()):
                cancel()
        # The irreversible row replacement precedes all best-effort cleanup. Its chat IDs and
        # protected audio names remain durable if the process stops between these steps.
        with service._writing_lock, service._voices_lock, service._privacy_lock:
            if not hmac.compare_digest(supplied, _token(row, phrase)):
                raise ValueError("The meeting’s files changed. Preview the removal again")
            service.store.redact_text(
                number,
                phrase,
                was=row,
                revision=uuid.uuid4().hex,
                files=[str(path) for path in paths],
            )
            service.drop_held(number)
            service.replaced.forget(number)
            service.drop_from_briefs(number)
            for key in [key for key in service._compared if key[0] == number]:
                service._compared.pop(key, None)
        kept, waiting, left = [], [], set()
        cleanup_failed = False
        try:
            chats = list(about.get("redaction_chats") or [])
            if about.get("chat_thread") and about["chat_thread"] not in chats:
                chats.append(about["chat_thread"])
            for thread in chats:
                try:
                    providers = service._drop_chat(thread)
                    kept.extend(providers)
                    if providers:
                        waiting.append(thread)
                except (OSError, RuntimeError, ValueError):
                    waiting.append(thread)
                    kept.append("Local chat")
            service.store.update_metadata(number, {"redaction_chats": waiting})
            shared = _protected_files(paths, service.store.files_in_use())
            links = {str(path.resolve()) for path in paths if path.is_symlink() and path.exists()}
            left = {str(path) for path in notefile.delete_meeting_assets(row, in_use=shared)}
            left.update(str(path) for path in paths if path.exists() or path.is_symlink())
            left.update(links)
            left.update(
                str(path) for path in about.get("redaction_left", []) if Path(path).exists()
            )
            audio = [
                str(path) for path in (row.get("audio_path"), about.get("voices_audio")) if path
            ]
            removed = [path for path in audio if path not in shared and not Path(path).exists()]
            service.store.release_redacted_audio(removed)
            service.store.update_metadata(
                number, {"redaction_left": sorted(left)}, drop=("redaction_cleanup_error",)
            )
            kept = sorted(set(kept))
        except (OSError, sqlite3.Error, RuntimeError, ValueError):
            cleanup_failed = True
            left.update(str(path) for path in paths if path.exists() or path.is_symlink())
            # The row is already redacted. Report a partial result even when persisting the
            # cleanup warning also fails, so the window cannot offer to restore the old words.
            with contextlib.suppress(OSError, sqlite3.Error):
                service.store.update_metadata(
                    number, {"redaction_left": sorted(left), "redaction_cleanup_error": True}
                )
        pages = collections.showing(number)
        message = "Removed from the saved transcript."
        if not cleanup_failed and not left and not kept:
            message += " Cleared its local derivatives."
        if cleanup_failed:
            message += " Cleanup was interrupted. Review the remaining files and clear the chat."
        if left:
            message += " Some linked files remain. Review the listed files before sharing."
        if kept:
            message += " Some local assistant sessions could not be removed."
        if pages:
            message += " Published pages may still show earlier text."
        return {
            "ok": True,
            "redacted": True,
            "transcript_id": number,
            "cleanup_failed": cleanup_failed,
            "left": sorted(left),
            "kept": kept,
            "pages": pages,
            "message": message,
        }
    finally:
        with service._writing_lock:
            service._deleting.discard(number)
