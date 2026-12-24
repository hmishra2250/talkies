"""Where a long dictation takes something back: "let's use Redis", and further on "no, Postgres".

Whoever reads the dictation later, an agent above all, must not act on what was taken back. So this
finds the sentence that said it first and the one that takes it back; the card shows both, and the
speaker says with one key whether the first is left out (look_over.py, web/js/look.js). Nothing is
left out by itself, and nothing in the text is changed.

No model. A sentence turns ("actually", "scratch", "too many", "on second thought"), what it turns
against was asked for before, and it names it: by its word, by a number or a day of the same kind,
or as "that". The rules were set on invented dictations (tests/fixtures/rambles, tuned_*.txt and
mind_tuned*.txt) and tried on others (mind_held.txt); how many they find is in docs/guide.md.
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
    sure: bool = True  # False: it comes back to it and asks for something else, and says no more


_WORD = re.compile(r"[^\W_][\w'’.+#/-]*[\w+#]|\w")

_DAYS = _set("monday tuesday wednesday thursday friday saturday sunday tomorrow tonight")
_MONTHS = _set(
    """
    january february march april june july august september october november december
    """
)
_NUMBERS = _set(
    """
    one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen
    sixteen eighteen twenty thirty forty fifty sixty seventy eighty ninety hundred thousand
    half once twice
    """
)
_SPANS = _set("minute hour day week month year night morning midnight noon")
_OFTEN = _set("hourly daily weekly monthly yearly never always")

_LEAD = (
    r"^[\s\"“]*(?:(?:okay|ok|so|and|but|then|well|oh|ah|also|now|right|yeah|please"
    r"|(?:for|when|if|on|in|at|as) [^,.]{3,40},)"
    r"[\s,.…]+)*"
)
# Something is asked for or decided.
_ASKS = re.compile(
    r"\b(?:let's|let us|i want|(?:i|we)'d (?!been|gone|never|\w+ed\b)\w+|i would|i need|we need"
    r"|we should|we could|(?:i|we)(?:'ll| will) \w+|it should|they should|should be"
    r"|i think (?:we|it|all)|i(?:'m| am| was) (?:going to|thinking|gonna)|i was|really wanted"
    r"|the obvious thing|has to|have to|can (?:do|be|go|take|have|stay)|must"
    r"|the \w+ (?:can|should|could|will) \w+"
    r"|my (?:first |own )?(?:idea|plan|guess|thought)"
    r"|the (?:simple |easy |obvious )?(?:idea|plan|way) is)\b"
    # "We call them, the moment it happens.", and not "We run it today".
    r"|(?:^|[,.] |\bso |\band )we (?!.*\b(?:today|already|still|currently|at the moment)\b)"
    r"(?!are|were|have|had|met|got|went|did|do|can|said|saw|sent|left"
    r"|made|know|knew|think|thought|already|\w+ed\b)[a-z]+\b",
    re.IGNORECASE,
)
_VERB = _set(
    """
    accept add align allow animate answer ask attach begin block book bring build buy cache call
    change charge check choose clean close collapse colour color compress convert copy count create
    cut delete deploy describe disable do double download draw drop embed enable encrypt explain
    export extract fade filter find fix fold follow forward give go group grow have hide highlight
    hire hold host ignore import include increase index install invite just keep leave let limit
    link list load lock log look lower make mark measure meet merge migrate move name offer only
    open order paint parse pay pick plant play print publish pull push put raise read record
    redirect redo reduce refresh reject reload remove rename replace reset resize restart retry
    return round run save sell send set shorten show shrink sign skip slide sort split stack start
    stop store support swap switch take tell test throw track translate trim try turn update
    upgrade upload use validate wrap write
    """
)
_DOES = f"(?:{'|'.join(sorted(_VERB))}|wait(?= (?:a|for|until|one|two)))"
_ORDERS = re.compile(
    rf"(?:{_LEAD}|\bjust ){_DOES}\b(?! (?:me|you|sure)\b(?! (?:a|the|one)))", re.IGNORECASE
)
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
    r"|scratch (?:that|the)|instead(?! of)|though[.!]?$|i'd rather(?! .* than)"
    r"|changed my mind|no,? wait)\b|, no[,.]|^though\b",
    re.IGNORECASE,
)
# What speaks against a thing.
_DOUBTS = re.compile(
    r"\b(?:too (?!small to|big to)\w+|won't (?:work|do|help|like)|will not (?:work|like|help)"
    r"|not sure about|a pain|a trap|a mistake|dangerous|is taken|a holiday|says? nothing"
    r"|nobody will|(?:don't|doesn't|do not) need|could be anybody|go(?:es)? to die|have doubled"
    r"|a bad idea|not going to work|can't do|cannot do|the problem with|be better|don't have (?!to)"
    r"|(?:it|that) wasn't|means a different|won't)\b",
    re.IGNORECASE,
)
# What may speak against one, when its word comes back in the same sentence.
_GRUMBLES = re.compile(
    r"n't\b|\b(?:not|nobody|never|too|breaks?|fails?|gets? old|taken|away|less than|hard|slow"
    r"|expensive|ugly"
    r"|risky|wrong|problem|trouble|hate|annoying|confusing|means|cannot"
    r"|cheap|silly|odd|weird|stupid|useless|pointless|clumsy|bitten|sounds? like)\b",
    re.IGNORECASE,
)
# "Twelve, then.", "Four workers."
_VALUE = re.compile(rf"{_LEAD}(?:make (?:it|that|them) )?[^,.;:!?]+(?:,? then\b[^.]*)?[.!]?$", re.I)
# "scratch the headings", "so no island", "not Redis", "instead of a drawing"
_NAMES_IT = re.compile(
    r"\b(?:forget(?: about)?|scratch|never ?mind|not|no|instead of|rather than"
    r"|(?:it|that) (?:wasn't|isn't)|doesn't have to be|never"
    r"|(?:don't|do not) (?:think we |actually |really )?(?:want|need)"
    r"(?: to have| to use)?|i take (?:that|it) back about),? (?P<old>(?:(?! then\b)[^,.;:!?…])+)",
    re.IGNORECASE,
)
_WITHDRAWS = re.compile(
    r"\b(?:forget(?: about)?|scratch|never ?mind|so not?|then (?:there's )?no|after all"
    r"|doesn't have to be"
    r"|i take (?:that|it) back)\b"
    r"|\b(?:we|i) (?:don't|do not) (?:want|need)\b",
    re.IGNORECASE,
)
_THAT = re.compile(
    r"^[\s\"“]*(?:(?:no|oh|okay|actually|wait|sorry|hmm|ah)[\s,.…]+)*"
    r"(?:scratch that|forget (?:that|it)\b(?! )|never ?mind(?: that)?[.,]|i take (?:that|it) back"
    r"[.,]|no,? not that|strike that)",
    re.IGNORECASE,
)
# There is one of it: its name, its beginning, its end.
_ONCE = re.compile(
    r"(?:^|(?<=, ))(?:(?:call|name) (?:it|them)|(?:start|begin|end) with)\b", re.IGNORECASE
)
_STAYS = re.compile(r"\bthe (?P<old>\w+(?: \w+)?) stays?\b", re.IGNORECASE)
_OUT = re.compile(r"\b(?:throw|remove|delete|drop|sell|take .*out|get rid)\b", re.IGNORECASE)
_FORBIDS = re.compile(rf"{_LEAD}(?:don't|do not|never|not?|nothing)\b", re.IGNORECASE)
_STOPS = re.compile(rf"{_LEAD}(?:no|wait|hang on|hold on)[,.… ]", re.IGNORECASE)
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
    r"|(?:a|an|one|two|three|four|five|six|ten|every|in|on|at|by|as) \w)",
    re.IGNORECASE,
)


# "So we don't take it down."
_UNDOES = re.compile(
    r"\b(?:so|then|actually|no),? (?:(?:i|we|you|let's) )?(?:don't|do not|won't|will not|not)"
    r" (?P<old>[^,.;:!?…]+)",
    re.IGNORECASE,
)


@dataclass(slots=True)
class _Line:
    text: str
    words: list[str]
    stems: frozenset[str]  # its telling words, without endings
    pairs: frozenset[tuple[str, str]]  # any two words beside each other, not both of the smallest
    values: frozenset[tuple[str, str]]  # its numbers, days and spans: (kind, value)
    wants: bool  # something is asked for in it
    asks: bool  # ... or it is a thing, or a number, by itself: "A checkbox for the terms."


def _root(word: str) -> str:
    """ "skip" of "skipping" too."""

    stem = _stem(word)
    twice = len(stem) > 3 and stem[-1] == stem[-2] and stem[-1] not in "aeiouls"
    return stem[:-1] if twice else stem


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
        frozenset(_root(one) for one in words if len(one) > 1 and one not in COMMON),
        frozenset(
            pair for pair in zip(words, words[1:], strict=False) if not _TINY.issuperset(pair)
        ),
        frozenset(_values(words)),
        wants,
        wants or bool(_THING.search(text)) or _bare(words),
    )


_TINY = _set(
    """
    the a an of to in on at for with and or but that it is are was be i we you they this so do
    if as by not no don't it's that's there all one them what when can have has
    """
)


def _bare(words: list[str]) -> bool:
    """A few words without a verb: "As a CSV.", "Fourteen days.", "Every night at two." """

    return 1 < len(words) <= 6 and not _VERBS & set(words) and words[0] not in _OPENS


_VERBS = _set(
    """
    is are was were be been am it it's that that's there there's i i'm we we're they they're he
    she you has have had do does did don't doesn't didn't can can't could would will won't goes
    works came went said says
    """
)
_OPENS = _set(
    "the no not never same nothing nobody okay ok so then and but what who how why when if"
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
    return {_root(one) for one in words if (len(one) > 1 and one not in COMMON) or _kind(one)}


def changes(sentences: Sequence[str]) -> list[Change]:
    """Each change of mind in a dictation given sentence by sentence, in the order they are made."""

    lines = [_read(one) for one in sentences]
    often = Counter(stem for line in lines for stem in line.stems)
    found: list[Change] = []
    plain = False  # whether the last one names what is taken back: "not Redis"
    for at, line in enumerate(lines):
        last = found[-1] if found else None
        inside = last is not None and at in last.new
        if last and inside and last.sure:
            continue
        close = last is not None and at - last.new[-1] <= 3
        gone = {n for one in found for n in one.old if one.sure or not close or one is not last}
        # What took something back is itself taken back only further on.
        fresh = {n for one in found for n in one.new if n >= at - 3 and (one.sure or not close)}
        said = [n for n in range(at) if n not in fresh]
        again = [n for n in said if n not in gone or (close and last and n in last.old)]
        said = [n for n in said if n not in gone]
        named = _named(line, lines, again)
        sure = named or _taken_back(lines, at, often, said)
        before = [n for n in said if not (last and n in (*last.old, *last.new) and close)]
        old = sure or (set() if inside else _perhaps(lines, at, often, before))
        if not old:
            continue
        change = Change(tuple(sorted(old)), tuple(sorted({at, _instead(lines, at)})), bool(sure))
        # "Hmm, that won't help. So not an index.": the plainer one says it.
        if (
            last
            and close
            and sure
            and (not last.sure or (named and (not plain or named & {*last.old})))
        ):
            found[-1] = change
        else:
            found.append(change)
        plain = bool(named)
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
        then = r"\W*(?:\w+\W+){1,6}?then(?:\W*$|,)|\W*(?:better|rather)\b"
        then = re.match(then, line.text, re.IGNORECASE)
        return bool(line.asks or then or _SETTLES.search(line.text)) and not heading
    if re.search(r"\b(?:no|wait)\W*$", line.text, re.IGNORECASE):
        return False  # "And five workers, no, wait."
    rest = _NAMES_IT.sub(" ", re.sub(r"\bon (?:second thoughts?|reflection)\b", "", line.text))
    return any(one.search(rest) for one in (_ASKS, _PLACED, _SETTLES))


def _taken_back(lines: list[_Line], at: int, often: Counter[str], earlier: list[int]) -> set[int]:
    """What the sentence at ``at`` takes back without a "not" before its name."""

    line = lines[at]
    asked = [one for one in earlier if lines[one].asks]
    if not asked:
        return set()
    turns = _turns(line)
    # "If that's too big, mark the rows" doubts nothing.
    doubts = bool(_DOUBTS.search(re.sub(r"\bif [^,.;]*", " ", line.text, flags=re.IGNORECASE)))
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
                or _said_alike(line, lines, asked)
            )
    forbids = _FORBIDS.match(line.text)
    if doubts and not forbids and (follows or _alternative(line, after=False)):
        return _against(line, lines, asked, often)
    if len(line.words) <= 5 and _VALUE.match(line.text):  # "Nine is too little. Twelve, then."
        new, doubted = line.values, lines[at - 1].values - line.values - {("number", "one")}
        if {kind for kind, _ in new} & {kind for kind, _ in doubted} - {"span"}:
            for one in reversed([one for one in earlier if one < at - 1]):
                if lines[one].values & doubted:
                    return {one}
    if once := _ONCE.search(line.text):
        for one in reversed([one for one in asked if one < at - 1]):
            if once[0].casefold() in lines[one].text.casefold():
                return {one}
    short = len(line.words) <= 6 and (line.words[-1:] == ["then"] or line.words[:1] == ["so"])
    if short:  # "Friday at ten, then.", "So thirty seconds."
        return _of_its_kind(line, lines, asked)
    if _SETTLES.search(line.text) and (found := _of_its_kind(line, lines, asked)):
        return found  # "so seven days is enough"
    if turns:
        return _of_its_kind(line, lines, asked) or (
            _against(line, lines, asked, often) if follows or line.asks else set()
        )
    return _of_its_kind(line, lines, asked) if line.words[:1] == ["make"] else set()


def _perhaps(lines: list[_Line], at: int, often: Counter[str], earlier: list[int]) -> set[int]:
    """What may be taken back there: the speaker is asked."""

    line = lines[at]
    asked = [one for one in earlier if lines[one].asks]
    follows = at + 1 < len(lines) and _alternative(lines[at + 1], after=True)
    if stays := _STAYS.search(line.text):  # "Okay, the bikes stay until summer."
        out = [one for one in asked if _OUT.search(lines[one].text) and one < at - 1]
        return {one for one in out if _of(stays["old"]) & lines[one].stems}
    if re.match(r"so (?:an?|by|in|on|just|only) ", line.text, re.IGNORECASE):
        return _against(line, lines, [one for one in asked if one < at - 1], often, least=1.0)
    # "Dana can't do ten. Half past nine works for everyone."
    after = lines[at + 1].values if at + 1 < len(lines) else frozenset()
    for one in reversed(asked) if _GRUMBLES.search(line.text) else ():
        doubted = {pair for pair in lines[one].values & line.values if pair[0] != "span"}
        others = {kind for kind, _ in after - line.values}
        if one < at - 1 and doubted and others & {kind for kind, _ in doubted}:
            return {one}
    if _SETTLES.search(line.text):  # "The big one." and then "The small one is enough."
        which = re.search(r"\bthe (\w+) one\b", line.text, re.IGNORECASE)
        for one in reversed(earlier) if which else ():
            other = re.match(rf"{_LEAD}the (\w+) one\b", lines[one].text, re.IGNORECASE)
            if other and other[1].casefold() != which[1].casefold():
                return {one}
    if not asked or not follows or line.wants or _FORBIDS.match(line.text):
        return set()
    # It comes back to what was asked for, and then something else is asked for.
    far = [one for one in asked if one < at - 1]
    if not _GRUMBLES.search(line.text):
        far = [one for one in far if lines[one].wants or at - one < 5]
    if found := _against(line, lines, far, often, least=1.0, counted=False):
        return found
    if _STOPS.search(line.text):  # "Oh wait, then it jumps all the time. Keep the names."
        return {next((one for one in reversed(asked) if lines[one].wants), asked[-1])}
    return set()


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
            # "No accounts." and later "no accounts" are of one mind.
            and not any(thing <= _of(no["old"]) for no in _NAMES_IT.finditer(lines[one].text))
        ]
        wanted = [one for one in said if lines[one].wants]
        if said and (turns or withdraws):
            return set(wanted or [_about(lines, said[0], line)])
        if _alternative(line, after=False):
            wanted = wanted or [one for one in said if lines[one].asks]
        if wanted and _alternative(line, after=False):
            return set(wanted)
        if wanted and re.match(rf"{_LEAD}no ", line.text, re.IGNORECASE):  # "No queue."
            return set(wanted)
    if undone := _UNDOES.search(line.text):
        words = {word.casefold() for word in _WORD.findall(undone["old"])}
        if len(words) > 1:
            return {one for one in earlier if lines[one].wants and words <= set(lines[one].words)}
    return set()


def _about(lines: list[_Line], one: int, line: _Line) -> int:
    """ "There's a switch in the bar. Move it to the settings.": the second asks for it."""

    after = lines[one + 1] if one + 1 < len(lines) else None
    there = re.match(rf"{_LEAD}(?:there(?:'s| is| are)|we have|you get)\b", lines[one].text, re.I)
    asked = there and after is not None and after is not line and after.wants
    return one + 1 if asked and {"it", "them"} & set(after.words) else one


def _against(
    line: _Line,
    lines: list[_Line],
    asked: list[int],
    often: Counter[str],
    least: float = 0.5,
    *,
    counted: bool = True,
) -> set[int]:
    """What was asked for in the words that are doubted now: the last that shares the most."""

    best, most = -1, 0.0
    for one in asked:
        both = lines[one].stems & line.stems
        worth = sum(1.0 / (often[stem] - 1) for stem in both if often[stem] > 1)
        if counted:
            values = lines[one].values & line.values
            worth += sum(0.6 if kind == "span" else 0.8 for kind, _ in values)
        # "straight away" and "our own" are everyday words, but not twice by chance.
        worth += 0.6 * len(lines[one].pairs & line.pairs)
        if worth and worth >= most:
            best, most = one, worth
    return {best} if most >= least else set()


def _said_alike(line: _Line, lines: list[_Line], asked: list[int]) -> set[int]:
    """ "No, I'll go to Peter's instead": the last "I'll" before it."""

    who = next((word for word in line.words if word in _WHO), "")
    return next(({one} for one in reversed(asked) if who and who in lines[one].words), set())


_WHO = _set("i'll i'd we'll we'd let's we")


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
        "time" if _kind(after) or after == "seconds" else _root(after)
        for word, after in zip(line.words, line.words[1:], strict=False)
        if _kind(word) == "number" and _kind(after) in {"", "span"}
    }
