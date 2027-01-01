from __future__ import annotations

import json
import re
import unicodedata
from bisect import bisect_left
from collections import Counter
from collections.abc import Iterable
from functools import lru_cache
from pathlib import Path
from typing import Any

from . import said_twice
from .other_languages import words_not_sounds
from .project_terms import (
    Project,
    WrittenBefore,
    apply_project_terms,
    apply_written_before,
    everyday_word,
    one_of,
)
from .said_twice import last_mark
from .spoken_code import write_code
from .spoken_marks import bullet_points, keep_mentions, release
from .spoken_numbers import write_numbers, write_ports

# The letters and vowel signs of Devanagari and the other Indic scripts, without the danda (।)
# and double danda (॥), their full stops. Python's \w leaves out the vowel signs (मैंने is
# "म", "न" to it), so a word boundary would fall inside a Hindi word.
INDIC = "\u0900-\u0963\u0966-\u0dff"
_INDIC_LETTER = re.compile(f"[{INDIC}]")
_INDIC_FULL_STOP = "।॥"
# Hindi (and Marathi, Nepali) letters: the scripts whose sentences end with a danda.
_DEVANAGARI = re.compile("[\u0900-\u0963\u0966-\u097f]")
# Scripts written without spaces between words: Chinese, Japanese, Thai, Lao, Burmese and
# Khmer. How many words a text in one of them has cannot be told from the text alone.
UNSPACED_SCRIPT = re.compile(
    "[\u0e00-\u0eff\u1000-\u109f\u1780-\u17ff\u3040-\u30ff\u31f0-\u31ff"
    "\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\U00020000-\U0003134f]"
)

SPOKEN_COMMANDS = (
    (re.compile(r"\b(?:new paragraph|skip a line)\b[,.]?", re.IGNORECASE), "\n\n"),
    (re.compile(r"\b(?:new line|next line|line break)\b[,.]?", re.IGNORECASE), "\n"),
)


# What a terminal obeys rather than shows (escape codes begin with one of the first), what turns
# the direction of the text around it, and halves of letters no terminal can be sent.
_OBEYED = re.compile("[\x00-\x08\x0b-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069\ud800-\udfff]")


def for_terminal(text: object) -> str:
    """``text`` as a terminal may be given it. A name from an invitation, a title or a model's
    answer is other people's: an escape code in one could clear the screen, or fill the clipboard.
    New lines and tabs stay. Not for what a program reads (``talkies format``, JSON)."""

    return _OBEYED.sub("", str(text))


def json_for_terminal(value: object) -> str:
    """``value`` as JSON to print. What a terminal would obey is written as JSON's own ``\\u009b``,
    so a program that reads it gets back what was there."""

    said = json.dumps(value, ensure_ascii=False, indent=2)
    return _OBEYED.sub(lambda found: f"\\u{ord(found[0]):04x}", said)


def spoken_layout(text: str) -> str:
    """ "Dear Sam new line thanks" -> "Dear Sam\nthanks", unless the words are a noun, a name or
    a mention in the sentence ("a new line", "New Line Cinema"; see spoken_marks.py)."""

    return release(_write_layout(keep_mentions(text)))


def _write_layout(text: str) -> str:
    for pattern, replacement in SPOKEN_COMMANDS:
        text = pattern.sub(replacement, text)
    return text


# Parakeet v3 sometimes writes the spoken "new line" as one word ("stand-up, Newline, um,
# thanks"). Read as the command only on its own between pauses, before fillers take the
# commas away: "the newline character" is left alone.
_NEWLINE_WORD = re.compile(r"(?:^|(?<=[,.;:!?] ))newline(?=[,.;:!?]|\s*$)", re.IGNORECASE)

# Spoken punctuation, as Wispr Flow and Dragon take it. Whisper often punctuates around the
# spoken word itself ("Hello, comma, how are you? Question mark."), so that is absorbed.
_MARKS = {
    "comma": ",",
    "period": ".",
    "full stop": ".",
    "question mark": "?",
    "exclamation point": "!",
    "exclamation mark": "!",
    "colon": ":",
    "semicolon": ";",
    "semi colon": ";",
    "ellipsis": "…",
    "dot dot dot": "…",
    "open quote": "\u201c",
    "begin quote": "\u201c",
    "close quote": "\u201d",
    "end quote": "\u201d",
    "unquote": "\u201d",
    "open paren": "(",
    "open parenthesis": "(",
    "close paren": ")",
    "close parenthesis": ")",
    "em dash": "\u2014",
}
_SPOKEN_MARK = re.compile(
    r"[ \t]*[,.;:!?…]*[ \t]*\b("
    + "|".join(sorted(_MARKS, key=len, reverse=True))
    + r")\b[,.;:!?…]*",
    re.IGNORECASE,
)
_OPENING = {"\u201c", "("}


# A space left before a mark, once the words between are gone. Not the space before ".env", ":wq"
# or "..", nor around the dot of "git add . and commit".
_LOOSE_MARK = re.compile(
    r"[ \t]+(?=(?:[,;:!?…\u201d)]|\.\.\.|\.(?!\.))(?:$|[,.;:!?…\"'\u201d\u2019)\]]|\s))"
    r"(?!\.[ \t]+[a-z])"
)


def spoken_punctuation(text: str) -> str:
    """ "Hello comma how are you question mark" -> "Hello, how are you?", where the word is
    said as a command and not talked about (spoken_marks.py)."""

    return release(_write_marks(keep_mentions(text)))


def _write_marks(text: str, *, dots: str = "…") -> str:
    out: list[str] = []
    position = 0
    capitalise = False
    for match in _SPOKEN_MARK.finditer(text):
        before = text[position : match.start()]
        if capitalise:
            before = _capitalise_first(before)
        said = match.group(1).lower()
        mark = dots if said == "dot dot dot" else _MARKS[said]
        out.append(before)
        if mark in _OPENING:
            out.append(" " + mark)
        else:
            out.append(mark)
        position = match.end()
        capitalise = mark in ".?!"
        # Text after an opening mark joins it: "( see" -> "(see".
        rest = text[position:]
        if mark in _OPENING:
            position += len(rest) - len(rest.lstrip())
        elif rest[:1] not in ("", " ", "\n"):
            out.append(" ")
    tail = text[position:]
    out.append(_capitalise_first(tail) if capitalise else tail)
    return _LOOSE_MARK.sub("", re.sub(r"^\s+", "", "".join(out)))


def _capitalise_first(text: str) -> str:
    match = re.search(r"[A-Za-z]", text)
    if not match or text[: match.start()].strip(" \t\n\u201c("):
        return text
    return text[: match.start()] + text[match.start()].upper() + text[match.start() + 1 :]


# Hesitation sounds Whisper sometimes writes out. Case-sensitive on purpose: "ER" (the emergency
# room) stays, and hyphenated words such as "uh-huh" and "uh-oh" are answers, not fillers.
# "mm" is left alone because it is also millimetres.
_FILLER = re.compile(
    r"(?P<before>,[ \t]*)?"
    r"(?<![\w'’-])(?P<sound>[Uu]+[Mm]+|[Uu]+[Hh]+|[Uu]hm+|[Ee]rm+|[Ee]r|[Hh]m{2,}|HMM+)"
    r"(?![\w'’-])"
    r"(?P<after>[ \t]*(?:,|\.\.\.|…|-{1,2}|—))?"
)
_SENTENCE_START = re.compile(r"(?:^|[.!?][\"')\]]?\s+|\n\s*)$")
_CAPITAL = "\x00"


# What stands right before a word is asked of every filler, name and correction. Searching the
# text from its start for each took minutes for a meeting of hours, so each search begins where
# the earliest match could: ``pattern.search(text, from, end)`` still knows the text's real start.
def _spaces_back(text: str, end: int) -> int:
    """Where the white space before ``end`` begins."""

    while end and text[end - 1].isspace():
        end -= 1
    return end


def _words_back(text: str, end: int, words: int = 6) -> int:
    """Where the last ``words`` before ``end`` begin."""

    while words and end:
        end = _spaces_back(text, end)
        while end and not text[end - 1].isspace():
            end -= 1
        words -= 1
    return end


def _opens_sentence(text: str, end: int) -> bool:
    """Whether a sentence or a line starts at ``end``."""

    # A mark and a closing quote are the most that stand before the space.
    since = max(0, _spaces_back(text, end) - 2)
    return _SENTENCE_START.search(text, since, end) is not None


def _paused(text: str, end: int) -> bool:
    """Whether a comma is the last thing before ``end``."""

    return text.endswith(",", 0, _spaces_back(text, end))


def remove_fillers(text: str, language: str = "") -> str:
    """Drop um, uh, er and hmm with the commas around them; a sentence they began is
    capitalised again ("Um, so we can" -> "So we can"). ``language``: the one set, if any."""

    words = words_not_sounds(text, language)

    def drop(match: re.Match[str]) -> str:
        if match.group("sound").casefold() in words:
            return match.group(0)
        return _CAPITAL if _opens_sentence(text, match.start()) else " "

    value = _FILLER.sub(drop, text)
    value = re.sub(_CAPITAL + r"[\s,]*(\w)?", lambda m: (m.group(1) or "").upper(), value).replace(
        _CAPITAL, ""
    )
    value = re.sub(r"[ \t]{2,}", " ", value)
    value = _LOOSE_MARK.sub("", value)
    value = re.sub(r",([.!?])", r"\1", value)
    value = re.sub(r"(^|\n)[ \t]+", r"\1", value)
    # "Um." alone was only a hesitation: no stray full stop is left behind.
    if value != text and not re.search(r"\w", value):
        return ""
    return value.strip()


# The sounds that are never a word, for the Exact profile: not "er" (a suffix, a diagram), nor
# "hmm" (an answer), nor "5 um" (micrometres), nor one that is quoted or named.
_HESITATION = re.compile(
    r"(?P<before>,[ \t]*|(?<=[ \t])|^|(?<=\n))(?P<sound>[Uu]+[Mm]+|[Uu]+[Hh]+|[Uu]hm+|[Ee]rm+)"
    r"(?![\w'’/(=\[-]|\.\w)(?P<after>[ \t]*(?:,|\.\.\.|…))?[ \t]*"
)
_NOT_HESITATION = re.compile(
    r"(?:[\d\"'“‘`]|\b(?:the|a|an|words?|say|says|said|called|named|type|variable|every))[ \t]*$",
    re.IGNORECASE,
)
# "Open the, uh, second file": no clause ends here, so both commas were the hesitation's.
_MID_PHRASE = re.compile(
    r"\b(?:the|an?|my|your|our|their|its|to|of|in|on|at|for|from|with|by|and|or|but|is|are|was)$",
    re.IGNORECASE,
)


def remove_hesitations(text: str, language: str = "") -> str:
    """Drop "um" and "uh" and nothing else. remove_fillers with every doubt settled for keeping
    the word, and a pause that stood on both sides still marked by one comma."""

    words = words_not_sounds(text, language)

    def drop(match: re.Match[str]) -> str:
        if match.group("sound").casefold() in words:
            return match.group(0)
        start = match.start()
        since = _words_back(text, start, 2)
        paused = "," in match.group("before")
        if not paused and _NOT_HESITATION.search(text, since, start):
            return match.group(0)
        if _opens_sentence(text, start):
            return _CAPITAL
        clause = paused and match.group("after") and not _MID_PHRASE.search(text, since, start)
        return ", " if clause else " "

    value = _HESITATION.sub(drop, text)
    if value == text:
        return text
    value = re.sub(_CAPITAL + r"(\w)?", lambda m: (m.group(1) or "").upper(), value)
    value = re.sub(r"[ \t]{2,}", " ", _LOOSE_MARK.sub("", value))
    value = re.sub(r",[ \t]*([.!?])", r"\1", value).strip()
    return value if re.search(r"\w", value) else ""


