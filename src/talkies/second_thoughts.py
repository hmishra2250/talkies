"""Where a long dictation changes its mind: "Redis", and further on "no, Postgres".

Only what the words themselves say. A sentence takes something back ("not Redis", "no wizard",
"instead of the train"), that thing was spoken of before, and what takes its place stands beside it.
When one of the two can't be told, nothing is said: a wrong line here is worse than none. Nothing in
the text is changed: what Talkies takes out of a sentence by itself ("at four, no, at five") was
taken out before (text.apply_backtrack).
"""

from __future__ import annotations

import re
from collections.abc import Iterator

from .blocks import COMMON, Change
from .terms import _set

LONGEST = 5  # words in either of the two
_WORD = re.compile(r"[^\W_][\w'’.+#/-]*[\w+#]|\w")
# A sentence with one of these may be taking something back.
_CUE = re.compile(
    r"\b(?:not|no|instead|rather than|forget|scratch|drop|actually|after all|on second thought"
    r"|(?:it|that) (?:wasn't|isn't)|won't work|too early|too much|too late"
    r"|don't (?:think|want|need|have))\b",
    re.IGNORECASE,
)
_NOT = re.compile(
    r"\b(?:so |and |but |actually |okay )*(?:not|no|forget|scratch|drop|instead of|rather than"
    r"|(?:it|that) (?:wasn't|isn't)"
    r"|(?:i |we )?(?:really )?(?:don't|do not) (?:think we |actually )?(?:want|need)"
    r"(?: to have| to use)?)"
    r",? (?P<old>[^,.;:!?…]+)",
    re.IGNORECASE,
)
_USE = (
    r"(?:it's|it is|it was|let's (?:do|say|take|use|make it|go with|have|make)"
    r"|we (?:do|use|take|go with|send it|have)|use|make (?:it|that|them)|make|put it (?:in|on|into)"
    r"|take|say|go with|do|send it|you'll have it on|have it on|it gets|just)"
)
_PLACED = re.compile(
    rf"^(?:and |so |but |then |well )*(?:{_USE} )?(?P<new>[^,.;:!?…]+)", re.IGNORECASE
)
_INSTEAD = re.compile(rf"\b{_USE} (?P<new>[^,.;:!?…]+?),? instead\b(?! of)", re.IGNORECASE)
_HEADING = re.compile(r"\s*(?:the|now|okay)\b[^,.;:!?…]*[.:]\s*$", re.IGNORECASE)  # "The ad."
_CORRECTED = re.compile(
    rf"\s*(?:(?:actually|hmm|wait|no|sorry|okay|so)[, .…]+)+{_USE} (?P<new>[^,.;:!?…]+)",
    re.IGNORECASE,
)
_ARTICLE = re.compile(
    r"^(?:the|a|an|to|do|use|just|any|on|in|for|really|all|not|no),?\s+", re.IGNORECASE
)
# What a phrase ends before.
_ENDS = re.compile(
    r"\s+(?:after all|at all|any ?more|for (?:that|this|now|the)|because|that|which|with|will"
    r"|is|are|was|and|but|so|then|so that|when|if|in|on|at|to|by|against|from|before|either|here"
    r"|instead|today|tonight|now|every time)\b.*$",
    re.IGNORECASE,
)
_DAY = _set(
    """
    monday tuesday wednesday thursday friday saturday sunday today tomorrow tonight
    """
)  # Everyday words that are what is decided about, here.
_COUNTED = _set(
    """
    one two three four five six seven eight nine ten half hour day week month year hours days
    weeks months years go today tomorrow
    """
)
_MONTH = _set(
    """
    january february march april may june july august september october november december
    """
)


def _phrase(said: str) -> str:
    """The thing a piece of a sentence names: "a materialised view" of "a materialised view
    refreshed every hour"; "" when there is none."""

    said = said.strip(" -–—\"'“”")
    while (shorter := _ARTICLE.sub("", said)) != said:
        said = shorter
    said = _ENDS.sub("", said).strip()
    words = said.split()
    if not 0 < len(words) <= LONGEST:
        return ""
    return said


def _telling(phrase: str) -> list[str]:
    words = [word.casefold().replace("’", "'") for word in _WORD.findall(phrase)]
    return [word for word in words if word in _COUNTED or (len(word) > 1 and word not in COMMON)]


def _sentences(text: str) -> Iterator[tuple[int, str]]:
    start = 0
    for end in re.finditer(r"[.!?…]+[\"'”’)\]]*(?=\s)|\n+", text):
        yield start, text[start : end.end()]
        start = end.end()
    yield start, text[start:]


