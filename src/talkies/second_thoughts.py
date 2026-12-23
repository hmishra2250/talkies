"""Where a long dictation takes something back: "let's use Redis", and further on "no, Postgres".

Whoever reads the dictation later, an agent above all, must not act on what was taken back. So this
finds the sentence that said it first and the one that takes it back; the card shows both, and the
speaker says with one key whether the first is left out (look_over.py, web/js/look.js). Nothing is
left out by itself, and nothing in the text is changed.

No model. A sentence turns ("actually", "scratch", "too many", "on second thought"), what it turns
against was asked for before, and it names it: by its word, by a number or a day of the same kind,
or as "that". The rules were set on invented dictations (tests/fixtures/rambles, tuned_*.txt and
mind_tuned.txt) and tried on others (mind_held.txt); how many they find is in docs/guide.md.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass

from .blocks import COMMON, _stem
from .terms import _set


@dataclass(frozen=True, slots=True)
class Change:
    """The speaker changed their mind. Sentences by their numbers."""

    old: tuple[int, ...]  # what was taken back: said first, and still there
    new: tuple[int, ...]  # where it is taken back, and what takes its place


_WORD = re.compile(r"[^\W_][\w'’.+#/-]*[\w+#]|\w")

_DAYS = _set("monday tuesday wednesday thursday friday saturday sunday tomorrow tonight")
_MONTHS = _set(
    """
    january february march april june july august september october november december
    """
)
_NUMBERS = _set(
    """
    one two three four five six seven eight nine ten eleven twelve fifteen twenty thirty forty
    fifty sixty seventy eighty ninety hundred thousand half once twice
    """
)
_SPANS = _set("minute hour day week month year night morning midnight noon")
_OFTEN = _set("hourly daily weekly monthly yearly never always")

_LEAD = (
    r"^[\s\"“]*(?:(?:okay|ok|so|and|but|then|well|oh|ah|also|now|right|yeah|please"
    r"|for [^,.]{3,30},)"
    r"[\s,.…]+)*"
)
# Something is asked for or decided.
_ASKS = re.compile(
    r"\b(?:let's|let us|i want|(?:i|we)'d (?!been|gone|never|\w+ed\b)\w+|i would|i need|we need"
    r"|we should|we could|(?:i|we)(?:'ll| will) \w+|it should|they should|should be"
    r"|i think (?:we|it|all)|i(?:'m| am| was) (?:going to|thinking|gonna)|i was|really wanted"
    r"|the obvious thing|has to|have to|can (?:do|be|go|take|have|stay)|must"
    r"|my (?:first |own )?(?:idea|plan|guess|thought)"
    r"|the (?:simple |easy |obvious )?(?:idea|plan|way) is)\b",
    re.IGNORECASE,
)
_DOES = (
    r"(?:use|put|make|add|send|show|run|cut|call|name|rename|move|change|replace|remove|take|keep"
    r"|give|set|write|do|start|begin|build|create|split|resize|cache|retry|try|colou?r|group|store"
    r"|save|load|open|close|turn|switch|go|book|order|buy|ship|publish|merge|round|sort|limit"
    r"|allow|let|have|only|just|leave|drop|delete|test|check|ask|tell|bring|wait|log|print|sign)"
)
_ORDERS = re.compile(rf"{_LEAD}{_DOES}\b(?! (?:me|you|sure)\b(?! (?:a|the|one)))", re.IGNORECASE)
# A thing wanted, by itself: "A checkbox for the terms.", "Weekly, an hour each."
_THING = re.compile(
    rf"{_LEAD}(?:a|an|every|weekly|daily|monthly|python|{'|'.join(sorted(_NUMBERS - {'half'}))})\b",
    re.IGNORECASE,
)

# The speaker turns: said at the start of a sentence, or anywhere in it.
_TURNS = re.compile(
    r"^[\s\"“]*(?:(?:okay|ok|so|and|but|oh|ah|well|yeah)[\s,.…]+)*"
    r"(?:actually|no[,.…]|no wait|wait|hang on|hold on|hmm|on (?:second thoughts?|reflection)"
    r"|thinking about it|come to think|although|you know what|sorry|never ?mind|scratch|forget"
    r"|rather than|instead of|back to|let me think|i take)",
    re.IGNORECASE,
)
_TURNS_IN = re.compile(
    r"\b(?:on second thoughts?|on reflection|after all|now that i think|i take (?:that|it) back"
    r"|scratch (?:that|the)|instead(?! of)|though[.!]?$|i'd rather(?! .* than)|changed my mind"
    r"|no,? wait)\b|, no[,.]",
    re.IGNORECASE,
)
# What speaks against a thing.
_DOUBTS = re.compile(
    r"\b(?:too (?!small to|big to)\w+|won't (?:work|do|help|like)|will not (?:work|like|help)"
    r"|not sure about|a pain|a trap|a mistake|dangerous|is taken|a holiday|says? nothing"
    r"|nobody will|(?:don't|doesn't|do not) need|could be anybody|go(?:es)? to die|have doubled"
    r"|a bad idea|not going to work|can't do|cannot do|the problem with|better|don't have (?!to)"
    r"|(?:it|that) wasn't|means a different|won't)\b",
    re.IGNORECASE,
)
# What may speak against one, when its word comes back in the same sentence.
_GRUMBLES = re.compile(
    r"n't\b|\b(?:not|nobody|never|too|breaks?|fails?|away|less than|hard|slow|expensive|ugly"
    r"|risky|wrong|problem|trouble|hate|annoying|confusing|means|cannot)\b",
    re.IGNORECASE,
)
# "Twelve, then.", "Four workers."
_VALUE = re.compile(rf"{_LEAD}(?:make (?:it|that|them) )?[^,.;:!?]+(?:,? then\b[^.]*)?[.!]?$", re.I)
# "scratch the headings", "so no island", "not Redis", "instead of a drawing"
_NAMES_IT = re.compile(
    r"\b(?:forget(?: about)?|scratch|never ?mind|not|no|instead of|rather than"
    r"|(?:it|that) (?:wasn't|isn't)|(?:don't|do not) (?:think we |actually |really )?(?:want|need)"
    r"(?: to have| to use)?|i take (?:that|it) back about),? (?P<old>[^,.;:!?…]+)",
    re.IGNORECASE,
)
_WITHDRAWS = re.compile(
    r"\b(?:forget(?: about)?|scratch|never ?mind|so not?|after all|i take (?:that|it) back)\b"
    r"|\b(?:we|i) (?:don't|do not) (?:want|need)\b",
    re.IGNORECASE,
)
_THAT = re.compile(
    r"^[\s\"“]*(?:(?:no|oh|okay|actually|wait|sorry|hmm|ah)[\s,.…]+)*"
    r"(?:scratch that|forget (?:that|it)\b(?! )|never ?mind(?: that)?[.,]|i take (?:that|it) back"
    r"[.,]|no,? not that|strike that)",
    re.IGNORECASE,
)
_AS_IT_WAS = re.compile(
    r"\b(?:leave|keep) (?P<old>.+?) (?:as (?:it|they) (?:is|was|are|were))\b", re.I
)
# "Plain React state is fine for that.", "A plain file will do."
_SETTLES = re.compile(
    r"\b(?:is|are) (?:fine|enough|plenty|better)\b|\b(?:will|would) (?:do|be better)\b"
    r"|\bdoes (?:it|the same|the job)\b",
    re.IGNORECASE,
)
# "So not weekly, every two weeks.", "..., so make it Go"
_PLACED = re.compile(
    rf"(?:^|[,.;…:] *|\b(?:so|then|and) )(?:(?:it's|it is|it was|that's) |{_DOES}\b"
    r"|(?:a|an|one|two|three|four|five|six|ten|every|in|on|at) \w)",
    re.IGNORECASE,
)


@dataclass(slots=True)
class _Line:
    text: str
    words: list[str]
    stems: frozenset[str]  # its telling words, without endings
    values: frozenset[tuple[str, str]]  # its numbers, days and spans: (kind, value)
    wants: bool  # something is asked for in it
    asks: bool  # ... or it is a thing, or a number, by itself: "A checkbox for the terms."


def _kind(word: str) -> str:
    if word in _DAYS:
        return "day"
    if word in _MONTHS:
        return "month"
    if word in _NUMBERS or word.isdigit():
        return "number"
    if word in _OFTEN:
        return "often"
    if word.removesuffix("s") in _SPANS:
        return "span"
    return ""


def _read(text: str) -> _Line:
    text = text.replace("’", "'")
    said = re.sub(r"\bon second thoughts?\b", " ", text, flags=re.IGNORECASE)
    words = [word.casefold().removesuffix("'s") for word in _WORD.findall(said)]
    wants = bool(_ASKS.search(text) or _ORDERS.search(text))
    return _Line(
        text,
        words,
        frozenset(_stem(one) for one in words if len(one) > 1 and one not in COMMON),
        frozenset(_values(words)),
        wants,
        wants or bool(_THING.search(text)),
    )


def _values(words: list[str]) -> set[tuple[str, str]]:
    """The numbers, days and spans in it: "five hundred" is one, and not "a hundred"."""

    found, number = set(), []
    for word in [*words, ""]:
        kind = _kind(word)
        if kind == "number":
            number.append(word)
            continue
        if number:
            found.add(("number", " ".join(number)))
            number = []
        if kind:
            found.add((kind, word.removesuffix("s")))
    return found


def _of(said: str) -> set[str]:
    """The telling words of the thing a piece of a sentence names, its numbers too."""

    said = re.split(
        r"\s(?:because|that|which|when|if|and|but|for|in|on|at|to|with|is|are|was|either)\s", said
    )[0]
    words = [word.casefold().removesuffix("'s") for word in _WORD.findall(said)][:5]
    return {_stem(one) for one in words if (len(one) > 1 and one not in COMMON) or _kind(one)}


def changes(sentences: Sequence[str]) -> list[Change]:
    """Each change of mind in a dictation given sentence by sentence, in the order they are made."""

    lines = [_read(one) for one in sentences]
    often = Counter(stem for line in lines for stem in line.stems)
    found: list[Change] = []
    plain: list[bool] = []  # whether the words name what is taken back: "not Redis"
    for at, line in enumerate(lines):
        if found and at in found[-1].new:
            continue
        close = bool(found) and at - found[-1].new[-1] <= 3
        gone = {n for one in found for n in one.old}
        said = [n for n in range(at) if n not in gone or (close and n in found[-1].old)]
        # What took something back is itself taken back only further on.
        said = [n for n in said if not any(n in one.new and n >= at - 3 for one in found)]
        named = _named(line, lines, said)
        old = named or _taken_back(lines, at, often, [n for n in said if n not in gone])
        if not old:
            continue
        change = Change(tuple(sorted(old)), tuple(sorted({at, _instead(lines, at)})))
        if named and close and (set(found[-1].old) & old or not plain[-1]):
            found[-1], plain[-1] = change, True  # "Hmm, that won't help. So not an index."
        else:
            found.append(change)
            plain.append(bool(named))
    return found


def _turns(line: _Line) -> bool:
    return bool(_TURNS.search(line.text) or _TURNS_IN.search(line.text))


def _instead(lines: list[_Line], at: int) -> int:
    """The sentence with what takes its place: the one that turns, or one of the two after it."""

    if _alternative(lines[at], after=False):
        return at
    nexts = [one for one in range(at + 1, min(at + 3, len(lines)))]
    plain = [one for one in nexts if re.search(r"\binstead\b|^so make\b", lines[one].text, re.I)]
    return next((one for one in plain + nexts if _alternative(lines[one], after=True)), at)


def _alternative(line: _Line, *, after: bool) -> bool:
    """Whether it says what is to be done, and not only what isn't."""

    if after:
        heading = len(line.words) <= 3 and line.words[0] in {"the", "and"}
        then = re.match(r"\W*(?:\w+\W+){1,6}?then\W*$|\W*(?:better|rather)\b", line.text, re.I)
        return bool(line.asks or then or _SETTLES.search(line.text)) and not heading
    rest = _NAMES_IT.sub(" ", re.sub(r"\bon (?:second thoughts?|reflection)\b", "", line.text))
    return any(one.search(rest) for one in (_ASKS, _PLACED, _SETTLES))