# Verbal tics: "you know", "I mean", "like", a stray "yeah", and words said twice. Measured on
# 2,453 dictations against what Wispr Flow's cleanup wrote, then narrowed to where the word is
# certain to be a filler; see remove_verbal_tics.
_LIKE_KEEP_AFTER = frozenset(
    {
        *("feel", "feels", "felt", "feeling", "look", "looks", "looked", "looking", "seem"),
        *("seems", "seemed", "sound", "sounds", "sounded", "something", "anything", "nothing"),
        *("everything", "stuff", "things", "more", "less", "much", "i", "you", "we", "they"),
        *("he", "she", "would", "i'd", "you'd", "we'd", "they'd", "do", "don't", "didn't"),
        *("doesn't", "really", "also", "not", "'d", "to", "what's", "whats", "just", "me"),
    }
)
# "I mean" opens a sentence when a new one follows it: "I mean we could try", "I mean, it works".
# Without the comma "it", "you" and "that" may be what is meant ("I mean it", "I mean you").
_I_MEAN_OPENS = re.compile(
    r"(?:,\s*(?:it|you|that|this|there)\b(?!,)|,?\s*(?:I|we|they|he|she"
    r"|(?:I|we|they|he|she|it|you|that|there|let)['’]\w+)\b)(?!,)",
    re.IGNORECASE,
)
_LIKE_NUMBERS = frozenset(
    {
        *("one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten"),
        *("twenty", "thirty", "forty", "fifty", "hundred", "thousand", "half", "couple"),
    }
)
# Where a clause begins, and the words that join it to the one before.
_CLAUSE = r"(?:^|[.!?,;:\n]\s*)"
_JOINS = re.compile(_CLAUSE + r"(?:and|but|so|because|or)\s+$", re.IGNORECASE)
# "It was like": who or what it is said of. Of a person it may be what they said or thought.
_BE = re.compile(
    r"(?:\b(?P<person>I|we|you|they|he|she|who|everyone|everybody)"
    r"(?:\s+(?:was|were|am|is|are)|['’](?:s|re|m))|\b(?:was|were|is|are)|['’]s),?\s+$",
    re.IGNORECASE,
)
_VERY = r"(?:really|very|super|totally|completely|absolutely|extremely|incredibly|quite)"
# "It was like really slow", but not "it's like really good coffee", a comparison.
_LIKE_VERY = re.compile(
    rf"\s+{_VERY}\s+[\w'’-]+(?:\s*(?:[.,;:!?\n]|$)|\s+(?:to|and|but|for|in|on|at|when|because)\b)",
    re.IGNORECASE,
)
_LIKE_DOING = re.compile(r"\s+(?:thinking|wondering|trying|hoping|going to|gonna)\b", re.IGNORECASE)
_OF_A_PERSON = re.compile(rf",\s+(?:{_VERY}|so|an?|the|\w+ing)\b", re.IGNORECASE)
# "And like we could wait", "so like what do we do": a clause of its own. With a comma to come it
# may be "as": "and like we should have known, it failed".
_LIKE_CLAUSE = re.compile(
    r"\s+(?:(?:I|we|they|he|she|it)\s+(?:could|should|might|can|can['’]t|need to|have to)"
    r"\s+(?!have\b|see\b|tell\b|expect\b|imagine\b)|(?:what|why|how|when|where|who)\s+"
    r"(?:do|does|did|is|are|can|could|should|would)\s)[^.,;:!?\n]*(?:[.!?\n]|$)",
    re.IGNORECASE,
)
# "We need like a better cache", but not "what we need, like a cache", nor "like a week" (about).
_HAS = re.compile(
    _CLAUSE + r"(?:(?:and|but|so|because|or|then|maybe|I think)\s+)*(?:there(?:['’]s|\s+(?:is|was))"
    r"|(?:I|we|you|they|he|she|it)\s+(?:(?:just|really|also|only|still)\s+)?"
    r"(?:need|want|have|add)(?:s|ed)?|(?:I|we|you|they|he|she|it)\s+(?:has|had))\s+$",
    re.IGNORECASE,
)
_LIKE_A = re.compile(
    r",?\s+an?\s+(?!(?:second|minute|hour|day|week|month|quarter|year|dozen|hundred|thousand"
    r"|million|billion|couple|few|lot|bit|half|third)\b)",
    re.IGNORECASE,
)
# "Can we, like, move lunch": asked for or offered, and paused on both sides. "What we like" has
# no such word before it.
_LIKE_ASKED = re.compile(
    r"\b(?:can|could|shall|should|will|would|may|might|must|do|did|does)\s+"
    r"(?:I|we|you|they|he|she|it),\s*$",
    re.IGNORECASE,
)
# "Users can follow, like, and share a post": the verb, in a list of them.
_LIKE_LISTED = re.compile(r",\s+(?:[\w'’-]+,?\s+)?(?:and|or)\b", re.IGNORECASE)
_YOU_KNOW_KEEP_AFTER = frozenset(
    {"do", "did", "don't", "didn't", "if", "would", "as", "could", "let", "lets", "let's"}
)
_AND_YOU_KNOW = re.compile(_CLAUSE + r"(?:and|but)\s+$", re.IGNORECASE)
_KNOWN = re.compile(r"\bknows?\b[^.!?\n]*$", re.IGNORECASE)  # "I know, and you know, that ..."
_YOU_KNOW_ASKS = re.compile(r",?\s+(?:right|don['’]t you|do you|and|or)\b", re.IGNORECASE)
# "It was you know the best", but not "all that matters is you know the risks".
_IT_IS = re.compile(
    _CLAUSE + r"(?:(?:and|but|so|because)\s+)?(?:it|this|that|he|she|they)"
    r"(?:\s+(?:was|were|is|are)|['’](?:s|re))\s+$",
    re.IGNORECASE,
)
_YOU_KNOW_THEN = re.compile(rf"\s+(?:the|an?|just|not|so|{_VERY})\b", re.IGNORECASE)
# "It's hard you know": nobody means "it's hard that you know", as with "good" or "funny".
_HARD = one_of(
    "hard difficult tricky tough easy slow fast expensive cheap complicated long big small boring"
    " busy tired late broken messy noisy"
)
_ENDS_HERE = re.compile(r"\s*(?:[.!]|\n|$)")
# "She said yeah", "no, yeah, I agree": the answer.
_YEAH_KEEP_AFTER = one_of(
    "say says said saying like goes went answer answered no nope nah yes yep oh hell a"
)
# "When I say urgent, I mean before noon": "I mean" defines the word, it is no tic or correction.
_I_MEAN_DEFINES = re.compile(
    r"\b(?:when|whenever|if)\s+(?:I|we)\s+(?:say|said|write|wrote|talk about)\b[^.!?\n]*$",
    re.IGNORECASE,
)
_TIC = re.compile(
    r"(?P<before>,[ \t]*)?(?<![\w'’-])"
    r"(?P<tic>[Yy]ou know|I mean|[Ll]ike|[Yy]eah)"
    r"(?![\w'’-])(?P<after>[ \t]*,)?"
)
_WORD_AFTER = re.compile(r"[^\w'’]*([\w'’]+)")


def _word_before(text: str, end: int) -> str:
    """The last word before ``end``, whatever marks follow it."""

    def in_word(letter: str) -> bool:
        return letter.isalnum() or letter in "_'’"

    while end and not in_word(text[end - 1]):
        end -= 1
    start = end
    while start and in_word(text[start - 1]):
        start -= 1
    return text[start:end]


def _like_goes(text: str, match: re.Match[str], previous: str, following: str) -> bool:
    """Whether this "like" is plainly a filler: between pauses, or in one of a few patterns."""

    at, end = match.start("tic"), match.end("tic")
    since = _words_back(text, at)
    start = _opens_sentence(text, at)
    joins = _JOINS.search(text, since, at) is not None
    said_of = _BE.search(text, since, at)
    person = said_of is not None and said_of.group("person") is not None
    paused = _paused(text, at)
    if match.group("after") and (start or joins or paused):
        if following[:1].isdigit() or following.casefold() in _LIKE_NUMBERS:
            return False  # about: "like, ten minutes"
        if following[:1].isupper() and following != "I":
            return False  # an example: "a model, like, VLM"
        if person:
            return _OF_A_PERSON.match(text, end) is not None
        if _LIKE_ASKED.search(text, since, at):
            return True
        listed = said_of is None and _LIKE_LISTED.match(text, end) is not None
        plural = len(previous) > 3 and previous.endswith("s") and not previous.endswith("ss")
        return not (listed or plural or previous in _LIKE_KEEP_AFTER)
    if paused:
        return False
    return bool(
        (said_of and (_LIKE_DOING if person else _LIKE_VERY).match(text, end))
        or (joins and _LIKE_CLAUSE.match(text, end))
        or (_LIKE_A.match(text, end) and _HAS.search(text, last_mark(text, at), at))
    )


def _you_know_goes(text: str, match: re.Match[str], previous: str) -> bool:
    """Whether this "you know" is plainly a filler, and not what somebody knows."""

    at, end = match.start("tic"), match.end("tic")
    if previous in _YOU_KNOW_KEEP_AFTER or previous in ("know", "knows"):
        return False
    paused = _paused(text, at)
    since = _words_back(text, at)
    known = _KNOWN.search(text, last_mark(text, at), at) is not None
    if match.group("after"):
        opens = _opens_sentence(text, at) or _AND_YOU_KNOW.search(text, since, at)
        if paused or (opens and not known):
            return not _YOU_KNOW_ASKS.match(text, match.end())
    if known:
        return False
    if paused:
        return _ENDS_HERE.match(text, end) is not None
    if previous in _HARD:
        return match.group("after") is not None or _ENDS_HERE.match(text, end) is not None
    return bool(_IT_IS.search(text, since, at) and _YOU_KNOW_THEN.match(text, end))


def _yeah_goes(text: str, match: re.Match[str], previous: str) -> bool:
    """Whether this "yeah" is only said along the way, and not the answer."""

    if previous in _YEAH_KEEP_AFTER:
        return False
    at = match.start("tic")
    ends = _ENDS_HERE.match(text, match.end()) is not None
    if _paused(text, at):
        return match.group("after") is not None or ends
    joins = _JOINS.search(text, _words_back(text, at), at) is not None
    return joins or (previous == "so" and (match.group("after") is not None or ends))


def remove_verbal_tics(text: str) -> str:
    """Drop "you know", "I mean", "like" and a stray "yeah" used as filler, and words said twice.

    A filler left in looks untidy; a word erased changes the message and nobody notices. So each
    goes only where it is plainly a filler: between pauses ("it was, like, hard"), opening a
    sentence before one, or in a few patterns that mean nothing else ("it was like really slow",
    "and like we could wait", "it was you know the best"). Everywhere else it may compare ("someone
    like you"), or be the verb ("let me know what you know"), and stays. "I mean" goes only where
    it opens a sentence, as it may correct what was said before it ("tabs, no, I mean spaces").
    """

    def drop(match: re.Match[str]) -> str:
        tic = match.group("tic").casefold()
        before = match.start()
        start = _opens_sentence(text, before)
        previous = "" if start else _word_before(text, before).casefold()
        if tic == "like":
            word_after = _WORD_AFTER.match(text, match.end("tic"))
            goes = _like_goes(text, match, previous, word_after.group(1) if word_after else "")
        elif tic == "you know":
            goes = _you_know_goes(text, match, previous)
        elif tic == "i mean":
            opens = _I_MEAN_OPENS.match(text, match.end("tic"))
            alone = match.group("after") and _spaces_back(text, before) == 0
            goes = start and bool(opens or alone)
        else:
            goes = not start and _yeah_goes(text, match, previous)
        if not goes:
            return match.group(0)
        if start:
            return _CAPITAL
        if tic != "yeah" and _JOINS.search(text, _words_back(text, before), before):
            return " "  # "but like, why" -> "but why"
        # "it's hard you know, but" -> "it's hard, but": the comma after it ended a clause.
        paused = _paused(text, match.start("tic"))
        return ", " if match.group("after") and not paused else " "

    value = _TIC.sub(drop, text)
    value = said_twice.once(value)
    value = re.sub(_CAPITAL + r"[\s,]*(\w)?", lambda m: (m.group(1) or "").upper(), value)
    value = value.replace(_CAPITAL, "")
    value = re.sub(r"[ \t]{2,}", " ", value)
    value = _LOOSE_MARK.sub("", value)
    value = re.sub(r",([.!?])", r"\1", value)
    value = re.sub(r",{2,}", ",", value)
    value = re.sub(r"(^|\n)[ \t]+", r"\1", value)
    return value.strip()


