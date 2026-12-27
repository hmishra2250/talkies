"""Optional local formatting and clipboard actions from Check details.

Start with the saved words. Re-running the full dictation pipeline could expand snippets
twice, lose indentation or reintroduce text someone has removed. Nothing is written back.
"""

from __future__ import annotations

from typing import Any

from . import earlier_text, while_talking
from .spoken_code import spoken_code
from .spoken_numbers import write_numbers

MAX_PREVIEW = 12_000


def _source(row: dict[str, Any] | None) -> str:
    if (
        row is None
        or row.get("status") not in {"saved", "pasted"}
        or row.get("mode") not in {"dictation", "note", "meeting"}
        or not str(row.get("text") or "").strip()
    ):
        raise ValueError("Open a saved transcript to check its details")
    return str(row["text"])


def preview(row: dict[str, Any]) -> str:
    text = _source(row)
    if row["mode"] == "meeting" or len(text) > MAX_PREVIEW:
        raise ValueError("Choose a dictation or note up to 12,000 characters long")
    if while_talking.split(text, earlier_text.metadata_of(row).get("copied"))[0] != text:
        raise ValueError("This includes clipboard text. Check the saved version instead.")
    # Keep formatting rules on their own line, away from the next paragraph.
    return "\n".join(write_numbers(spoken_code(line)) for line in text.split("\n"))


def copy_checked(service: Any, request: dict[str, Any]) -> dict[str, Any]:
    """Recheck the saved version and privacy at the point of copying. Never paste."""

    key = int(request.get("transcript_id") or 0)
    row = service.store.get(key)
    if not row or not request.get("shown"):
        raise ValueError(earlier_text.CHANGED)
    earlier_text.check_shown(row, str(request["shown"]))
    text = _source(row)
    if request.get("written") is True:
        value = preview(row)
    else:
        value = request.get("detail")
        if not isinstance(value, str) or not value.strip() or value not in text:
            raise ValueError(earlier_text.CHANGED)
    # Formatting may take long enough for a privacy change or deletion. As in redaction,
    # lock writes before privacy and check the current row just before the clipboard handoff.
    with service._writing_lock, service._privacy_lock:
        current = service.store.get(key)
        if not current or key in service._deleting:
            raise ValueError(earlier_text.CHANGED)
        earlier_text.check_shown(current, str(request["shown"]))
        service._copy(current, value)
    return {"ok": True, "delivery": "clipboard"}
