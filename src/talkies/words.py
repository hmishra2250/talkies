"""The Dictionary page's own requests: words changed several at a time, and where each came from.

The dictionary is one table of config.toml, what is heard -> what is written, and says of no entry
who put it there. Those an import added are in its own record (importers.move); those Talkies
offered and the user took, and those an AI assistant added for them (``talkies mcp``), are noted
here, in a private file, so that the page can say so. A note
holds only as long as the entry is as it was added: once changed, it is the user's own.
"""

from __future__ import annotations

import contextlib
import json
import logging
import re
import unicodedata
from collections.abc import Callable, Iterable, Iterator, Mapping
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

from . import respeak, roman
from .config import locked_file, state_dir, write_private_file
from .text import common_word

LOG = logging.getLogger(__name__)

# Where a word Talkies offered came from: a fix the user made, or the list of names it found
# misspelled in History (misspelled.py).
FIXED, FOUND = "fix", "found"
MOST_AT_ONCE = 2000
# What an AI assistant may add in one go, and how long a name and a way it is heard may be.
MOST_BY_ASSISTANT, NAME_CHARS, HEARD_CHARS, MOST_HEARD = 200, 60, 100, 10
# How much like the name a way it is heard must sound (respeak.alike). "cube control" is 0.65 of
# kubectl, "engine x" 0.74 of nginx; "list the files" is 0.29 of "rm -rf". Nearly the same where
# little else tells a name from other words: "dis approve" is 0.69 of Approve, "can't" 0.78 of Can.
SOUNDS_LIKE, SOUNDS_THE_SAME = 0.6, 0.86


def _path() -> Path:
    return state_dir() / "word-origins.json"


def _read() -> dict[str, list[str]]:
    with contextlib.suppress(OSError, ValueError):
        kept = json.loads(_path().read_text(encoding="utf-8"))
        if isinstance(kept, dict):
            return {
                str(phrase): [str(one) for one in note]
                for phrase, note in kept.items()
                if isinstance(note, list) and len(note) == 2
            }
    return {}


def remember(entries: Mapping[str, str], source: str, now: Mapping[str, str]) -> None:
    """Note that ``entries`` came from ``source``. ``now``: the dictionary as it is, for the notes
    of words no longer in it to go. A note is a nicety: failing to keep it is only logged."""

    try:
        with locked_file(_path()):
            notes = _read() | {phrase: [text, source] for phrase, text in entries.items()}
            kept = {phrase: note for phrase, note in notes.items() if now.get(phrase) == note[0]}
            write_private_file(_path(), json.dumps(kept) + "\n")
    except OSError as exc:
        LOG.warning("Where a word came from couldn't be noted: %s", type(exc).__name__)


def origins(now: Mapping[str, str]) -> dict[str, str]:
    """Phrase -> "fix", "found", or the name of the app it was brought over from, or of the
    assistant that added it."""

    out = {phrase: note[1] for phrase, note in _read().items() if now.get(phrase) == note[0]}
    from .importers.move import added_words

    for app, entries in added_words().items():
        out |= {phrase: app for phrase, text in entries.items() if now.get(phrase) == text}
    return out


def _change_words(service: Any, request: dict[str, Any]) -> dict[str, Any]:
    """{"set": {heard: written}, "remove": [heard], "source": ""}: all of it or none, saved once.
    "dictionary": in the client's list of that name, not the user's own; what those words were
    there comes back as "was"."""

    entries = request.get("set") or {}
    remove = request.get("remove") or []
    if not isinstance(entries, dict) or not isinstance(remove, list):
        raise ValueError("Which words to change is missing")
    if len(entries) + len(remove) > MOST_AT_ONCE:
        raise ValueError(f"That is more than {MOST_AT_ONCE:,} words at once")
    entries = {_line(heard): str(written).strip() for heard, written in entries.items()}
    if name := _line(request.get("dictionary") or ""):
        return {"ok": True, "was": service.change_list(name, entries, _lines(remove))}
    service.add_replacements(entries, _lines(remove))
    source = request.get("source")
    if source in (FIXED, FOUND):
        remember(entries, source, service.config.replacements)
    return {"ok": True}