# Whisper was trained on subtitled video, and on silence or noise it sometimes "hears" the
# credits. Nobody dictates these, so they are dropped wherever they appear as a whole segment.
_NEVER_SPOKEN = re.compile(
    r"(?:thanks?(?: you)?(?: so much| very much)? for watching(?: and listening)?"
    r"|(?:please |don'?t forget to )?(?:like (?:and|&) )?subscribe(?: to (?:my|the|our) channel)?"
    r"|(?:subtitles?|captions?|transcription|translation)s? (?:by|created by|provided by|from) .*"
    # Amara.org's credit line, as Whisper writes it in several languages ("Subtitles by the
    # Amara.org community", "Sottotitoli creati dalla comunità Amara.org"). A sentence that
    # only mentions the site is ordinary speech, so it must also read as credits.
    r"|.*\b(?:subtit\w*|untertitel\w*|sottotitol\w*|sous titres?|legendas?|comunit\w*"
    r"|communaut\w*|comunidad\w*|community)\b.*\bamara\.org(?: community)?"
    r"|(?:i'?ll )?see you (?:in the next video|next video)"
    r"|blank audio|silence|no speech|inaudible)",
)
# Short words Whisper also produces from silence; dropped only when it doubted there was speech.
_QUIET_PHRASES = frozenset(
    {"you", "thank you", "thank you very much", "thanks", "bye", "bye bye", "so", "okay", "oh"}
)
# A sound written as a tag: [Music], (laughs), *sigh*, ♪♪.
_SOUND_TAG = re.compile(r"^\s*(?:[\[(*][^\])*]{0,40}[\])*]\s*)+$|^[\s♪♫]+$")


def is_hallucination(
    text: str, *, no_speech_prob: float = 0.0, avg_logprob: float = 0.0, retry: bool = False
) -> bool:
    """True for a segment Whisper made up rather than heard."""

    if _SOUND_TAG.match(text):
        return True
    words = re.sub(r"[^\w\s'.&]", " ", text.lower()).replace("_", " ")
    words = re.sub(r"\s+", " ", words).strip(" .")
    if not re.search(r"\w", words):
        return True  # only punctuation
    if _NEVER_SPOKEN.fullmatch(words):
        return True
    # A retry of audio previously recognized as silence needs more than "Thank you."
    doubtful = retry or no_speech_prob >= 0.4 or avg_logprob < -1.0
    if doubtful and words in _QUIET_PHRASES:
        return True
    # Credits in a language not listed above: dropped only when Whisper doubted the speech.
    if doubtful and re.search(r"\bamara\.org\b", words):
        return True
    # Whisper's own test for a segment with no speech in it.
    return no_speech_prob > 0.6 and avg_logprob < -1.0


def collapse_repeats(texts: list[str], *, limit: int = 2) -> list[int]:
    """Indexes to keep when Whisper loops: a line repeated more than ``limit`` times in a row
    is kept once; shorter runs ("No. No.") stay as they are."""

    keep: list[int] = []
    start = 0
    for end in range(1, len(texts) + 1):
        if end < len(texts) and texts[end].strip().lower() == texts[start].strip().lower():
            continue
        run = range(start, end)
        keep.extend(run if len(run) <= limit else [start])
        start = end
    return keep


# Backtracking: the speaker takes back what they just said.
_SCRATCH = re.compile(
    r"\bscratch that\b(?! itch)[.!,।]?"
    # "There's a stale lock file. Delete that." is for the agent. Said alone it is for Talkies.
    r"|^\s*delete that[.!]*\s*$"
    # "Never mind" as a sentence of its own after another, or as the last words. "Never mind the
    # styling" and "if it's missing, never mind, just create it" are instructions.
    r"|(?:(?<=[.!?।॥] )|(?<=[।॥])|(?<=\n))never ?mind[.!।](?=\s)"
    r"|(?:^|(?<=[.!?,।॥] )|(?<=[।॥])|(?<=\n))never ?mind[.!।…]*\s*$",
    re.IGNORECASE,
)
# "If they time out, never mind."
_CONDITION = re.compile(
    r"\b(?:if|when|whenever|unless|where|in case)\b[^.!?।॥\n]*,\s*$", re.IGNORECASE
)
_ENDS = ".!?।॥"
# A danda ends a Hindi sentence, a space after it or not.
_BOUNDARY = re.compile(r"[.!?]\s+|[।॥]\s*|\n")
# "Do not forget that", "don't cancel that": an instruction, not a retraction.
_NEGATED = re.compile(
    r"\b(?:not|never|don['’]?t|doesn['’]?t|didn['’]?t|won['’]?t|can['’]?t|cannot"
    r"|shouldn['’]?t|mustn['’]?t)\s+$",
    re.IGNORECASE,
)
# "Can you scratch that item off the list", "scratch that line from the doc": "scratch" the verb
# with "that ..." as its object. Only checked when words run straight on after "scratch that"
# ("Meet at noon scratch that meet at one" is still a retraction).
_SCRATCH_VERB_BEFORE = re.compile(
    r"\b(?:can|could|would|will|should|must|might|may|please|let['’]?s|to|you|I|we|they"
    r"|he|she|\w+['’]ll)\s+$",
    re.IGNORECASE,
)
_SCRATCH_OBJECT_AFTER = re.compile(r"(?:\s+[\w'’-]+){0,2}\s+(?:off|from)\b", re.IGNORECASE)
# What says that a correction follows, alone or in a row ("no wait", "sorry, I mean").
_CORRECTS = r"(?:no|actually|sorry|i mean|or rather|make (?:that|it)|wait)"
_MARKER = re.compile(
    rf"(?P<pause>,)?\s+(?P<marks>{_CORRECTS}(?:,?\s+{_CORRECTS})*)(?P<after>[,:])?\s+",
    re.IGNORECASE,
)
# These take something back. "Actually", "wait" and "make it" also begin new words: "port 3000,
# wait 10 seconds", "to 14, make it 16 on mobile".
_TAKES_BACK = re.compile(r"\b(?:no|sorry|i mean|or rather)\b", re.IGNORECASE)
# "It isn't Tuesday, no, Wednesday", "5 instead of 3, actually 4": the second in the place of the
# first would say the opposite. Not "why don't we meet Tuesday".
_DENIED = re.compile(
    r"\b(?:not|never|no(?!,)|nor|without|cannot|instead of|rather than"
    r"|\w+n['’]t(?!\s+(?:we|you|I)\b))\b[^.!?।॥\n]*$",
    re.IGNORECASE,
)
_NUMBER_WORDS = (
    r"zero|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen"
    r"|fifteen|sixteen|seventeen|eighteen|nineteen|twenty|thirty|forty|fifty|sixty|seventy"
    r"|eighty|ninety|hundred|thousand|half"
)
_KINDS = {
    "number": re.compile(
        r"[$€£]?\d[\d,.:]*(?:\s?(?:am|pm|%|k))?$|(?:" + _NUMBER_WORDS + r")$",
        re.IGNORECASE,
    ),
    "day": re.compile(
        r"(?:mon|tues|wednes|thurs|fri|satur|sun)day$|today$|tomorrow$|tonight$|yesterday$",
        re.IGNORECASE,
    ),
    "month": re.compile(
        r"(?:january|february|march|april|may|june|july|august|september|october|november"
        r"|december)$",
        re.IGNORECASE,
    ),
    "time": re.compile(r"(?:noon|midnight|morning|afternoon|evening|lunch)$", re.IGNORECASE),
}


def _kind(word: str) -> str | None:
    bare = word.strip(".,!?;:\"'()")
    for kind, pattern in _KINDS.items():
        if pattern.match(bare):
            return kind
    # A name: capitalised, and not "I" or a sentence's first word (checked by the caller).
    if re.fullmatch(r"[A-Z][a-z]+(?:[-'][A-Za-z]+)?", bare) and bare != "I":
        return "name"
    return None


# The words restated, up to a pause: "1.5" and "3 p.m. on Tuesday" are whole.
_RESTATED = re.compile(r"(?:[^.,!?;।॥\n]|[.,](?=\w)|(?<=[ap]\.m)\.(?=\s+[a-z]))+", re.IGNORECASE)
# Punctuation said aloud ends them as well; it isn't written as such yet.
_SAID_MARK = re.compile(
    r"\s+(?:comma|period|full stop|question mark|exclamation (?:mark|point)"
    r"|new (?:line|paragraph))\b",
    re.IGNORECASE,
)
_CLOCK = re.compile(r"\d\s?[ap]\.?m\b", re.IGNORECASE)
_WHEN = re.compile(
    r"(?:at|on|in|the|around|next|this|week|night|[ap]\.?m|o['’]clock|\d+(?:st|nd|rd|th))$",
    re.IGNORECASE,
)
_MORE = (
    r"(?:(?:at|on|in|for|to|from|with|by|before|after|and|or) "
    r"(?:(?:the|an?|my|our|your|their) )?\S+)"
)
_THINGS = (
    r"(?:(?!(?:is|was|has|does|works|fails|passes|needs)\b)[a-z]\w*s|people|percent|px|[kmg]b)"
)
_GOES_ON = re.compile(_MORE, re.IGNORECASE)
_THINGS_GO_ON = re.compile(rf"{_THINGS}(?: {_MORE})?|{_MORE}", re.IGNORECASE)
# After a pause the sentence goes on: "at 2, actually 3, and bring the slides".
_THEN = re.compile(r"[^,]|$|,\s+(?:and|then|so|please|(?:on\s+)?\w+day)\b", re.IGNORECASE)
# Before the number that "make it" changes: "padding to 8", not "column 2".
_AMOUNT = re.compile(
    r"\b(?:to|at|for|by|of|is|from|every|need|want|get|make (?:it|that))\s+$", re.IGNORECASE
)


def _alike(old: str, new: str) -> bool:
    """Whether a word is said again, or another of its kind ("2 p.m." and "3 a.m.")."""

    def bare(word: str) -> str:
        word = word.strip(".,!?;:\"'()").casefold().replace(".", "")
        return re.sub(r"^[ap]m$", "pm", re.sub(r"\d+(?:st|nd|rd|th)?", "0", word))

    return bare(old) == bare(new) or (_kind(old) is not None and _kind(old) == _kind(new))


def _goes_on(more: list[str], kind: str, *, clock: bool, takes_back: bool) -> bool:
    """Whether the words after the restated one belong to it ("Wednesday at noon"). In "actually
    Monday is better" they make a sentence of their own, and nothing is corrected."""

    if not more or more in (["instead"], ["please"]) or all(_kind(word) == kind for word in more):
        return True
    if (clock or kind not in {"number", "name"}) and all(
        _WHEN.match(word) or _kind(word) not in {None, "name"} for word in more
    ):
        return True
    goes_on = _THINGS_GO_ON if kind == "number" else _GOES_ON
    return takes_back and goes_on.fullmatch(" ".join(more)) is not None


