"""What the window's palette (⌘K) finds among the recordings, while somebody types.

History's search answers with whole transcripts, an hour of talk in each meeting. This one is asked
at every pause in the typing, so it answers with what a row shows and nothing more: first the
meetings and voice notes, those called what was typed before those where it was only said, then the
dictations, newest first. What was discarded is left out; History still finds it.
"""

from __future__ import annotations

import json
import re
from typing import Any

from . import found
from .fold import fold
from .looking import Looking, by_day, looking, other_forms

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


def in_any_form(store: Any, looked: Looking, **among: Any) -> tuple[Looking, bool]:
    """``looked``, or the same words in other forms where nobody said them in this one: whether
    it is those."""

    forms = other_forms(looked)
    if forms is None or store.search(looked=looked, about=True, limit=1, **among):
        return looked, False
    found_so = bool(store.search(looked=forms, about=True, limit=1, **among))
    return (forms, True) if found_so else (looked, False)


def find(store: Any, typed: str) -> dict[str, Any]:
    looked = looking(typed) if typed.strip() else None
    if not looked:
        return dict(NOTHING)
    looked, day = read_as_day(store, typed, looked, include_discarded=False)
    looked, started = in_any_form(store, looked)
    titled = _titled(store, looked, TITLED, started)
    if len(titled) < TITLED and (forms := other_forms(looked)):
        # "pricing" was dictated often, and the call was about the price: after those that say it
        # as it was typed.
        there = {row["id"] for row in titled}
        others = [row for row in _titled(store, forms, TITLED * 2, True) if row["id"] not in there]
        titled += others[: TITLED - len(titled)]
    # The same few words are dictated again and again: the newest stands for them.
    said: dict[str, dict[str, Any]] = {}
    among = {"about": True, "include_discarded": False, "mode": "dictation", "limit": SAID * 10}
    for row in store.search(looked=looked, **among):
        said.setdefault(fold(str(row.get("text") or "")), row)
    # "lease" is a word, and only a part of "please": those that say the word come first.
    whole = sorted(said.values(), key=lambda row: not _begins_a_word(row, looked.words))
    # As History counts them, which is where "Show all" leads.
    total = len(store.search(looked=looked, about=True, brief=True))
    return {
        "titled": titled,
        "said": [_row(row, looked.words, started) for row in whole[:SAID]],
        "total": total,
        **({"day": day} if day else {}),
    }


def _begins_a_word(row: dict[str, Any], words: tuple[str, ...]) -> bool:
    text = fold(str(row.get("text") or ""))
    return all(re.search(rf"(?<!\w){re.escape(fold(word))}", text) for word in words)


def _titled(store: Any, looked: Looking, most: int, started: bool) -> list[dict[str, Any]]:
    """The meetings and voice notes ``looked`` finds: those called so, then the newest.
    ``started``: by how the words start (looking.other_forms)."""

    long = [
        int(row["id"])
        for mode in ("meeting", "note")
        for row in store.search(
            looked=looked, about=True, include_discarded=False, mode=mode, brief=True
        )[:TITLES_READ]
    ]
    words = [fold(word) for word in looked.words]
    titles = store.titles(long)

    def not_called(ident: int) -> bool:
        title = fold(titles.get(ident, ("", ""))[0])
        return not words or not all(word in title for word in words)

    newest = sorted(long, key=lambda ident: titles.get(ident, ("", ""))[1], reverse=True)
    first = sorted(newest, key=not_called)[: most * 3]
    read = store.search(ids=first, limit=len(first)) if first else []
    rows = {int(row["id"]): row for row in read}
    there = [ident for ident in first if ident in rows]
    there.sort(key=lambda i: not_called(i) and not _begins_a_word(rows[i], looked.words))
    return [_row(rows[ident], looked.words, started) for ident in there[:most]]


def by_id(store: Any, ids: list[int]) -> dict[str, Any]:
    """The same rows for recordings gone to before. One deleted since is not among them."""

    rows = store.search(ids=ids, limit=len(ids), include_discarded=False)
    return {"rows": [_row(row, ()) for row in rows]}


def _row(row: dict[str, Any], words: tuple[str, ...], started: bool = False) -> dict[str, Any]:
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
    if started:
        where = found.to_word_ends(where)
    # A heading, as cue words are pasted (cues.py), reads "Goal: ..." in a line.
    begins = re.sub(r"(?m)^#{1,6} +(.+)$", r"\1:", text[: BEGINS_CHARS * 2])
    begins = " ".join(begins.split())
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