def _taken_back(lines: list[_Line], at: int, often: Counter[str], earlier: list[int]) -> set[int]:
    """What the sentence at ``at`` takes back without a "not" before its name."""

    line = lines[at]
    asked = [one for one in earlier if lines[one].asks]
    if not asked:
        return set()
    turns, doubts = _turns(line), bool(_DOUBTS.search(line.text))
    if _THAT.search(line.text):  # "No, scratch that."
        return {asked[-1]} if asked[-1] >= at - 2 else set()
    kept = _AS_IT_WAS.search(line.text)
    if kept and turns:
        thing = _of(kept["old"])
        return {one for one in asked if thing and thing <= lines[one].stems}
    follows = at + 1 < len(lines) and _alternative(lines[at + 1], after=True)
    follows = follows or (turns and _instead(lines, at) != at)
    if re.search(r"\binstead\b(?! of)", line.text, re.IGNORECASE) and at:
        # "But a lighthouse, everyone does a lighthouse. Let's make it a radio station instead."
        before = lines[at - 1]
        if not before.wants and at - 1 in earlier:
            far = [one for one in earlier if one < at - 1]
            return (
                _of_its_kind(line, lines, asked)
                or _against(before, lines, [one for one in asked if one < at - 1], often)
                or _against(before, lines, far, often, least=1.0)
                or _against(line, lines, asked, often)
            )
    if doubts and (follows or _alternative(line, after=False)):
        return _against(line, lines, asked, often)
    forbids = re.match(rf"{_LEAD}(?:don't|do not|never|no|nothing)\b", line.text, re.IGNORECASE)
    if follows and not line.asks and not forbids and _GRUMBLES.search(line.text):
        far = [one for one in asked if one < at - 1]
        if found := _against(line, lines, far, often, least=1.0):
            return found
    if len(line.words) <= 5 and _VALUE.match(line.text):  # "Nine is too little. Twelve, then."
        found = _of_its_kind(line, lines, [one for one in earlier if one < at - 1])
        if found and lines[at - 1].values & {pair for one in found for pair in lines[one].values}:
            return found
    if turns:
        return _of_its_kind(line, lines, asked) or (
            _against(line, lines, asked, often) if follows or line.asks else set()
        )
    return _of_its_kind(line, lines, asked) if line.words[:1] == ["make"] else set()