def _scratch(value: str) -> str:
    position = 0
    while match := _SCRATCH.search(value, position):
        start = match.start()
        since = _words_back(value, start, 2)
        never_mind = match.group(0).casefold().startswith("never")
        if _NEGATED.search(value, since, start) or (
            never_mind and _CONDITION.search(value, last_mark(value, start, _ENDS), start)
        ):
            position = match.end()
            continue
        if (
            match.group(0)[-1:].isalpha()
            and re.match(r"\s+[\w'’]", value[match.end() :])
            and (
                _SCRATCH_VERB_BEFORE.search(value, since, start)
                or _SCRATCH_OBJECT_AFTER.match(value, match.end())
            )
        ):
            position = match.end()
            continue
        before = value[: match.start()].rstrip(" ,")
        after = value[match.end() :].lstrip(" ,")
        if before and before[-1] in ".!?।॥\n":
            # "Meet at noon. Scratch that." takes back the whole previous sentence.
            before = before[:-1].rstrip()
        kept = before[: _last_boundary(before)]
        if kept and kept[-1] not in " \n":
            kept += " "
        if after and (not kept.strip() or kept.rstrip()[-1:] in ".!?।॥" or kept.endswith("\n")):
            after = after[0].upper() + after[1:]
        value = (kept + after).strip() if kept.strip() else after
        # On from the seam, and a few words before it: more was said the same way across it.
        position = _words_back(value, min(len(kept.lstrip()), len(value)), 8)
    return value


def _last_boundary(text: str) -> int:
    """Where the last sentence of ``text`` begins."""

    at = len(text)
    while at:
        at = last_mark(text, at, _ENDS)
        ends = [boundary.end() for boundary in _BOUNDARY.finditer(text, at)]
        if ends:
            return ends[-1]
    return 0


# "Move lunch to one? Actually no, let's say one thirty.": the correction is a sentence of its own.
# Said with both "no" and "actually" or "wait", and "let's say" or "make it", up to its end.
_NO_LETS_SAY = re.compile(
    r"(?P<end>[.?!]|,)\s+(?P<marks>(?:oh,?\s+)?(?:(?:actually|wait),?\s+no|no,?\s+(?:actually|wait))[,.]?"
    r"\s+(?:let['’]?s\s+(?:say|make\s+(?:it|that))|make\s+(?:it|that)))\s+"
    r"(?P<new>(?:[^.,!?;।॥\n]|[.,](?=\w))+)(?P<stop>[.!?]+(?=\s|$)|$)",
    re.IGNORECASE,
)


# A correction is of one of the last four words, judged by the two before it. What was said before
# them stays in one piece: splitting a whole meeting for each correction took seconds.
_LOOKED_AT = 8


def _correct_after(value: str, taken: list[tuple[str, str, str]] | None = None) -> str:
    """ "Can we move lunch to one? Actually no, let's say one thirty." -> "Can we move lunch to
    one thirty?": only the last word before it, and only for another of its kind."""

    position = 0
    while match := _NO_LETS_SAY.search(value, position):
        position = match.end()
        before, new_words = value[: match.start()], match.group("new").split()
        old_words = before.rsplit(" ", _LOOKED_AT)
        kind = _kind(old_words[-1])
        clock = _CLOCK.search(match.group("new")) is not None
        if (
            kind in {None, "name"}
            or not new_words
            or len(new_words) > 4
            or _kind(new_words[0]) != kind
            or not _goes_on(new_words[1:], str(kind), clock=clock, takes_back=False)
            or _part_of_longer(old_words[:-1], str(kind), new_words)
            or _DENIED.search(before, last_mark(before, len(before), _ENDS))
        ):
            continue
        end = match.group("end") if match.group("end") != "," else match.group("stop")
        new = " ".join(new_words)
        if taken is not None:
            taken.append((old_words[-1], match.group("marks"), new))
        kept = " ".join([*old_words[:-1], new]) + end
        value = kept + value[match.end() :]
        position = len(kept)
    return value


def _correct(value: str, taken: list[tuple[str, str, str]] | None = None) -> str:
    """ "at 2, actually 3" -> "at 3": the restated words replace the ones they correct. Only when
    that is certain: the reader understands a correction left in, and can't see one made wrongly."""

    position = 0
    while match := _MARKER.search(value, position):
        position = match.end() - 1
        before = value[: match.start()]
        tail = value[match.end() :]
        marks = " ".join(match.group("marks").replace(",", " ").casefold().split())
        # "The budget is 5. Actually 3 people are coming.": a marker that starts a new
        # sentence begins new words, it doesn't correct the finished sentence.
        if before.rstrip()[-1:] in ".!?" and match.group("marks")[:1].isupper():
            continue
        if before.rstrip()[-1:] in "।॥":  # after a Hindi sentence: new words, as above
            continue
        # "When I say five, I mean five sharp": a definition, not a correction.
        if "mean" in marks and _I_MEAN_DEFINES.search(before, last_mark(before, len(before))):
            continue
        if marks.startswith(("no", "make", "i mean")) and not match.group("pause"):
            continue  # "there are no 3", "these 2 make it 5", "by noon I mean midday"
        if marks.endswith("wait") and not match.group("after"):
            continue
        if _DENIED.search(before, last_mark(before, len(before), _ENDS)):
            continue
        restated = _RESTATED.match(tail)
        if not restated:
            continue
        mark = _SAID_MARK.search(tail, 0, restated.end())
        end = mark.start() if mark else restated.end()
        new_words = tail[:end].split()
        if not new_words or len(new_words) > 4:
            continue
        kind = _kind(new_words[0])
        if not kind:
            continue
        rest = tail[end:]
        takes_back = _TAKES_BACK.search(marks) is not None
        if kind == "name" and (
            # "On Chrome, no Firefox", "I gave it to Priya, sorry Tom", "in Settings, make it Dark"
            (marks.endswith(("no", "sorry")) and not match.group("after"))
            or marks.endswith("make it")
        ):
            continue
        # "Ask Priya, actually Tom, can you?", "3000, actually 3001, if it is free"
        if (not takes_back or (kind == "name" and "sorry" in marks)) and not _THEN.match(rest):
            continue
        clock = _CLOCK.search(tail[:end]) is not None
        old_words = before.rsplit(" ", _LOOKED_AT)
        # The corrected word is among the last few before the marker, of the same kind.
        for back in range(1, min(4, len(old_words)) + 1):
            index = len(old_words) - back
            word = old_words[index]
            # Never reach back past a full stop into an earlier sentence ("p.m. on" is fine).
            if back > 1 and word[-1:] in ".!?" and old_words[index + 1][:1].isupper():
                break
            if back > 1 and word[-1:] in "।॥":
                break
            first_of_sentence = index == 0 or old_words[index - 1][-1:] in ".!?"
            if _kind(word) != kind or (kind == "name" and first_of_sentence):
                continue
            if _part_of_longer(old_words[:index], kind, new_words):
                continue
            # What stood between them would be lost, unless it is said again.
            between = old_words[index + 1 :]
            again = new_words[1:back]
            if len(again) < len(between) or not all(map(_alike, between, again)):
                continue
            if not _goes_on(new_words[back:], kind, clock=clock, takes_back=takes_back):
                continue
            kept = " ".join(old_words[:index])
            amount = between or takes_back or not marks.endswith(("make it", "make that"))
            if kind == "number" and not amount and not _AMOUNT.search(kept + " "):
                continue
            if taken is not None:
                old = " ".join(old_words[index:])
                taken.append((old, match.group("marks"), " ".join(new_words)))
            value = (kept + " " if kept else "") + " ".join(new_words) + rest
            position = len(kept)
            break
    return value


def _part_of_longer(before: list[str], kind: str, new_words: list[str]) -> bool:
    """Whether the word after these is only the end of a number or a name: "twenty five", "a
    hundred", "Google Drive"."""

    if not before or before[-1][-1:] in ".,!?;:":
        return False
    if kind == "number" and before[-1].casefold() in {"a", "point", "minus"}:
        return True
    if kind == "name" and (len(before) == 1 or before[-2][-1:] in ".!?") and len(new_words) == 1:
        return False  # "Ask John": the capital is the sentence's
    return kind in {"number", "name"} and _kind(before[-1]) == kind


def apply_backtrack(text: str, taken: list[tuple[str, str, str]] | None = None) -> str:
    """Take back what the speaker retracted: "scratch that", "never mind", and restated
    corrections ("Tuesday, no, Wednesday"). Each of the last is added to ``taken`` as (what was
    said first, the words that took it back, what was said instead)."""

    return _correct(_correct_after(_scratch(text), taken), taken).strip()


# Said at the very end of a dictation: paste, then press Return (Wispr Flow's "press enter").
# "Send it" is left out on purpose: "review the doc and send it" is ordinary dictation.
_SUBMIT = re.compile(
    r"(?:^|[\s,.;:!?…]+)(?:press|hit|and press|then press) (?:enter|return)[\s.!,]*$",
    re.IGNORECASE,
)


# "Please do not press enter", "it closes when I press enter", "the words press enter": about
# the key, said straight on. A send nobody asked for is worse than one said again.
_ABOUT_RETURN = re.compile(
    r"(?:\b(?:not|never|to|dont|didnt|doesnt|wont|cant|shouldnt|cannot|i|you|we|they|he|she|it"
    r"|who|someone|somebody|users?|people|can|could|should|must|may|might|will|would|when|if|after"
    r"|before|or|by|the|a|an|words?|say|says|said|saying|type|types|phrase|command|called|named"
    r"|labelled|labeled|reads|literal|literally|always|only)|n['’]t|['’](?:ll|d|ve))$",
    re.IGNORECASE,
)


# "Add a test for press enter", "submit on press enter": about the key too. After "and press" or
# "then press" these may be anything ("turn it on and press enter").
_ABOUT_RETURN_HERE = re.compile(
    r"\b(?:for|on|with|handles?|binds?)$|(?:^|[.!?] )test$", re.IGNORECASE
)


def take_submit_command(text: str) -> tuple[str, bool]:
    """The text without a closing "press enter", and whether it was there."""

    match = _SUBMIT.search(text)
    if not match:
        return text, False
    kept = text[: match.start()]
    said_straight_on = not re.match(r"[\s,.;:!?…]*", match.group(0)).group(0).strip()
    if said_straight_on:
        bare = not re.match(r"\s*(?:and|then)\b", match.group(0), re.IGNORECASE)
        if _ABOUT_RETURN.search(kept) or (bare and _ABOUT_RETURN_HERE.search(kept)):
            return text, False
    # Keep the sentence's own full stop: "Thanks. Press enter." -> "Thanks."
    trailing = match.group(0)
    lead = re.match(r"[\s,;:]*([.!?…])?", trailing)
    if lead and lead.group(1):
        kept += lead.group(1)
    return kept.rstrip(" ,;:"), True


# ---- spoken lists ----------------------------------------------------------------------------

