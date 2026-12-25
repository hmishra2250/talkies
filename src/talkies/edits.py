"""Spoken edits: a dictation that is only a command changes the dictation before it.

"Change Tuesday to Wednesday", "delete that", "make that a list": said as a whole dictation of
their own, these edit the text Talkies pasted just before, in the app it went into. Aqua Voice
(Realtime) and Wispr Flow (Command Mode) take free-form instructions through a cloud model;
Talkies takes a small fixed set of phrases, matched strictly, so an ordinary dictation is never
taken for one. The parser and the edits themselves are here, free of any platform; finding and
selecting the text in the app is ``injector.TextInjector.replace_typed``, and deciding when an
edit is safe at all is the daemon's (``TalkiesService._spoken_edit``).

A command must be the whole dictation, one sentence, in English, with nothing before or after
the phrase. "Change X to Y" counts only when X is in the dictation before; everything else is
the fixed phrases below.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, replace

from .text import _replace_words, apply_vocabulary, remove_fillers

# Two minutes: long enough to read back a few sentences and say what to fix, short enough that
# the text pasted is still what the user is looking at. Past it a phrase is dictation again.
EDIT_WINDOW_SECONDS = 120.0

# The phrases, as the Shortcuts page and the guide list them (with "that" or "this" alike).
DELETE = ("delete that", "scratch that")
UNDO = ("undo that", "undo")
LAST_WORD = ("delete the last word", "delete last word")
LAST_SENTENCE = ("delete the last sentence", "delete last sentence")
CAPITALIZE = ("capitalize that", "capitalise that")
UPPERCASE = ("uppercase that", "all caps that")
LOWERCASE = ("lowercase that", "no caps that")
LIST = ("make that a list", "make that a bulleted list", "make that a bullet list")
NUMBERED = ("make that a numbered list",)

_FIXED = {
    **dict.fromkeys(DELETE, "delete"),
    **dict.fromkeys(UNDO, "undo"),
    **dict.fromkeys(LAST_WORD, "last_word"),
    **dict.fromkeys(LAST_SENTENCE, "last_sentence"),
    **dict.fromkeys(CAPITALIZE, "capitalize"),
    **dict.fromkeys(UPPERCASE, "uppercase"),
    **dict.fromkeys(LOWERCASE, "lowercase"),
    **dict.fromkeys(LIST, "list"),
    **dict.fromkeys(NUMBERED, "numbered"),
}
# "Make this a list" is said as often as "make that a list" (Aqua's own example).
_FIXED.update({phrase.replace(" that", " this"): kind for phrase, kind in list(_FIXED.items())})

# "Change X to Y" and "replace X with Y": X at most this many words, Y at most that many.
CHANGE_WORDS = 5
TO_WORDS = 6
_CHANGE = re.compile(r"(?i)^(change|replace)\s+(.+)$")
_JOIN = {"change": r"\s+to\s+", "replace": r"\s+with\s+"}
# X that is only these words names nothing to find: "change it to blue" is an instruction to
# someone, and "change the to a" would change every "the".
_NOT_A_TARGET = frozenset(
    {
        *("a", "an", "the", "it", "its", "it's", "that", "this", "these", "those", "them"),
        *("they", "he", "she", "him", "her", "his", "my", "your", "our", "their", "me", "you"),
        *("we", "us", "i", "to", "of", "in", "on", "at", "for", "and", "or", "with", "all"),
        *("everything", "something", "anything", "nothing", "one", "some", "any", "is", "be"),
        *("back", "up", "out", "over", "here", "there", "so", "then", "now", "again", "too"),
    }
)
# "Change is hard to accept", "change will come to us": "change" the noun, then a verb.
_NOT_FIRST = frozenset(
    {
        *("is", "was", "are", "were", "will", "would", "can", "could", "should", "may", "might"),
        *("must", "has", "had", "have", "does", "did", "do", "happens", "happened", "comes"),
        *("came", "takes", "took", "makes", "made", "means", "seems", "feels", "isn't", "wasn't"),
        *("won't", "can't", "doesn't", "didn't", "of", "in", "for", "from", "management"),
        *("request", "requests", "log", "logs", "order", "orders", "control", "history"),
    }
)
_QUOTES = "\"'“”‘’«»"
_ENDS = " \t" + _QUOTES + ".,!?…;:"
_WORD = re.compile(r"[^\W_]+(?:['’][^\W_]+)*")


@dataclass(frozen=True, slots=True)
class SpokenEdit:
    """A command, as parsed: ``kind`` is one of the _FIXED kinds or "change"; a change
    carries each way its words split into (what to find, what to write), longest find first."""

    kind: str
    said: str
    changes: tuple[tuple[str, str], ...] = ()
    # Words to write that begin with one the dictionary writes small ("kubectl"): never given a
    # capital for the place they go to.
    small: frozenset[str] = frozenset()


@dataclass(frozen=True, slots=True)
class Result:
    """An edit worked out on the text: the text to put in its place, and what the pill says."""

    text: str
    message: str
    detail: str = ""


def _clean(text: str) -> str | None:
    """The dictation as one plain sentence, or None when it is more than one, a question
    ("Undo?") or a quotation ("“Delete that,” she said" is someone's words)."""

    value = remove_fillers(re.sub(r"\s+", " ", text or "")).strip()
    if value.rstrip(" .")[-1:] == "?" or value[:1] in _QUOTES:
        return None
    value = value.strip(_ENDS)
    if not value or "\n" in value:
        return None
    # A second sentence ("Delete that. Then add the date.") makes it a dictation.
    if re.search(r"[.!?…;:]\s", value):
        return None
    return value


def _words(text: str) -> list[str]:
    return _WORD.findall(text.casefold())


def parse(text: str) -> SpokenEdit | None:
    """The command a whole dictation is, or None for an ordinary dictation."""

    said = _clean(text)
    if said is None:
        return None
    phrase = " ".join(said.replace(",", " ").replace("’", "'").casefold().split())
    kind = _FIXED.get(phrase)
    if kind:
        return SpokenEdit(kind=kind, said=said)
    match = _CHANGE.match(said)
    if not match:
        return None
    verb = match.group(1).casefold()
    rest = match.group(2)
    changes = []
    for join in re.finditer(_JOIN[verb], rest, flags=re.IGNORECASE):
        old = rest[: join.start()].strip(_ENDS + ",")
        new = rest[join.end() :].strip(_ENDS + ",")
        old_words, new_words = _words(old), _words(new)
        if not old_words or not new_words:
            continue
        if len(old_words) > CHANGE_WORDS or len(new_words) > TO_WORDS:
            continue
        if all(word in _NOT_A_TARGET for word in old_words) or old_words[0] in _NOT_FIRST:
            continue
        changes.append((old, new))
    if not changes:
        return None
    changes.sort(key=lambda pair: -len(pair[0]))
    return SpokenEdit(kind="change", said=said, changes=tuple(changes))


def spelled(edit: SpokenEdit, replacements: dict[str, str], words: Iterable[str]) -> SpokenEdit:
    """A change with the user's dictionary: what to write as it writes it, and what to find as
    said first, then as it writes it, which is how the word is in the text if it was heard the
    same way there. ``words``: the user's words (text.apply_vocabulary); none leaves that out."""

    if edit.kind != "change":
        return edit
    words = list(words)

    def written(said: str) -> str:
        value = _replace_words(said, replacements)
        # After a comma: read as in the middle of a sentence, where a name is told by its capital.
        value = apply_vocabulary(f", {value}", words)[2:].strip()
        return value if _words(value) else said

    changes = [(old, written(new)) for old, new in edit.changes]
    changes += [(found, new) for old, new in changes if (found := written(old)) != new]
    lower = {word for word in (*words, *replacements.values()) if word[:1].islower()}
    small = {new for _old, new in changes if any(f"{new} ".startswith(f"{w} ") for w in lower)}
    return replace(edit, changes=tuple(dict.fromkeys(changes)), small=frozenset(small))


def _pattern(old: str) -> re.Pattern[str]:
    """``old`` as said, found whole-word in the text, whatever the case and the commas or
    quotes between its words ("Tuesday at noon" finds "Tuesday, at noon")."""

    words = [re.escape(word) for word in old.split()]
    between = r"[\s,;:" + re.escape(_QUOTES) + r"]+"
    return re.compile(r"(?<![\w'’])" + between.join(words) + r"(?![\w'’])", re.IGNORECASE)


def _like(found: str, new: str) -> str:
    """``new`` written the way ``found`` was: capitalised at a sentence start, or all capitals."""

    if len(found) > 1 and found.isupper() and new.islower():
        return new.upper()
    if found[:1].isupper() and new[:1].islower():
        return new[:1].upper() + new[1:]
    return new


def _quote(text: str, limit: int = 24) -> str:
    text = " ".join(text.split())
    return "“" + (text if len(text) <= limit else text[: limit - 1].rstrip() + "…") + "”"


def _count(words: int) -> str:
    return f"{words} word" if words == 1 else f"{words} words"


def _sentences(text: str) -> list[str]:
    # A sentence ends at its mark, or after a closing quote or bracket: “He said “Go.” Then …”.
    pieces = re.split(r"(?<=[.!?…])\s+|(?<=[.!?…][”\"’')\]])\s+|\n+", text.strip())
    return [piece for piece in pieces if piece.strip()]


def _items(text: str) -> list[str]:
    """What a list of the text would hold: its sentences, or else its comma-separated parts
    ("Milk, eggs and bread")."""

    lines = [line.strip() for line in text.strip().split("\n") if line.strip()]
    if len(lines) > 1:  # already lines (a list, say): one item each
        pieces = [re.sub(r"^(?:[-*•]|\d+[.)])\s+", "", line) for line in lines]
    else:
        pieces = _sentences(text)
        if len(pieces) < 2:
            body = text.strip().rstrip(".!?…")
            pieces = re.split(r",\s+(?:and\s+|or\s+)?|\s+(?:and|or)\s+(?=[^,]*$)", body)
    items = []
    for piece in pieces:
        item = piece.strip().rstrip(".;,").strip()
        if item:
            items.append(item[:1].upper() + item[1:])
    return items


def apply(edit: SpokenEdit, text: str, previous: str | None = None) -> Result | None:
    """The edit on ``text``, the dictation as it is in the app now. ``previous``: what it was
    before the last spoken edit, which "undo" puts back (with none, it takes the paste away).

    None when it doesn't apply: a change whose words aren't in the text, which is then an
    ordinary dictation. A Result whose text is ``text`` itself changes nothing (said why).
    """

    if edit.kind == "change":
        for old, new in edit.changes:
            pattern = _pattern(old)
            found = pattern.findall(text)
            if not found:
                continue
            if new in edit.small:
                value = pattern.sub(lambda _, new=new: new, text)
            else:
                value = pattern.sub(lambda m, new=new: _like(m.group(0), new), text)
            where = f"In {len(found)} places" if len(found) > 1 else ""
            return Result(value, f"Changed {_quote(found[0])} to {_quote(new)}", where)
        return None
    if edit.kind == "delete":
        return Result("", "Deleted", _count(len(text.split())))
    if edit.kind == "undo":
        if previous is None:
            return Result("", "Undone", "Paste removed")
        return Result(previous, "Undone", "Back as it was")
    if edit.kind == "last_word":
        match = re.search(r"\s*([^\s]+?)([.!?…,;:\"”’')\]]*)\s*$", text)
        if not match:
            return Result(text, "Nothing to delete")
        value = text[: match.start()] + match.group(2)
        if not value.strip(".!?…,;:\"”’')] "):
            value = ""
        return Result(value, f"Deleted {_quote(match.group(1).strip(_ENDS))}")
    if edit.kind == "last_sentence":
        sentences = _sentences(text)
        if len(sentences) < 2:
            return Result("", "Deleted the sentence", _count(len(text.split())))
        last = text.rstrip().rfind(sentences[-1])
        value = text[:last].rstrip()
        return Result(value, "Deleted the last sentence", _count(len(sentences[-1].split())))
    if edit.kind in {"capitalize", "uppercase", "lowercase"}:
        if edit.kind == "capitalize":
            value = re.sub(r"(?<![\w'’])([^\W\d_])", lambda m: m.group(1).upper(), text)
            message = "Capitalized"
        elif edit.kind == "uppercase":
            value, message = text.upper(), "Made uppercase"
        else:
            value, message = text.lower(), "Made lowercase"
        if value == text:
            return Result(text, "Nothing to change", "Already like that")
        return Result(value, message)
    if edit.kind in {"list", "numbered"}:
        items = _items(text)
        if len(items) < 2:
            return Result(text, "Not a list", "Needs two or more items")
        if edit.kind == "numbered":
            value = "\n".join(f"{number}. {item}" for number, item in enumerate(items, 1))
        else:
            value = "\n".join(f"- {item}" for item in items)
        if value == text:
            return Result(text, "Nothing to change", "Already a list")
        kind = "numbered list" if edit.kind == "numbered" else "list"
        return Result(value, f"Made a {kind}", f"{len(items)} items")
    raise ValueError(f"Not an edit: {edit.kind}")