def _named(line: _Line, lines: list[_Line], earlier: list[int]) -> set[int]:
    """What a "not Redis" or "forget the wizard" names, where it was asked for; or where it was
    first spoken of, when nobody asked for it in so many words."""

    turns, withdraws = _turns(line), bool(_WITHDRAWS.search(line.text))
    for match in _NAMES_IT.finditer(line.text):
        thing = _of(match["old"])
        telling = {one for one in thing if not _kind(one)}
        if not telling and not (thing and (turns or withdraws)):
            continue
        said = [
            one
            for one in earlier
            if thing <= lines[one].stems | {value for _kind_, value in lines[one].values}
        ]
        wanted = [one for one in said if lines[one].wants]
        if said and (turns or withdraws):
            return set(wanted or said[:1])
        if wanted and _alternative(line, after=False):
            return set(wanted)
        if wanted and re.match(rf"{_LEAD}no ", line.text, re.IGNORECASE):  # "No queue."
            return set(wanted)
    return set()


def _against(
    line: _Line, lines: list[_Line], asked: list[int], often: Counter[str], least: float = 0.5
) -> set[int]:
    """What was asked for in the words that are doubted now: the last that shares the most."""

    best, most = -1, 0.0
    for one in asked:
        both = lines[one].stems & line.stems
        worth = sum(1.0 / (often[stem] - 1) for stem in both if often[stem] > 1)
        worth += sum(1.0 for kind, _ in lines[one].values & line.values if kind != "span") * 0.8
        worth += sum(0.6 for kind, _ in lines[one].values & line.values if kind == "span")
        if worth and worth >= most:
            best, most = one, worth
    return {best} if most >= least else set()


def _of_its_kind(line: _Line, lines: list[_Line], asked: list[int]) -> set[int]:
    """ "Make that five times": the last number of the same thing, the last day, the last month."""

    for kind in ("day", "month", "number"):
        new = {value for one, value in line.values if one == kind}
        if not new:
            continue
        for one in reversed(asked):
            old = {value for other, value in lines[one].values if other == kind}
            if not old or old & new:
                continue
            same = _counted(lines[one]) & _counted(line)
            if line.words[0] == "make":  # "Make the batches a hundred"
                same = same or lines[one].stems & line.stems
            alone = len(line.words) <= 5 and line.words[-1] == "then"  # "Twelve, then."
            if kind != "number" or same or alone:
                return {one}
    return set()


def _counted(line: _Line) -> set[str]:
    """What its numbers count: "times" of "three times"."""

    return {
        _stem(after)
        for word, after in zip(line.words, line.words[1:], strict=False)
        if _kind(word) == "number" and not _kind(after)
    }