_LIST_ORDINALS = [
    "first",
    "second",
    "third",
    "fourth",
    "fifth",
    "sixth",
    "seventh",
    "eighth",
    "ninth",
]
_LIST_COUNTS = ["one", "two", "three", "four", "five", "six", "seven", "eight", "nine"]
# Words around an ordinal that make it ordinary prose: "at first", "first of all", "a second",
# "second thoughts", "the first time".
_LIST_NOT_BEFORE = {
    "at",
    "the",
    "a",
    "an",
    "my",
    "your",
    "his",
    "her",
    "our",
    "their",
    "its",
    "this",
    "that",
    "one",
    "per",
    "every",
    "just",
    "came",
    "come",
    "comes",
    "finished",
    "was",
    "is",
    "be",
    "in",
    "for",
}
_LIST_NOT_AFTER = {
    "of",
    "time",
    "times",
    "thing",
    "things",
    "place",
    "half",
    "hand",
    "class",
    "floor",
    "quarter",
    "glance",
    "sight",
    "aid",
    "name",
    "draft",
    "thought",
    "thoughts",
    "guess",
    "chance",
    "opinion",
    "and",
    "or",
    "to",
    "one",
    "ones",
    "person",
    "date",
    "round",
    "line",
    "week",
    "day",
    "year",
    "month",
    "grade",
    "language",
    "base",
    "lady",
    "rate",
    "hand,",
    "nature",
    "string",
    "wind",
    "order",
    "edition",
    "look",
    "impression",
    "choice",
    "priority",
    "option",
    "step",
    "part",
    "item",
    "point",
    "attempt",
    "try",
}
_LIST_BOUNDARY = re.compile(r"(?:^|[.:;!?]\s+|,\s+(?:and\s+)?)$", re.IGNORECASE)
_LIST_WORD = re.compile(r"[A-Za-z']+")
_OF_ALL = re.compile(r"\s*of\s+all", re.IGNORECASE)
_LIST_SENTENCE_END = re.compile(r"[.!?](?=\s|$)")


def _markers(text: str) -> list[tuple[int, int, bool]] | None:
    """(start, end, strong) of each marker of the first spoken list in ``text``, in order.

    A list counts with two or more items when every marker follows punctuation ("First, milk.
    Second, eggs."), and with three or more when some don't ("first we update the docs second
    we email the customers and third we publish"), so "I came first and she came second" stays.
    """

    families = [
        [
            rf"(?:{word}|{word}ly)" if word in ("first", "second", "third") else word
            for word in _LIST_ORDINALS
        ],
        [rf"number\s+{word}" for word in _LIST_COUNTS],
        [rf"{word}(?=,)" for word in _LIST_COUNTS],
    ]
    best = None
    for family, patterns in enumerate(families):
        found: list[tuple[int, int, bool]] = []
        position = 0
        for index, pattern in enumerate(patterns):
            last = index >= 2 and family == 0
            alternatives = rf"(?:{pattern}|finally|lastly)" if last else pattern
            match = None
            for candidate in re.finditer(
                rf"(?<![\w'])(?:{alternatives})(?![\w'])", text[position:], re.IGNORECASE
            ):
                start, end = position + candidate.start(), position + candidate.end()
                before = _LIST_WORD.findall(text, _words_back(text, start, 1), start)
                after = _LIST_WORD.search(text, end)
                since = _words_back(text, start, 3)
                strong = _LIST_BOUNDARY.search(text, since, start) is not None
                if family == 2 and not strong:
                    continue
                if not after:
                    continue
                # "Number one" and "One," are explicit; only bare ordinals need these guards.
                if family == 0 and not strong and before and before[-1].lower() in _LIST_NOT_BEFORE:
                    continue
                # "First, to grow revenue": a comma after it marks an item, whatever follows.
                listed = text.startswith(",", end) or text[start:end].lower() in (
                    "finally",
                    "lastly",
                )
                if family == 0 and not listed and after.group().lower() in _LIST_NOT_AFTER:
                    continue
                if family == 0 and index == 0 and _OF_ALL.match(text, end):
                    continue
                match = (start, end, strong)
                break
            if match is None:
                break
            found.append(match)
            position = match[1]
            if re.fullmatch(r"finally|lastly", text[match[0] : match[1]], re.IGNORECASE):
                break
        counts = len(found) >= 2 and (all(strong for *_, strong in found) or len(found) >= 3)
        # "Number one" is said for a list only; "first" and "finally" in any account of things.
        if family == 0 and counts:
            counts = _is_list(text, found)
        if counts and (best is None or found[0][0] < best[0][0]):
            best = found
    return best


# "There are two reasons", "a few things", "the steps are": said before a list, not in passing.
_ANNOUNCES = re.compile(
    r"\b(?:two|three|four|five|six|seven|eight|nine|ten|few|several|some|following|these|\d)\s+"
    r"(?:[\w'’-]+\s+){0,2}[\w'’-]+s\b"
    r"|\bhere(?:['’]s| is| are)\b"
    r"|\b(?:list|steps|reasons|things|options|points|items|tasks|goals|agenda|plan|order|to-?dos?"
    r"|questions|changes|issues|priorities|requirements|ways|follows)\b[^.!?]{0,20}$|:\s*$",
    re.IGNORECASE,
)
_ITEM_WORDS = 15  # an item of a list that nothing else gives away is short, and one sentence
_ANNOUNCED_ITEM_WORDS = 60


def _is_list(text: str, markers: list[tuple[int, int, bool]]) -> bool:
    """Whether "first ... second ..." are the items of a list, and not an account that happens to
    count: said close together, announced as one, or counted on to a third."""

    spans = [(start, end) for start, end, _strong in markers]
    counted = [text[start:end].casefold() not in ("finally", "lastly") for start, end in spans]
    on_to_a_third = sum(counted) >= 3 and all(strong for *_, strong in markers)
    before = _LIST_SENTENCE_END.split(text[: spans[0][0]].strip())
    # The sentence the first item is in, or the whole one just before it.
    said_before = next((part for part in reversed(before) if part.strip()), "")
    announced = on_to_a_third or _ANNOUNCES.search(said_before.strip()) is not None
    for (_, end), (start, _) in zip(spans, spans[1:], strict=False):
        item = text[end:start]
        sentences = len(_LIST_SENTENCE_END.findall(item))
        words = len(item.split())
        if words > (_ANNOUNCED_ITEM_WORDS if announced else _ITEM_WORDS):
            return False
        if not announced and sentences > 1:
            return False
    return True


def _item(text: str) -> str:
    text = text.strip().lstrip(",:;").strip()
    text = re.sub(r"(?:,?\s+(?:and|then))?[\s,;.]*$", "", text, flags=re.IGNORECASE)
    return text[:1].upper() + text[1:]


def format_lists(text: str) -> str:
    """Spoken lists as lists: "Second, eggs" numbered, "bullet point ..." bulleted.

    Words before the list become its heading, ending in a colon. The last item ends with its
    sentence; what follows becomes a paragraph after the list (and may hold another list).
    """

    bullets = bullet_points(text)
    # One "next bullet" inside a sentence is talk about bullets ("say next bullet between each
    # one"); a single bullet is a list only where a sentence or line starts.
    if len(bullets) == 1 and not _SENTENCE_START.search(text[: bullets[0].start()]):
        bullets = []
    numbered = _markers(text)
    if bullets and (numbered is None or bullets[0].start() < numbered[0][0]):
        spans = [(match.start(), match.end()) for match in bullets]
        prefix = "- "
    elif numbered:
        spans = [(start, end) for start, end, _strong in numbered]
        prefix = None
    else:
        return text
    pieces = [text[end : spans[index + 1][0]] for index, (_start, end) in enumerate(spans[:-1])]
    tail = text[spans[-1][1] :]
    stop = _LIST_SENTENCE_END.search(tail)
    rest = tail[stop.end() :].strip() if stop else ""
    pieces.append(tail[: stop.end()] if stop else tail)
    items = [_item(piece) for piece in pieces]
    if any(not item for item in items):
        return text
    intro = re.sub(r"[\s,.;:]+$", "", text[: spans[0][0]])
    if prefix is None:
        lines = [f"{number}. {item}" for number, item in enumerate(items, 1)]
    else:
        lines = [f"{prefix}{item}" for item in items]
    result = (intro + ":\n" if intro else "") + "\n".join(lines)
    return result + ("\n\n" + format_lists(rest) if rest else "")


# ---- vocabulary ------------------------------------------------------------------------------


# A word as the dictionary spells it: letters of any alphabet ("José", "Zoë"), digits, and
# the joins in terms such as C++, C#, node.js and o'clock.
# A Devanagari (or other Indic) word keeps its vowel signs and virama, which \w doesn't match.
_LETTER = rf"(?:[^\W_]|[{INDIC}])"
_VOCABULARY_TOKEN = re.compile(rf"{_LETTER}(?:{_LETTER}|['+#.-])*(?:{_LETTER}|[+#])|{_LETTER}")


def _squash(text: str) -> str:
    # Accents go too, so "José" heard as "Jose" is still the dictionary's José.
    # An Indic vowel sign or virama is part of the word, not an accent: "कमला" isn't "कमल".
    plain = unicodedata.normalize("NFKD", text.casefold())
    kept = "".join(c for c in plain if not unicodedata.combining(c) or _INDIC_LETTER.match(c))
    return re.sub(rf"[^\w{INDIC}]|_", "", kept)


def apply_vocabulary(text: str, vocabulary: list[str] | set[str]) -> str:
    """Spell the user's words as they wrote them, when the transcript nearly has them.

    Parakeet takes no vocabulary prompt, so this corrects afterwards, in two tiers:

    - Squashed matches: the same letters and digits once case, spaces and hyphens are ignored
      ("PostgresQL", "use effect", "type script" for PostgreSQL, useEffect, TypeScript). A word
      heard all in lowercase keeps its case ("kubectl" may be the command), and lowercase words
      heard apart are never joined into a name spelled as one plain word: "our sales force" is
      not Salesforce, nor "the co-pilot" Copilot. "Sales Force", heard as a name, is.
    - Near spellings of a word written as a name (capitalised, not starting a sentence) when
      the dictionary word is a name too, of about the same length and at least 0.8 alike:
      "Jithub" for GitHub, "Kriya" for Priya. Ordinary lowercase words are never touched, so
      "motion" never becomes "Notion"; nor is a word the language has ("the Motion app"), or
      one inside somebody's longer name ("Natalie Portman" is not Postman). Competing names
      need a similarity lead of at least 0.1; equally plausible names keep the transcript.
    - Entries with the same letters after folding ("Jose" and "José", "FooBar" and "Foobar")
      keep the transcript too. An explicit replacement still chooses the user's intended spelling.

    The guards are Run 14's (talkies-experiments/run14-vocab): with the same 40 words, on public
    speech they kept every identifier the rule without them got right and changed 0 everyday
    texts in place of 5.
    """

    if not text:
        return text
    squashed, names = _prepared(tuple(sorted(vocabulary)))
    if not squashed:
        return text
    tokens = list(_VOCABULARY_TOKEN.finditer(text))
    letters = [_squash(token.group()) for token in tokens]
    # Only words joined by one space or hyphen are read together: never across punctuation.
    joined = [
        b.start() - a.end() == 1 and text[a.end()] in " -"
        for a, b in zip(tokens, tokens[1:], strict=False)
    ]
    out: list[str] = []
    position = 0
    index = 0
    while index < len(tokens):
        replaced = False
        for size in (3, 2, 1):
            if index + size > len(tokens) or not all(joined[index : index + size - 1]):
                continue
            together = "".join(letters[index : index + size])
            heard_as = tokens[index].group()
            target = squashed.get(together)
            if together in squashed and target is None:
                # Competing spellings share these letters (Jose/José, FooBar/Foobar).
                # Neither dictionary order nor a shorter inner match decides which was meant.
                index += size
                replaced = True
                break
            if target is None and together.endswith("s") and (size > 1 or "-" in heard_as):
                several = squashed.get(together[:-1])  # "sub agents", "sub-agents"
                target = several and several + "s"
            if target is None and size > 1:
                continue
            group = tokens[index : index + size]
            start, end = group[0].start(), group[-1].end()
            if target is not None:
                # Signs around it may be there already: "/code-review", ".gitignore".
                lead, tail = _signs_around(target)
                if lead and text.endswith(lead, position, start):
                    start -= len(lead)
                if tail and text.startswith(tail, end):
                    end += len(tail)
            heard = text[start:end]
            # Case alone is left as heard when it's all lowercase: in a terminal "kubectl" or
            # "typescript" may be a command, and capitalising it would break the command. A sign
            # after it is the sentence's: "we met acme inc. Then ..." has the name Acme Inc.
            bare = text[start : group[-1].end()]
            if target is not None and bare.casefold() == target.casefold() and bare.islower():
                target = None
            if (
                target is not None
                and (size > 1 or "-" in heard)
                and _plain_name(target)
                and _heard_in_lowercase(text, start, heard)
            ):
                target = None
            if target is None and size == 1:
                target = _near_name(text, group[0], names)
            if target is not None and heard != target:
                out.append(text[position:start] + target)
                position = end
                index += size
                replaced = True
                break
        if not replaced:
            index += 1
    return "".join(out) + text[position:]