def _add_words(service: Any, request: dict[str, Any]) -> dict[str, Any]:
    """{"words": [{"written": "kubectl", "heard": ["cube control"]}], "agent": "Claude Code"}: names
    an AI assistant adds for the user, while they let assistants make changes. It only ever adds:
    what the user has stays as it is, and is given back as ``kept``. All of it or none."""

    if refused := service._assistant_refusal({"via": "mcp"}):
        raise ValueError(refused)
    given = request.get("words")
    if not isinstance(given, list) or not given:
        raise ValueError("Which words to add is missing")
    if len(given) > MOST_BY_ASSISTANT:
        raise ValueError(f"That is more than {MOST_BY_ASSISTANT} words at once")
    config = service.config
    have = {phrase.casefold(): text for phrase, text in config.replacements.items()}
    # What the user's words, their clients' and their snippets are written or said by: an entry
    # for one of those would change what they do.
    lists = (config.replacements, *config.dictionaries.values())
    theirs = {text.casefold(): text for words in lists for text in words.values()}
    theirs |= {trigger.casefold(): trigger for trigger in config.snippets}
    entries: dict[str, str] = {}
    kept: list[str] = []
    for one in given:
        written, heard = _by_assistant(one)
        if have.get(written.casefold(), written) != written:
            kept.append(written)  # it would be written another way in its turn
            continue
        its_parts = set(_parts(written))
        # By itself too, so that its capitals are put right.
        for phrase in heard if _everyday(written) else (written, *heard):
            there = have.get(phrase.casefold())
            if there is None and all(
                theirs.get(part.casefold(), written) in its_parts for part in _parts(phrase)
            ):
                entries[phrase] = have[phrase.casefold()] = written
            elif there != written:
                kept.append(phrase)
        theirs.setdefault(written.casefold(), written)
    added = list(dict.fromkeys(entries.values()))
    if entries:
        service.add_replacements(entries)
        agent = _line(request.get("agent") or "")[:NAME_CHARS]
        source = "an AI assistant" if agent in ("", FIXED, FOUND) else agent
        remember(entries, source, service.config.replacements)
        service._say(
            {
                "kind": "done",
                "message": "New in your dictionary",
                "detail": added[0] if len(added) == 1 else f"{len(added)} words",
                "auto_hide_ms": 4000,
            }
        )
    return {"ok": True, "added": added, "kept": kept}


def _by_assistant(one: object) -> tuple[str, list[str]]:
    """A name and the ways it is heard, checked more closely than what the user types: somebody on
    a call may have talked the assistant into it, and every later dictation is written by it."""

    heard = one.get("heard") or [] if isinstance(one, dict) else None
    if not isinstance(heard, list) or not isinstance(one, dict):
        raise ValueError(
            "Each word needs how it is written, and may have a list of how it is heard"
        )
    written, heard = _line(one.get("written") or ""), _lines(heard)
    if len(heard) > MOST_HEARD:
        raise ValueError(f"“{written}”: at most {MOST_HEARD} ways it is heard")
    for text, most in ((written, NAME_CHARS), *((phrase, HEARD_CHARS) for phrase in heard)):
        if not text or len(text) > most or not text.isprintable() or not _WORD.search(text):
            raise ValueError(f"A word must be 1–{most} characters on one line, with a letter in it")
    if not _like_a_name(written):
        raise ValueError(f"“{written}” has marks in it that a name doesn’t: {BY_HAND}")
    others = [phrase for phrase in heard if phrase.casefold() != written.casefold()]
    if others and all(word.islower() and common_word(word) for word in _WORD.findall(written)):
        raise ValueError(f"“{written}” is everyday words: only names and terms can be added")
    for phrase in others or [written]:
        if _everyday(phrase):
            raise ValueError(
                f"“{phrase}” is an everyday word: wherever the user says it, “{written}” would be "
                "written. Leave it out"
            )
    for phrase in others:
        if not _sounds_like(phrase, written):
            raise ValueError(f"“{phrase}” doesn’t sound like “{written}”: {BY_HAND}")
    return written, others