def _spoken_of(old: str, before: str) -> str:
    """``old`` as it was said before, when it was: the same telling words close together."""

    telling = _telling(old)
    if not telling:
        return ""
    folded = before.casefold().replace("’", "'")
    head = telling[-1]
    stem = head[:-1] if len(head) > 4 and head.endswith("s") else head
    if re.search(rf"(?<![\w]){re.escape(stem)}\w{{0,2}}(?![\w])", folded) is None:
        return ""
    # "I stop for three days. Not one day, three": nobody had said one.
    heard = set(_WORD.findall(folded))
    if any(word in _COUNTED and word not in heard for word in telling[:-1]):
        return ""
    return old


def _kind(word: str) -> str:
    word = word.casefold()
    if word in _DAY:
        return "day"
    if word in _MONTH:
        return "month"
    return ""


def changes(text: str) -> list[tuple[int, Change]]:
    """Each change of mind with where in ``text`` it is made, in order, no thing twice."""

    lines = list(_sentences(text))
    found: list[tuple[int, Change]] = []
    for index, (at, line) in enumerate(lines):
        if not _CUE.search(line.replace("’", "'")):
            continue
        before = text[:at]
        after = [one.replace("’", "'") for _, one in lines[index + 1 : index + 3]]
        for change in _in_line(line.replace("’", "'"), before, after):
            known = {one.old.casefold() for _, one in found}
            if change.old.casefold() not in known and _differ(change):
                found.append((at, change))
    return found


def _differ(change: Change) -> bool:
    old, new = set(_telling(change.old)), set(_telling(change.new))
    return bool(new) and not new <= old


def _in_line(line: str, before: str, after: list[str]) -> Iterator[Change]:
    placed, taken = _INSTEAD.search(line), False
    later = next(filter(None, map(_INSTEAD.search, after)), None)
    for match in _NOT.finditer(line):
        old = _phrase(match["old"])
        if not old or not _spoken_of(old, before):
            continue
        new = _phrase(placed["new"]) if placed else ""
        if not new:
            new = _beside(line, match, after[0] if after else "")
        if not new and later:
            new = _phrase(later["new"])
        if new:
            taken = True
            yield Change(old, new)
    lacking = re.search(r"\bdon't have (?P<old>[^,.;:!?…]+)", line, re.IGNORECASE)
    if not taken and lacking and later:
        old, new = _phrase(lacking["old"]), _phrase(later["new"])
        if old and new and _spoken_of(old, before):
            yield Change(old, new)
            return
    placed = placed or _CORRECTED.match(line)
    if taken or not placed:
        return
    # "Let's say Thursday instead", "Actually no, let's do Thursday": of the last of its kind.
    new = _phrase(placed["new"])
    kind = _kind(new.split()[-1]) if new else ""
    if kind:
        words = _WORD.findall(before + " " + line[: placed.start()])
        old = next((word for word in reversed(words) if _kind(word) == kind), "")
        if old:
            yield Change(old, new)


def _beside(line: str, match: re.Match[str], following: str) -> str:
    """What takes the place of what ``match`` takes back: before it ("two weeks, not one"), after
    it ("not Redis, use Postgres"), or at the start of the next sentence."""

    after = line[match.end() :].lstrip()
    if after[:1] in {",", ";", ":"}:
        placed = _PLACED.match(after[1:].lstrip())
        if placed and (new := _phrase(placed["new"])) and _names_a_thing(placed.group(), new):
            return new
    ahead = line[: match.start()].rstrip()
    if ahead.endswith(",") and re.match(r"(?:not|instead|rather)\b", match.group(), re.IGNORECASE):
        clause = re.split(r"[,;:]", ahead[:-1])[-1].strip()
        placed = re.search(rf"\b{_USE} (?P<new>.+)$", clause, re.IGNORECASE)
        said = placed["new"] if placed else clause
        new = _phrase(re.sub(r"^(?:and|so|but|then|well|no)\s+", "", said, flags=re.I))
        if new and not _CUE.search(clause):  # "So on second thought, not an index."
            return new
    if re.fullmatch(r"[\s.!…]*", after) and following and not _HEADING.match(following):
        placed = _PLACED.match(following.strip())
        if placed and (new := _phrase(placed["new"])) and _names_a_thing(placed.group(), new):
            old = _telling(_phrase(match["old"]))
            if not set(old) & set(_telling(new)):
                return new
    return ""


_VERBS = _set(
    """
    i we you he she they it that this there nobody everybody people if when because who what how
    have has had can could should would will don't didn't it's that's
    """
)


def _names_a_thing(clause: str, new: str) -> bool:
    words = clause.casefold().split()
    first = new.casefold().split()[0]
    return (
        first not in _VERBS
        and bool(_telling(new))
        and (
            clause.casefold().strip().startswith(first) or words[0] not in _VERBS or len(words) < 8
        )
    )