def _signs_around(word: str) -> tuple[str, str]:
    """What a word is written with before and after its letters: "/code-review" -> ("/", "")."""

    parts = list(_VOCABULARY_TOKEN.finditer(word))
    return (word[: parts[0].start()], word[parts[-1].end() :]) if parts else ("", "")


# A name of the dictionary: as written, without case, and its letters as bits.
_Known = tuple[str, str, int]


@lru_cache(maxsize=4)
def _prepared(vocabulary: tuple[str, ...]) -> tuple[dict[str, str | None], dict[int, list[_Known]]]:
    """The dictionary ready to be looked up, once for each version of it: an imported one can
    hold thousands of words. The words by their letters alone, and the names by their length."""

    words = sorted(
        {word.strip() for word in vocabulary if len(_squash(word)) >= 2},
        key=lambda word: (-len(word), word),
    )
    names: dict[int, list[_Known]] = {}
    for word in words:
        # Names only: acronyms like API match only exactly ("April" is not "API").
        if word[:1].isupper() and not word.isupper() and word.isalpha():
            folded = word.casefold()
            names.setdefault(len(word), []).append((word, folded, _letters(folded)))
    squashed: dict[str, str | None] = {}
    for word in words:
        key = _squash(word)
        squashed[key] = None if key in squashed else word
    return squashed, names


def _letters(word: str) -> int:
    """Which letters a word has, as bits. Two letters may share one, which only makes words
    look more alike than they are."""

    mask = 0
    for letter in word:
        mask |= 1 << (ord(letter) & 63)
    return mask


_PASSES = 6  # one entry may write what another hears, and that one what a third does


def _replace_words(text: str, replacements: dict[str, str]) -> str:
    """The dictionary's phrases replaced, whole words in any case. Those of more words come first,
    or "grafanna" would leave nothing of "grafanna clout" to find; otherwise in its order.

    What is written the user's way already stays: with "Plimsy" written "Plimsy Cloud", the text
    "Plimsy Cloud" is not made "Plimsy Cloud Cloud", nor is a "cloud" in it replaced by an entry
    of its own. So the dictionary can be applied to a text again and changes nothing. Entries that
    go round in circles never come to that: they are applied once."""

    once = text
    every = entries = sorted(replacements.items(), key=lambda entry: -entry[0].count(" "))
    for turn in range(_PASSES):
        text, wrote = _replaced_once(text, entries, replacements)
        if not wrote:
            return text
        once = once if turn else text
        # Only an entry with a word of what was just written can have more to do.
        new = "\n".join(wrote).casefold()
        entries = [
            entry
            for entry in every
            if "" in wrote or any(word in new for word in entry[0].casefold().split())
        ]
    return once


def _replaced_once(
    text: str, entries: list[tuple[str, str]], replacements: dict[str, str]
) -> tuple[str, set[str]]:
    """``text`` with each of ``entries`` replaced in turn, and what was written that way."""

    def special(value: str) -> bool:  # the two letters that re and casefold pair differently
        return "ı" in value or "İ" in value

    wrote: set[str] = set()
    folded, odd = text.casefold(), special(text)
    for source, target in entries:
        # Looked for first: a pattern for each of thousands of phrases would take a tenth of a
        # second for every dictation.
        if not (odd or special(source) or source.casefold() in folded):
            continue
        around = _written_around(source, replacements)
        # The longest first; each in a group of its own, to tell which was found.
        pattern = "|".join(f"({one})" for one in [*map(_as_written, around), _whole_word(source)])
        others = {at for at, written in enumerate(around, 1) if written != target}
        replaced = re.sub(
            pattern,
            lambda found, others=others, target=target: (
                found.group() if found.lastindex in others else target
            ),
            text,
            flags=re.IGNORECASE,
        )
        if replaced != text:
            text = replaced
            folded, odd = text.casefold(), special(text)
            wrote.add(target)
    return text, wrote


def _written_around(source: str, replacements: dict[str, str]) -> list[str]:
    """What the dictionary writes that has ``source`` in it and more, the longest first."""

    heard, pattern = source.casefold(), re.compile(_whole_word(source), re.IGNORECASE)
    around = {
        one
        for one in replacements.values()
        if heard in (whole := one.casefold()) and whole != heard and pattern.search(one)
    }
    return sorted(around, key=lambda one: (-len(one), one))


def _as_written(target: str) -> str:
    """A pattern for ``target`` where a text has it already, with either apostrophe. An end that
    is no letter ("C++") needs no space after it."""

    letter = rf"[\w{INDIC}]"
    start = f"(?<!{letter})" if re.match(letter, target[:1]) else ""
    end = f"(?!{letter})" if re.match(letter, target[-1:]) else ""
    return start + re.sub("['’]", "['’]", re.escape(target)) + end


def vocabulary_terms(initial_prompt: str, replacements: dict[str, str]) -> list[str]:
    """The user's words: a Wispr-style "Glossary: a, b, c." prompt and the dictionary's targets."""

    terms: list[str] = []
    glossary = re.match(r"\s*Glossary:\s*(.*?)\.?\s*$", initial_prompt or "", re.DOTALL)
    if glossary:
        terms += [term.strip() for term in glossary.group(1).split(",")]
    terms += [value for value in replacements.values() if "\n" not in value and len(value) <= 40]
    seen: set[str] = set()
    return [t for t in terms if t and not (t.casefold() in seen or seen.add(t.casefold()))]


def _plain_name(term: str) -> bool:
    """One capitalised word (Dropbox, Salesforce), so that its parts in lowercase are English."""

    return term.isalpha() and term[:1].isupper() and term[1:].islower()


_AFTER_STOP = re.compile(r"(?:^|[.!?:]\s+|\n)$")


def _starts_sentence(text: str, start: int) -> bool:
    """Whether a sentence, a line or what follows a colon starts at ``start``."""

    since = max(0, _spaces_back(text, start) - 1)
    return _AFTER_STOP.search(text, since, start) is not None


def _heard_in_lowercase(text: str, start: int, heard: str) -> bool:
    """Written without a capital, or with only the one that starts the sentence."""

    return heard[1:].islower() and (heard[:1].islower() or _starts_sentence(text, start))


_NAME_BEFORE = re.compile(r"([^\W\d_][\w'’.-]*)\s+$")
_NAME_AFTER = re.compile(r"\s+([^\W\d_][\w'’-]*)")
_TITLES = frozenset({"mr", "mrs", "ms", "mx", "dr", "prof", "sir", "st"})


def _in_longer_name(text: str, token: re.Match[str]) -> bool:
    """A name beside it that is no ordinary word, or a title: "Natalie Portman", "Mr Dockery"."""

    def name(word: str) -> bool:
        return word[:1].isupper() and word != "I" and not common_word(word)

    before = _NAME_BEFORE.search(text, _words_back(text, token.start(), 1), token.start())
    if before:
        word = before.group(1).rstrip(".")
        if word.casefold() in _TITLES or name(word):
            return True
    after = _NAME_AFTER.match(text, token.end())
    return after is not None and name(after.group(1))


def _near_name(text: str, token: re.Match[str], names: dict[int, list[_Known]]) -> str | None:
    from difflib import SequenceMatcher

    heard = token.group()
    starts_sentence = _starts_sentence(text, token.start())
    if starts_sentence or not heard[:1].isupper() or len(heard) < 5 or not heard.isalpha():
        return None
    best, score, runner_up = None, 0.0, 0.0
    folded = heard.casefold()
    mine = _letters(folded)
    # Of about the same length ("Graph" is not "GraphQL"), the longest first.
    for length in (len(heard) + 1, len(heard), len(heard) - 1):
        for word, known, theirs in names.get(length, ()):
            # 0.8 alike is 0.4 of the letters of both, so a few that the other lacks rule it out.
            most = min(
                len(folded) - (mine & ~theirs).bit_count(),
                len(known) - (theirs & ~mine).bit_count(),
            )
            if most < 0.4 * (len(folded) + len(known)) - 1e-9:
                continue
            ratio = SequenceMatcher(None, folded, known).ratio()
            if ratio > score:
                best, score, runner_up = word, ratio, score
            elif ratio > runner_up:
                runner_up = ratio
    # 0.8 keeps "Jithub" -> GitHub and "Kriya" -> Priya; over 2,400 real dictations, 0.7 also
    # turned "Mishra" into "Aisha" and "Huyen" into "Nguyen".
    if score < 0.8 or score - runner_up < 0.1 or known_word(heard) or _in_longer_name(text, token):
        return None
    return best


# ---- words on screen -----------------------------------------------------------------------------

CONTEXT_TERMS = 48  # the most names and terms taken from the window dictated into
CONTEXT_SIMILARITY = 0.8  # as the dictionary's names ("Kriya" for Priya)
CONTEXT_MARGIN = 0.1  # and clearly nearer than the next name on screen
_CONTEXT_WORD = re.compile(r"[^\W\d_][\w'’.+#-]*[\w+#]|[^\W\d_]", re.UNICODE)
_COMMON: set[str] | None = None
_LISTED_NAMES: set[str] = set()


def common_word(word: str) -> bool:
    """A word of the language (lowercase in the system word list), so never someone's name.

    macOS ships /usr/share/dict/words, with names capitalised and ordinary words in lowercase;
    without it (a small Linux install; scripts/install.sh adds it) nothing counts as common and the
    other checks still hold.
    """

    global _COMMON, _LISTED_NAMES
    if _COMMON is None:
        try:
            listed = Path("/usr/share/dict/words").read_text(encoding="utf-8", errors="ignore")
        except OSError:
            listed = ""
        _COMMON = {line for line in listed.split() if line.islower()}
        _LISTED_NAMES = {line.casefold() for line in listed.split() if not line.islower()}
    return word.casefold() in _COMMON


def known_word(word: str) -> bool:
    """In the system word list in any case, names included, or its singular is."""

    key = word.casefold().rstrip(".")
    singular = key[:-1] if key.endswith("s") else key
    return any(common_word(form) or form in _LISTED_NAMES for form in (key, singular))


def context_terms(parts: list[str], *, limit: int = CONTEXT_TERMS) -> list[str]:
    """Names and terms in the text around the cursor and in the window, nearest first.

    A name is a capitalised word that doesn't start a sentence or a label (so "Settings" and
    "Hello" don't count) and isn't an ordinary word; a term is a word with capitals or digits
    inside ("GitHub", "useEffect", "PostgreSQL", "gpt4o"). ``parts`` come nearest first: the
    text around the cursor, then the window's title, then what the window shows.
    """

    found: list[str] = []
    seen: set[str] = set()
    for part in parts:
        for match in _CONTEXT_WORD.finditer(part or ""):
            word = re.sub(r"['’]s$", "", match.group().strip(".'’-"))
            # Shouted labels ("SETTINGS"), constants and snake_case aren't said as such.
            if len(word) < 2 or word.casefold() in seen or word.isupper() or "_" in word:
                continue
            inside = word[1:]
            term = any(c.isupper() for c in inside) or (
                any(c.isdigit() for c in word) and any(c.isalpha() for c in word)
            )
            starts = re.search(r"(?:^|[.!?:•|\n]\s*)$", part[: match.start()]) is not None
            name = (
                word[:1].isupper()
                and inside.islower()
                and word.isalpha()
                and len(word) >= 4
                and not starts
                and not common_word(word)
            )
            if term or name:
                seen.add(word.casefold())
                found.append(word)
                if len(found) >= limit:
                    return found
    return found


