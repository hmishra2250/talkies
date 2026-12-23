"""What the window's palette (⌘K) finds among the recordings, while somebody types.

History's search answers with whole transcripts, an hour of talk in each meeting. This one is asked
at every pause in the typing, so it answers with what a row shows and nothing more: first the
meetings and voice notes, those called what was typed before those where it was only said, then the
dictations, newest first. What was discarded is left out; History still finds it.
"""

from __future__ import annotations

import json
from typing import Any

from . import found
from .fold import fold
from .looking import Looking, by_day, looking

TITLED = 4  # meetings and voice notes
SAID = 6  # dictations
# Among so many of the newest that match, those with the words in their title come first.
TITLES_READ = 300
BEGINS_CHARS = 140
NOTHING: dict[str, Any] = {"titled": [], "said": [], "total": 0}


def read_as_day(
    store: Any, typed: str, looked: Looking | None, **among: Any
) -> tuple[Looking | None, dict[str, Any] | None]:
    """What to look for, and the day in it. "pricing tuesday" is first two words that were said;
    when nobody said them, it is what was said about pricing that Tuesday. When both find
    something, the words are looked for and the day is there to be offered."""

    read = by_day(typed) if looked else None
    if read is None or not store.search(looked=read.looked, about=True, limit=1, **among):
        return looked, None
    said = bool(store.search(looked=looked, about=True, limit=1, **among))
    day = {"name": read.name, "typed": read.typed, "used": not said}
    return (looked if said else read.looked), day


def find(store: Any, typed: str) -> dict[str, Any]:
    looked = looking(typed) if typed.strip() else None
    if not looked:
        return dict(NOTHING)
    looked, day = read_as_day(store, typed, looked, include_discarded=False)

    def matching(**among: Any) -> list[dict[str, Any]]:
        return store.search(looked=looked, about=True, include_discarded=False, **among)

    long = [
        int(row["id"])
        for mode in ("meeting", "note")
        for row in matching(mode=mode, brief=True)[:TITLES_READ]
    ]
    words = [fold(word) for word in looked.words]
    titles = store.titles(long)

    def not_called(ident: int) -> bool:
        title = fold(titles.get(ident, ("", ""))[0])
        return not words or not all(word in title for word in words)

    newest = sorted(long, key=lambda ident: titles.get(ident, ("", ""))[1], reverse=True)
    first = sorted(newest, key=not_called)[:TITLED]
    rows = {int(row["id"]): row for row in store.search(ids=first, limit=TITLED)} if first else {}
    said = matching(mode="dictation", limit=SAID)
    # As History counts them, which is where "Show all" leads.
    total = len(store.search(looked=looked, about=True, brief=True))
    return {
        "titled": [_row(rows[ident], looked.words) for ident in first if ident in rows],
        "said": [_row(row, looked.words) for row in said],
        "total": total,
        **({"day": day} if day else {}),
    }


def by_id(store: Any, ids: list[int]) -> dict[str, Any]:
    """The same rows for recordings gone to before. One deleted since is not among them."""

    rows = store.search(ids=ids, limit=len(ids), include_discarded=False)
    return {"rows": [_row(row, ()) for row in rows]}


def _row(row: dict[str, Any], words: tuple[str, ...]) -> dict[str, Any]:
    try:
        metadata = json.loads(str(row.get("metadata_json") or "{}"))
    except json.JSONDecodeError:
        metadata = {}
    metadata = metadata if isinstance(metadata, dict) else {}
    mode, text = str(row.get("mode") or "dictation"), str(row.get("text") or "")
    whole = {
        "mode": mode,
        "text": text,
        "raw_text": row.get("raw_text"),
        "edited": bool(row.get("edited_at")),
        "metadata": metadata,
    }
    title = found.title(metadata)
    where = None
    if words and all(fold(word) in fold(title) for word in words):
        where = {"where": "title", "passage": found.around_all(title, words)}
    elif words:
        where = found.found_all(whole, words)
    begins = " ".join(text[: BEGINS_CHARS * 2].split())
    if len(begins) > BEGINS_CHARS:
        begins = begins[:BEGINS_CHARS].rsplit(" ", 1)[0] + "…"
    return {
        "id": int(row["id"]),
        "mode": mode,
        "title": title,
        "app_name": str(row.get("app_name") or "") or None,
        "created_at": str(row.get("created_at") or ""),
        "begins": begins,
        **({"private": True} if metadata.get("private") else {}),
        **({"found": {key: where[key] for key in ("where", "passage")}} if where else {}),
    }
