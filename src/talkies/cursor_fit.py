"""Making a dictation fit where the cursor is: its first capital, a space, its last full stop.

Speech models write every dictation as a sentence of its own. Said into the middle of one,
"And then we ship it." should arrive as "and then we ship it". Only those three things change,
and only when the text on both sides of the cursor was read: a field that can't be read gets
the words exactly as they were. Terminals and Exact mode never come here (the caller's check).

A capital is taken off only a word from the short list below, words that are never a name.
"Priya", "GitHub", "API" and any word not listed keep their case, wherever they land.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable

# Words that open a sentence and are no one's name. Left out on purpose because they are also
# names or things: will, may, mark, bill, grace, hope, art, rose, sue, pat, march, august, us.
_ORDINARY_WORDS = """
    a about above according across actually add after afterwards again all almost already also
    although always an and another any anyone anything anyway are around as ask at basically
    be because been before being below besides best better between both but by call can check
    could did do does doing done down each either else especially even eventually every
    everyone everything exactly except finally first for from get give go going great had has
    have having he hello hence her here him his how however if in including indeed instead into
    is it its just keep last later let like likewise look make many maybe me meanwhile might
    more most much must my never next no nobody none not nothing now obviously of off often ok
    okay on once one only open or other otherwise our out over perhaps please possibly probably
    put quite rather really remember right same second see send several she should similarly
    since so some someone something sometimes soon still such sure take than thank thanks that
    the their them then there therefore these they third this those though through thus to
    today together tomorrow tonight too try two under unfortunately unless until up use usually
    very was we well were what whatever when whenever where whereas whether which while who
    whoever whole whom whose why with within without would yes yesterday yet you your
"""
_ORDINARY = frozenset(_ORDINARY_WORDS.split())
_CONTRACTION = re.compile(r"(?:'|’)(?:s|re|ve|ll|d|t|m)$", re.IGNORECASE)

_CLOSERS = "\"'”’)]}»"
_SENTENCE_END = re.compile(rf"[.!?…।॥。！？][{re.escape(_CLOSERS)}]*$")
# A line holding only a list mark, a quote mark or a heading's hashes hasn't begun yet.
_LINE_MARK = re.compile(r"\s*(?:[-*+•–>#]+|\(?\w{1,2}[.)]|\[[ xX]?\])?(?:\s+\[[ xX]?\])?\s*")
_ABBREVIATION = re.compile(
    r"(?:\b(?:\w\.)+\w|\b(?:etc|vs|approx|no|dr|mr|mrs|ms|st|jr|sr))\.$", re.I
)
# Scripts written without spaces between words.
_UNSPACED = re.compile(
    "[\u0e00-\u0eff\u1000-\u109f\u1780-\u17ff\u3040-\u30ff\u3400-\u9fff\uff00-\uff60]"
)


def _word(character: str) -> bool:
    return character.isalnum() or unicodedata.category(character) in {"Mn", "Mc"}


def _line(before: str) -> str:
    return re.split(r"[\n\r\u2028\u2029]", before)[-1]


def _mid_sentence(before: str) -> bool:
    """Whether the words before the cursor are a sentence still going on this line."""

    line = _line(before)
    if not line.strip() or _LINE_MARK.fullmatch(line):
        return False
    said = line.rstrip()
    if _ABBREVIATION.search(said):
        return True
    # After a colon either case is right, and after a dash or a bracket too: only clear
    # signs count, a word, a comma or a semicolon.
    return not _SENTENCE_END.search(said) and (_word(said[-1]) or said[-1] in ",;")


def _lower_first(text: str, keep: frozenset[str]) -> str:
    found = re.match(r"[^\W\d_]+(?:['’][^\W\d_]+)?", text)
    if not found:
        return text
    word = found.group()
    if not word[0].isupper() or (len(word) > 1 and not word[1:].islower()):
        return text
    plain = _CONTRACTION.sub("", word).casefold()
    if (
        word.casefold() in keep
        or plain in keep
        or text[found.end() : found.end() + 1] in tuple("-_/@.#")
    ):
        return text  # "Next.js", "Open-Meteo": not the word on the list
    if plain not in _ORDINARY and word.casefold() not in {"don't", "don’t", "won't", "won’t"}:
        return text
    return word[0].lower() + text[1:]


def _opens(text: str) -> bool:
    """Whether ``text`` starts with something a space belongs before."""

    return _word(text[0]) or text[0] in "([{\"'“‘«#@$£€₹&~`+*" or text[0] == "\u00bf"


def _space_before(before: str, text: str) -> bool:
    last = before[-1]
    if last.isspace() or not _opens(text):
        return False
    if _UNSPACED.match(last) or _UNSPACED.match(text):
        return False
    if _word(last) or last in ".,;:!?…।॥%)]}”»":
        # An address or a path being written ("https://", "src/app."): no space inside it.
        run = re.split(r"\s", before)[-1]
        return not re.search(r"://|^[~./\\]|[\w-][/\\][\w-]|^www\.|\w@\w", run)
    if last in "\"'’":  # straight quotes open and close: this one closes something
        return bool(re.search(r"[\w.,!?…][\"'’]$", before))
    return False


def fit(text: str, before: str | None, after: str | None, *, keep: Iterable[str] = ()) -> str:
    """``text`` as it should go in between ``before`` and ``after``, the text of the field on
    each side of the cursor (or of the selection it replaces). Either being None means the
    field wasn't read: ``text`` as it is. ``keep``: names whose case is the user's."""

    if before is None or after is None or not text.strip():
        return text
    if before and after and _word(before[-1]) and _word(after[0]):
        return text  # inside a word: nothing sensible to do there
    names = frozenset(part for name in keep for part in (name.casefold(), *name.casefold().split()))
    middle = _mid_sentence(before)
    if middle:
        text = _lower_first(text, names)
    rest = re.split(r"[\n\r\u2028\u2029]", after)[0]
    follows = rest.lstrip()[:1]
    if (
        follows
        and re.search(r"(?<![.])[.।]$", text)
        and not _ABBREVIATION.search(text)
        and "\n" not in text
        and (
            follows.islower()
            or follows.isdigit()
            or follows in ",;:.!?)]}”।…–—"
            or middle
            and not follows.isupper()
        )
    ):
        text = text[:-1]  # the sentence goes on after it, or has its own mark
    if before and _space_before(before, text):
        text = " " + text
    if after and _word(after[0]) and not text[-1].isspace() and not _UNSPACED.match(after[0]):
        text += " "  # the next word would run on from the last
    return text