def apply_context(text: str, terms: list[str], *, vocabulary: list[str] | None = None) -> str:
    """Spell names and terms as the window being dictated into shows them.

    Stricter than the user's own dictionary, since nobody chose these words: a term with
    capitals inside is matched only when its letters are all there ("git hub" -> GitHub); a
    name replaces a capitalised word in mid-sentence only when it is at least 0.8 alike, about
    as long, and clearly nearer than any other name on screen, and the word heard isn't an
    ordinary word, a dictionary word, or itself on screen. Lowercase words are never changed.
    """

    from difflib import SequenceMatcher

    if not text or not terms:
        return text
    common_word("")  # loads the word list
    mine = {word.casefold() for word in vocabulary or []}
    shown = {word.casefold() for word in terms}
    exact = [
        t for t in terms if t.casefold() not in mine and not (t[:1].isupper() and t[1:].islower())
    ]
    if exact:
        text = _squashed_only(text, exact)
    names = [t for t in terms if t.isalpha() and t[:1].isupper() and t[1:].islower()]
    if not names:
        return text

    def better(match: re.Match[str]) -> str:
        heard = match.group()
        key = heard.casefold()
        if key in shown or key in mine or common_word(heard):
            return heard
        starts = _starts_sentence(text, match.start())
        if starts and not _COMMON:
            return heard  # a capital starting a sentence says nothing without the word list
        scored = sorted(
            (
                (SequenceMatcher(None, key, name.casefold()).ratio(), name)
                for name in names
                if abs(len(name) - len(heard)) <= 1
            ),
            reverse=True,
        )
        if not scored or scored[0][0] < CONTEXT_SIMILARITY:
            return heard
        if len(scored) > 1 and scored[0][0] - scored[1][0] < CONTEXT_MARGIN:
            return heard  # two names on screen sound alike: don't guess
        return scored[0][1]

    return re.sub(r"(?<![\w'’-])[A-Z][a-z]{4,}(?![\w'’-])", better, text)


def _squashed_only(text: str, terms: list[str]) -> str:
    """Words said apart that spell a term on screen ("git hub" -> GitHub, "use effect").

    Only joins: a single word's case is left as heard. Over 2,423 dictations with the screen
    as Wispr Flow saw it, recasing single words ("Youtube" -> YouTube) and joining capitalised
    pairs disagreed with the final text every time.
    """

    squashed = {_squash(term): term for term in terms if len(_squash(term)) >= 4}
    if not squashed:
        return text
    tokens = list(_VOCABULARY_TOKEN.finditer(text))
    out: list[str] = []
    position = index = 0
    while index < len(tokens):
        for size in (3, 2):
            group = tokens[index : index + size]
            if len(group) < size:
                continue
            gaps = [text[a.end() : b.start()] for a, b in zip(group, group[1:], strict=False)]
            if any(not re.fullmatch(r"[ -]", gap) for gap in gaps):
                continue
            heard = text[group[0].start() : group[-1].end()]
            target = squashed.get(_squash(heard))
            if target is None or all(t.group()[:1].isupper() for t in group):
                continue
            out.append(text[position : group[0].start()] + target)
            position = group[-1].end()
            index += size
            break
        else:
            index += 1
    return "".join(out) + text[position:]


# ---- learning from corrections -----------------------------------------------------------------

# Words a dictation changes on purpose ("Tuesday, no, Wednesday"): editing one is a change of
# mind, not a word the model keeps mishearing.
_NOT_LEARNED = frozenset(
    {
        *("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"),
        *("today", "tomorrow", "yesterday", "january", "february", "march", "april", "may"),
        *("june", "july", "august", "september", "october", "november", "december"),
    }
)
_EDGE_PUNCTUATION = ".,;:!?\"'“”‘’()[]{}…"


Change = tuple[str, int, int, int, int]  # as difflib has it: "replace", old[a:b], new[c:d]
_MEET = 8  # so many words in a row that are the same again end a changed part
_COMPARED = 400_000  # old words times new ones: a larger part is taken as changed whole


def changed_words(old: list[str], new: list[str]) -> list[Change]:
    """Where two texts differ, word by word: difflib's opcodes without those that are equal.

    difflib alone takes seconds for a long meeting. Here the words that are the same are
    passed over, and it is only given each part that changed, up to where the texts meet again."""

    from difflib import SequenceMatcher

    first, last_old, last_new = 0, len(old), len(new)
    while first < min(last_old, last_new) and old[first] == new[first]:
        first += 1
    while min(last_old, last_new) > first and old[last_old - 1] == new[last_new - 1]:
        last_old, last_new = last_old - 1, last_new - 1
    runs: dict[tuple[str, ...], list[int]] = {}  # where each run of words stands in the new text
    for at in range(first, last_new - _MEET + 1):
        runs.setdefault(tuple(new[at : at + _MEET]), []).append(at)
    changes: list[Change] = []
    i = j = first
    while i < last_old or j < last_new:
        if i < last_old and j < last_new and old[i] == new[j]:
            i, j = i + 1, j + 1
            continue
        a, b = _meet_again(old, runs, (i, j), (last_old, last_new))
        if (a - i) * (b - j) > _COMPARED:
            changes.append(("replace", i, a, j, b))
        else:
            parts = SequenceMatcher(None, old[i:a], new[j:b], autojunk=False).get_opcodes()
            changes += [
                (tag, i + i1, i + i2, j + j1, j + j2)
                for tag, i1, i2, j1, j2 in parts
                if tag != "equal"
            ]
        i, j = a, b
    return changes


def _meet_again(
    old: list[str],
    runs: dict[tuple[str, ...], list[int]],
    at: tuple[int, int],
    end: tuple[int, int],
) -> tuple[int, int]:
    """The nearest place after ``at`` from which both texts go on alike, else their ``end``."""

    (i, j), best = at, end
    away = end[0] - i + end[1] - j
    for a in range(i, end[0] - _MEET + 1):
        if a - i >= away:
            break
        places = runs.get(tuple(old[a : a + _MEET]), [])
        place = bisect_left(places, j)
        if place < len(places) and a - i + places[place] - j < away:
            best, away = (a, places[place]), a - i + places[place] - j
    return best


def rewritten(changes: list[Change], words: int) -> bool:
    """A rewrite of a text of ``words`` words, not a fix: too much changed to say what was
    misheard, or where the new words belong."""

    return sum(i2 - i1 for _tag, i1, i2, _j1, _j2 in changes) > max(3, 0.4 * words)


def learn_corrections(
    before: str,
    after: str,
    replacements: dict[str, str] | None = None,
    vocabulary: list[str] | None = None,
    *,
    limit: int = 3,
    skipped: Counter[str] | None = None,
) -> list[dict[str, str]]:
    """Dictionary entries an edit suggests: words the user fixed by hand.

    VoiceInk's AutoLearn and Wispr Flow add a word to the dictionary when the user corrects it.
    Here an edit only suggests: each suggestion is a short phrase replaced by a name or term
    that sounds about the same ("Kriya" -> Priya, "cube control" -> kubectl, "github" ->
    GitHub). Ordinary word fixes ("their" -> "there"), rewrites, dates and days, and words the
    dictionary already has are left out. ``{"heard", "written"}``; heard equals written when
    the word alone is enough (its spacing or case was wrong, and apply_vocabulary fixes that).
    ``skipped`` counts why the other changes were left out, for the log: never the words.
    """

    from difflib import SequenceMatcher

    old, new = before.split(), after.split()
    if not old or not new:
        return []

    def bare(word: str) -> str:
        return word.strip(_EDGE_PUNCTUATION)

    changes = changed_words([bare(word) for word in old], [bare(word) for word in new])
    skipped = Counter() if skipped is None else skipped
    if rewritten(changes, len(old)):
        skipped["rewritten"] += 1
        return []
    english = _is_english(new)
    known_heard = {phrase.casefold() for phrase in replacements or {}}
    found: list[dict[str, str]] = []
    for tag, i1, i2, j1, j2 in changes:
        if tag != "replace":
            skipped["words added" if tag == "insert" else "words deleted"] += 1
            continue
        if i2 - i1 > 3 or j2 - j1 > 3:
            skipped["too many words"] += 1
            continue
        heard, written = _closest_span(
            [bare(word) for word in old[i1:i2]], [bare(word) for word in new[j1:j2]]
        )
        j1 += _written_offset(new[j1:j2], written, bare)
        if not heard or not written:
            continue
        # Markup, or numbers: "$45,000" -> "45,000 dollars" is formatting, not a misheard word.
        if re.search(r"[<>$€£\d]", heard) or re.search(r"[<>]|^\d", written):
            skipped["a number or markup"] += 1
            continue
        if heard.casefold() in known_heard or written.casefold() in _NOT_LEARNED:
            skipped["in the dictionary, or a date"] += 1
            continue
        sentence_start = j1 == 0 or new[j1 - 1].rstrip("\"')”’").endswith((".", "!", "?", ":"))
        if heard.casefold() == written.casefold() and (
            heard[1:] == written[1:] or written.islower()
        ):
            skipped["only its capitals"] += 1
            continue  # only the first letter's case (a sentence start), or lower-cased
        if not _looks_like_a_term(written, sentence_start) and not (
            # "test" -> "pytest" would write every test so.
            english and _is_no_english_word(written) and _squash(heard) not in _squash(written)
        ):
            skipped["an everyday word"] += 1
            continue
        # Already fixed next time: the dictionary spells it this way from what was heard.
        if vocabulary and apply_vocabulary(f"so {heard}", vocabulary)[3:] == written:
            skipped["in the dictionary, or a date"] += 1
            continue
        similar = SequenceMatcher(None, _squash(heard), _squash(written)).ratio()
        if similar < 0.5:
            skipped["sounds different"] += 1
            continue
        # Spacing or case alone: the word on its own is enough, unless it was heard all in
        # lowercase, which apply_vocabulary leaves alone (it may be a command).
        alone = _squash(heard) == _squash(written) and not heard.islower()
        entry = {"heard": written if alone else heard, "written": written}
        if entry not in found:
            found.append(entry)
    return found[:limit]


# Typed for speed or tone: spellings of everyday words, not terms.
_INFORMAL = one_of(
    "gonna wanna gotta kinda sorta dunno lemme gimme cuz coz tho thru thx thanx pls plz lol btw"
    " idk imo omg asap yeah yep yup nope hmm haha okay alright hey hiya abt cos tbh"
)


def _is_no_english_word(written: str) -> bool:
    """A term typed in lowercase, as they are in a terminal ("redis", "pytest", "nginx"): letters
    that make no English word, nor a form of one."""

    words = written.casefold().split()
    return all(re.fullmatch(r"[a-z][a-z0-9]{2,}", word) for word in words) and any(
        word not in _INFORMAL and not everyday_word(word) for word in words
    )


def _is_english(words: list[str]) -> bool:
    """Whether most of the longer words are English ones. In another language every ordinary
    fix would look like a term; without the system's word list nothing can be said."""

    # Each looked up once: a long meeting says the same few thousand again and again.
    longer = Counter(word for each in words if len(word := each.strip(_EDGE_PUNCTUATION)) > 3)
    known = sum(
        times for word, times in longer.items() if word.isalpha() and everyday_word(word.casefold())
    )
    return known_word("the") and known >= 0.5 * longer.total()