BY_HAND = "leave it out, and the user can add it on Talkies’ Dictionary page if they want it"
_WORD = re.compile(r"[^\W\d_]+")
# Marks a name has, and where: "O'Brien", ".NET", "C++", "C#", "src/app.ts", "AT&T", "Reed & Moss".
# Elsewhere they are a command's or a link's: "/clear", "-rf", "~/", "a && b", "../x", "https://".
_NOT_A_NAMES = re.compile(r"(?:^|\s)(?!\.?\w|& )|\.\.|//|/(?:\s|$)|#\w|&(?!\s?[A-Z])|&.*&")
# Said in words: "see sharp", "node dot js".
_SAID = {"#": " sharp ", "+": " plus ", "&": " and ", ".": " dot ", "/": " slash "}
_LETTERS = {
    found[0]: found[1:]
    for found in re.findall(
        r"\w+",
        "aay bbee csee ddee eee feff ggee haitch ieye jjay kkay lell mem nen ooh ppee qcue rare "
        "sess ttee uyou vvee wdoubleyou xex ywhy zzee",
    )
}
_NO = {"no", "not", "never", "none", "without", "cannot", "dont", "cant", "wont"}


def _like_a_name(written: str) -> bool:
    """Nothing in it that a terminal or a browser would take for more than a name."""

    kinds = (unicodedata.category(char)[0] in "LMN" or char in " .'’-_/+#&" for char in written)
    return all(kinds) and not _NOT_A_NAMES.search(written)


def _sounds_like(heard: str, written: str) -> bool:
    """Whether ``heard`` can be what speech recognition made of somebody saying ``written``. Word
    by word where they have some in common: "do not merge" and "Do merge" sound much alike, but for
    the word that matters."""

    if roman.has_devanagari(heard):
        heard = roman.romanized(heard)
    if "".join(heard.split()).casefold() == "".join(written.split()).casefold():
        return True  # "g rpc" for gRPC
    said = re.sub(r"[#+&./]", lambda mark: _SAID[mark[0]], written)
    spelt = " ".join(_LETTERS.get(word.casefold(), word) for word in said.split())
    return any(_same_words(heard.split(), one.split()) for one in (written, said, spelt))


def _same_words(heard: list[str], written: list[str]) -> bool:
    changes = SequenceMatcher(
        None, [word.casefold() for word in heard], [word.casefold() for word in written], False
    ).get_opcodes()
    for what, start, end, first, last in changes:
        if what == "equal":
            continue
        ours, theirs = " ".join(heard[start:end]), " ".join(written[first:last])
        names = [word.lower() for word in _WORD.findall(theirs) if len(word) > 1]
        # Without the system's word list every word may be an everyday one.
        everyday = names and (all(map(common_word, names)) or not common_word("the"))
        no = any(
            word.replace("'", "").replace("’", "") in _NO or word.endswith(("n't", "n’t"))
            for word in f"{ours} {theirs}".casefold().split()
        )
        if respeak.alike(ours, theirs) < (SOUNDS_THE_SAME if everyday or no else SOUNDS_LIKE):
            return False
    return True


def _parts(phrase: str) -> Iterator[str]:
    """Every run of whole words in it, itself too."""

    words = phrase.split()
    for start in range(len(words)):
        for end in range(start + 1, len(words) + 1):
            yield " ".join(words[start:end])


def _everyday(text: str) -> bool:
    """One word of the language and nothing more, whatever its capitals: the dictionary looks for
    it in any."""

    found = _WORD.findall(text)
    return len(found) == 1 and common_word(found[0].lower())


def _line(text: object) -> str:
    return " ".join(str(text).split())


def _lines(texts: Iterable[object]) -> list[str]:
    return [_line(text) for text in texts]


READS: dict[str, str] = {}
WRITES = {"/api/words": ("change_words", ("set", "remove", "source", "dictionary"))}
COMMANDS: dict[str, Callable[[Any, dict[str, Any]], dict[str, Any]]] = {
    "change_words": _change_words,
    "add_words": _add_words,
}