def _closest_span(heard: list[str], written: list[str]) -> tuple[str, str]:
    """The parts of a changed stretch that correspond: "and use effect" -> "in useEffect"
    gives ("use effect", "useEffect"), leaving out the small word changed beside it. Words
    that became one are taken whole: "pie test" -> "pytest" is not about "test"."""

    from difflib import SequenceMatcher

    whole = " ".join(heard), " ".join(written)
    if len(written) == 1 and SequenceMatcher(None, *map(_squash, whole)).ratio() >= 0.75:
        return whole
    best = (" ".join(heard), " ".join(written))
    score = -1.0
    for a in range(len(heard)):
        for b in range(a + 1, len(heard) + 1):
            for c in range(len(written)):
                for d in range(c + 1, len(written) + 1):
                    one, two = " ".join(heard[a:b]), " ".join(written[c:d])
                    ratio = SequenceMatcher(None, _squash(one), _squash(two)).ratio()
                    # Prefer the longer span when it is as alike, so nothing is cut off.
                    ratio += 0.001 * (b - a + d - c)
                    if ratio > score:
                        best, score = (one, two), ratio
    return best


def _written_offset(words: list[str], written: str, bare: Any) -> int:
    """How many words into the changed stretch the chosen written span starts."""

    first = written.split()[0] if written.split() else ""
    for index, word in enumerate(words):
        if bare(word) == first:
            return index
    return 0


def _looks_like_a_term(written: str, sentence_start: bool) -> bool:
    """A name, acronym or technical term rather than an everyday word."""

    words = written.split()
    if any(re.search(r"\d|[+#]|.[A-Z]|[a-z]\.[a-z]", word) for word in words):
        return True  # v1, C++, C#, GitHub, NASA, next.js
    capitalised = [word for word in words if word[:1].isupper()]
    if not capitalised:
        return False
    # A capital mid-sentence marks a name; at the start of a sentence it says nothing.
    return not sentence_start or len(capitalised) > 1


# ---- styles per app (Wispr Flow's Styles, Aqua's casual messaging) ------------------------------

STYLES = ("as-said", "formal", "casual", "lowercase")
CATEGORIES = ("messages", "email", "code", "other")
DEFAULT_STYLES = {"messages": "casual", "email": "as-said", "code": "as-said", "other": "as-said"}
# App names as macOS reports them and as X11 window classes (compared without case).
APP_CATEGORIES = {
    "messages": {
        "slack",
        "messages",
        "whatsapp",
        "discord",
        "telegram",
        "telegramdesktop",
        "signal",
        "microsoft teams",
        "teams",
        "messenger",
        "element",
        "wechat",
        "line",
        "zulip",
        "mattermost",
        "skype",
        "beeper",
        "texts",
        "facebook messenger",
        "whatsapp-for-linux",
    },
    "email": {
        "mail",
        "microsoft outlook",
        "outlook",
        "spark",
        "spark desktop",
        "superhuman",
        "mimestream",
        "airmail",
        "thunderbird",
        "evolution",
        "geary",
        "canary mail",
        "proton mail",
        "hey",
        "missive",
    },
    "code": {
        "terminal",
        "iterm2",
        "iterm",
        "warp",
        "ghostty",
        "kitty",
        "alacritty",
        "wezterm",
        "code",
        "visual studio code",
        "cursor",
        "zed",
        "xcode",
        "sublime text",
        "pycharm",
        "intellij idea",
        "webstorm",
        "gnome-terminal-server",
        "konsole",
        "tilix",
        "xterm",
        "codex",
        "claude",
        "windsurf",
        "org.gnome.console",
        "terminator",
    },
}
_KEEP_CASE = re.compile(r"I(?:'(?:m|ll|ve|d))?|[A-Z][A-Za-z]*[A-Z0-9][A-Za-z0-9]*")


def style_for(app: str | None, styles: dict[str, str]) -> str:
    """The style for dictating into ``app``: its own entry, else its category's."""

    name = (app or "").strip().casefold()
    for key, style in styles.items():
        if key.casefold() == name and key not in CATEGORIES:
            return style
    category = next((kind for kind, apps in APP_CATEGORIES.items() if name in apps), "other")
    return styles.get(category, DEFAULT_STYLES[category])


def apply_style(text: str, style: str) -> str:
    """Formal: capitalised, ending in a full stop. Casual: no full stop at the end, as people
    write in chat. Lowercase: also starts its sentences in lower case ("I", "iOS", "NASA" and
    other words with capitals inside stay). As said: unchanged."""

    if not text or style not in ("formal", "casual", "lowercase"):
        return text
    if style == "formal":
        text = text[:1].upper() + text[1:]
        last = text.rstrip().split("\n")[-1]
        list_item = re.match(r"(?:\d+\.|-) ", last)
        if not list_item and not re.search(rf"[.!?:…{_INDIC_FULL_STOP}]$", text.rstrip()):
            # Hindi ends a sentence with a danda.
            sentence = re.split(r"[.!?।॥]\s*", last.rstrip())[-1]  # the last, unfinished
            text = text.rstrip() + ("।" if _DEVANAGARI.search(sentence) else ".")
        return text
    if re.search(r"(?<!\.)\.$", text) or re.search(r"(?<!।)।$", text):
        text = text[:-1]
    if style == "lowercase":

        def lower(match: re.Match[str]) -> str:
            word = match.group(2)
            kept = _KEEP_CASE.fullmatch(word) or word.isupper() and len(word) > 1
            return match.group(1) + (word if kept else word[:1].lower() + word[1:])

        text = re.sub(r"(^|[.!?]\s+|\n)([A-Za-z][A-Za-z']*)", lower, text)
    return text


_TRIGGER_GAP = r"[\s,.;:!?\-\u2013\u2014]+"


def apply_snippets(text: str, snippets: dict[str, str]) -> str:
    """Replace each spoken trigger with its saved text (Wispr Flow's Snippets).

    Case and punctuation in the trigger are ignored ("My calendar link." matches "my calendar
    link"), the longest trigger wins, and the expansion goes in exactly as written. A dictation
    that is only the trigger becomes only the expansion, without the transcriber's full stop.
    """

    triggers = {
        tuple(re.findall(rf"[\w'{INDIC}]+", trigger.lower())): expansion
        for trigger, expansion in snippets.items()
    }
    triggers.pop((), None)
    if not triggers or not text:
        return text
    ordered = sorted(triggers, key=lambda words: (-len(" ".join(words)), words))
    alternatives = "|".join(
        "("
        + rf"(?<![\w'{INDIC}])"
        + _TRIGGER_GAP.join(map(re.escape, words))
        + rf"(?![\w'{INDIC}])"
        + ")"
        for words in ordered
    )
    whole = re.fullmatch(f"(?:{alternatives})[.!?,;:…। ]*", text.strip(), re.IGNORECASE)
    if whole:
        return triggers[ordered[_which(whole, len(ordered))]]
    # One pass, so an expansion is never expanded again. A full stop the transcriber put after
    # a closing snippet would end a URL or a signature, so it goes; ? and ! are the speaker's.
    combined = re.compile(f"(?:{alternatives})(?P<stop>[.।]$)?", re.IGNORECASE)
    return combined.sub(lambda match: triggers[ordered[_which(match, len(ordered))]], text)


def _which(match: re.Match[str], count: int) -> int:
    return next(index for index in range(count) if match.group(index + 1) is not None)


def has_indic(text: str) -> bool:
    """Written partly in Devanagari (or another Indic script): Hindi, or Hinglish."""

    return bool(_INDIC_LETTER.search(text))


def _whole_word(source: str) -> str:
    """A pattern for ``source`` as a whole word. An end in an Indic script is bounded by its
    letters and vowel signs, which \\b doesn't know; an end in Latin script is bounded as
    before."""

    start = rf"(?<![\w{INDIC}])" if _INDIC_LETTER.match(source[:1]) else r"\b"
    end = rf"(?![\w{INDIC}])" if _INDIC_LETTER.match(source[-1:]) else r"\b"
    return f"{start}{re.escape(source)}{end}"


_CASED_NAME = re.compile(r"\b(?=\w*(?:[a-z0-9][A-Z]|_))\w+")


def normalize_text(
    text: str,
    *,
    replacements: dict[str, str] | None = None,
    spoken_commands: bool = True,
    fillers: bool = False,
    backtrack: bool = False,
    snippets: dict[str, str] | None = None,
    lists: bool = False,
    style: str | None = None,
    vocabulary: list[str] | None = None,
    tics: bool = False,
    context: list[str] | None = None,
    code: bool = False,
    numbers: bool = False,
    hesitations: bool = False,
    language: str = "",
    project: Project | None = None,
    mentions: bool = False,
    directory: Path | None = None,
    leave: Iterable[str] = (),
    changed: list[tuple[str, str]] | None = None,
    before: WrittenBefore | None = None,
) -> str:
    """What was recognised, cleaned as the switches say. ``code`` writes code said aloud
    (spoken_code.py), and ``numbers`` the numbers a developer reads as digits
    (spoken_numbers.py). Names of the ``project`` in front are spelled as it does
    (project_terms.py), but for the phrases in ``leave``, and each is added to ``changed`` as
    (heard, written); with ``mentions`` "at file ..." is written as ``@path``, from
    ``directory``. Without a project, ``before`` has the names to write again."""

    value = re.sub(r"[ \t]+", " ", text).strip()
    if tics and has_indic(value):
        # Its rules were learned on English: in Hindi a word said twice is often grammar
        # ("अलग अलग", "धीरे धीरे"), and "like" before a Devanagari word can't be told apart
        # from an example by its capital.
        tics = False
    if spoken_commands:
        value = _NEWLINE_WORD.sub("new line", value)
    if fillers:
        value = remove_fillers(value, language)
    elif hesitations:
        value = remove_hesitations(value, language)
    # Corrections before tics: "John, I mean Jane" needs its "I mean" to replace John.
    if backtrack:
        value = apply_backtrack(value)
    if tics:
        value = remove_verbal_tics(value)
    if code or spoken_commands:
        value = write_ports(value, join=not code)
    asked: set[str] = set()  # names whose case was said ("camel case created at"): they stay
    if code:
        heard = value
        value = write_code(value, names=project)
        asked = set(_CASED_NAME.findall(value)) - set(_CASED_NAME.findall(heard))
    if spoken_commands:
        # Which marks are only talked about is settled first, on the sentence as it was said.
        # In code three dots are three signs ("main...head"), never the one that looks like them.
        value = _write_layout(_write_marks(keep_mentions(value), dots="..." if code else "…"))
    value = release(value)
    if lists:
        value = "\n".join(format_lists(line) for line in value.split("\n"))
    if replacements:
        value = _replace_words(value, replacements)
    value = re.sub(r" *\n *", "\n", value)
    value = re.sub(r"\n{3,}", "\n\n", value)
    value = value.strip()
    if vocabulary:
        value = apply_vocabulary(value, vocabulary)
    if numbers:
        value = write_numbers(value)
    if project is not None:  # after the user's own words, which win
        value = apply_project_terms(
            value,
            project,
            keep=(*(vocabulary or ()), *asked),
            leave=leave,
            changed=changed,
            mentions=mentions,
            directory=directory,
        )
    elif before is not None:
        value = apply_written_before(
            value,
            before,
            keep=(*(vocabulary or ()), *asked),
            leave=leave,
            mentions=mentions,
        )
    if context:
        value = apply_context(value, context, vocabulary=vocabulary)
    if style:
        value = apply_style(value, style)
    # Last, so an expansion keeps its own spacing, line breaks and punctuation.
    return apply_snippets(value, snippets) if snippets else value
