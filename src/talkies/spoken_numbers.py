"""Numbers that a recogniser left in words, written as digits where a developer means a number:
"port eighty eighty" -> port 8080, "python three point twelve" -> python 3.12, "two hundred
milliseconds" -> 200 milliseconds.

Parakeet writes most of these as digits by itself, and now and then the same phrase in words.
This finishes its work and goes no further. A number is changed beside something that takes one (a
port, a version, a line, a model's name, a technical unit), or when it is said as only a written
number is read out ("fifty four thirty two", "nineteen eighty four"). "Twenty people", "a hundred
times", "her late thirties" and "half past four, four thirty" stay as they were said. So do a
price, a score and a height, which are two numbers ("sixty two fifty", "twenty one fourteen",
"five ten"): with nothing beside it, a pair is written only as a year, or a port or a resolution
everybody knows.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from .project_terms import one_of

_WORDS = (
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen"
    " sixteen seventeen eighteen nineteen"
)
_ONES = {word: value for value, word in enumerate(_WORDS.split())}
SPOKEN_DIGITS = {w: str(n) for w, n in _ONES.items() if n < 10} | {"oh": "0"}
_ROUND = "twenty thirty forty fifty sixty seventy eighty ninety"
_TENS = {word: 10 * value for value, word in enumerate(_ROUND.split(), start=2)}
_SCALES = {"thousand": 1_000, "million": 1_000_000, "billion": 1_000_000_000}
_COUNT = {**_ONES, **_TENS}
_NUMBER_WORDS = {*_COUNT, *_SCALES, "hundred", "point", "oh", "and"}

_TOKEN = re.compile(r"[A-Za-z0-9][\w'’.]*(?<!\.)|[^\w\s]")

# ---- what takes a number -------------------------------------------------------------------------

# Straight after these: "port eighty eighty", "line two hundred and forty".
_LABELS = one_of(
    "port ports localhost version versions line lines issue issues ticket pr mr status http https"
    " error code exit rfc sha aes rsa utf sha- release build python node nodejs java php ruby perl"
    " swift kotlin rust typescript ecmascript postgres postgresql mysql redis mongodb sqlite react"
    " angular vue django rails laravel nuxt vite webpack electron flutter ubuntu debian"
    " fedora android ios ipados macos windows iphone pixel galaxy xcode chrome firefox safari cuda"
    " pytorch tensorflow gpt claude opus sonnet haiku fable gemini llama qwen mistral kimi glm"
    " deepseek grok gemma phi whisper parakeet rtx gtx rx geforce radeon ryzen epyc xeon esp stm"
    " raspberry"
)
# These are followed by nothing but their number. After any other a plain count must end the
# clause: "ask Claude forty different ways", "windows ten feet high".
_STRICT = one_of("port ports localhost version rfc sha sha- aes rsa utf http https")
_PAIRED = {("pull", "request"), ("merge", "request"), ("exit", "code"), ("status", "code")}
_BETWEEN = one_of("number no is of to at was")  # "port number eighty eighty", "exit code of ..."

# Set to a number: "the timeout to thirty". It must end there, or go on in another clause.
_SETTINGS = one_of(
    "timeout limit size width height depth length count padding margin threshold retries workers"
    " replicas epochs steps seed temperature concurrency max min maximum minimum offset index"
    " capacity quota delay interval ttl zoom opacity radius resolution batch budget"
)
_GOES_ON = one_of(
    "and so then but instead for in on if when please or because unless while with as which that"
    " first now again too only is was has does throws fails says"
)

# Straight before these: "two hundred milliseconds".
_UNITS = one_of(
    "milliseconds millisecond ms microseconds nanoseconds bytes byte kilobytes kilobyte megabytes"
    " megabyte gigabytes gigabyte terabytes terabyte kb mb gb tb gigs megs bits bit kilobits"
    " megabits gigabits pixels pixel px rem dpi fps rpm hertz hz kilohertz khz megahertz mhz"
    " gigahertz ghz tokens token threads cores epochs qps rps"
)
_TIMES = one_of("seconds second minutes minute hours hour days day")  # after a setting only

# Straight after a number read out in pieces: "the eighty eighty port", "a four oh four error".
_LABELLED = one_of("port error errors response status pr prs issue ticket model series build line")
_ANSWERS = one_of("error status response")  # of a web server: one of them, not five hundred
# Read out in two pieces, and known without a word beside them. Any other pair may be a price
# ("sixty two fifty") or a score ("twenty one fourteen").
_KNOWN = one_of("8080 9090 8443 5432 5173 3306 6379 1080 1440 2160")
# As wide or as high as screens and pictures are. "Her height is five ten" is no such number.
_MEASURES = one_of("size width height depth length")
_SCREENS = _KNOWN | one_of(
    "128 256 320 360 480 512 640 720 768 800 1024 1280 1366 1536 1920 2048 2560 3840 4096"
)
# A pair before these is as often a price with its cents ("sixty two fifty dollars").
_MONEY = one_of("dollars euros pounds rupees yen yuan francs pesos kronor cents pence bucks quid")
# Of a pair these make one number: "fifteen fifty five tons".
_AMOUNTS = _UNITS | one_of(
    "tons tonnes kilos kilograms grams ounces litres liters gallons miles kilometres kilometers"
    " metres meters feet yards acres hectares watts kilowatts volts calories"
)
_CAPITAL_ANYWAY = one_of(
    "i i'm i've i'll i'd monday tuesday wednesday thursday friday saturday sunday january february"
    " march april may june july august september october november december"
)
# Before a pair, a price or a score: not even "twenty fourteen" is a year then, but for "the total
# for twenty twenty six".
_PRICED = one_of("cost price bill ticket fee total")
_PAID_OR_WON = _PRICED | one_of(
    "paid pay costs spent charged priced comes lunch dinner breakfast coffee won win lost lose beat"
    " score scored scores leading"
)
_IN_A_YEAR = one_of("in since year")
_CLOCK = one_of("at by until till around before after about past from is it's its was")
_HOURS = one_of("am pm a.m p.m o'clock")


@dataclass(slots=True)
class _Word:
    text: str
    start: int
    end: int
    joined: bool  # to the word before by spaces or a hyphen only, so in the same breath

    @property
    def key(self) -> str:
        return self.text.casefold()


@dataclass(slots=True)
class _Number:
    first: int  # its words, from and up to
    last: int
    digits: str
    kind: str  # "count" (two hundred), "pairs" (eighty eighty, four oh four) or "version"


def write_numbers(text: str) -> str:
    """The text with the numbers a developer reads as digits written so."""

    lowered = text.casefold()
    if not any(word in lowered for word in (*_ONES, *_TENS, "hundred", "thousand")):
        return text
    words = _words(text)
    numbers = _numbers(words)
    out: list[str] = []
    position = 0
    for group in _groups(words, numbers):
        if not _is_meant(words, group):
            continue
        for number in group:
            out.append(text[position : words[number.first].start])
            out.append(_grouped(number, words))
            position = words[number.last - 1].end
    return "".join(out) + text[position:]


def number_at(text: str, start: int) -> tuple[str, int, bool] | None:
    """The whole number that begins at ``start``, in words or in digits ("three thousand",
    "3,000"): its digits, where it ends, and whether the word after it is what it counts."""

    piece = text[start : start + 80]
    if written := re.match(r"\d{1,3}(?:,\d{3})+(?![\d,.]*\d)|\d+(?![\w]|[.,:]\d)", piece):
        words = _words(piece[written.end() :])
        digits, end, after = written.group().replace(",", ""), written.end(), words[:1]
    else:
        words = _words(piece)
        number = _read(words, 0) if words and not words[0].start else None
        if number is None or number.kind == "version":
            return None
        digits, end, after = number.digits, words[number.last - 1].end, words[number.last :]
    counted = bool(after) and after[0].joined and _counts(after[0].key)
    return digits, start + end, counted


_HOST_PORT = re.compile(r"\b(?:localhost|\d{1,3}(?:\.\d{1,3}){3}) colon ", re.IGNORECASE)


def write_ports(text: str, *, join: bool) -> str:
    """ "Localhost colon three thousand" -> "localhost:3000", before "colon" is a mark with a
    space after it. Without ``join`` only the number is written and "colon" stays, for the code
    rules to join with the path that follows."""

    out: list[str] = []
    position = 0
    for match in _HOST_PORT.finditer(text):
        number = number_at(text, match.end())
        if number is None or number[2] or not 2 <= len(number[0]) <= 5:
            continue  # "localhost colon twenty users saw it"
        host = match.group()[: -len(" colon ")] + ":" if join else match.group()
        out.append(text[position : match.start()] + host + number[0])
        position = number[1]
    return "".join(out) + text[position:]


def _words(text: str) -> list[_Word]:
    words: list[_Word] = []
    end = 0
    for match in _TOKEN.finditer(text):
        between = text[end : match.start()]
        if match.group() == "-" and words and not between:
            # "eighty-five", "forty-seven": the hyphen only joins.
            follows = text[match.end() : match.end() + 1]
            if words[-1].key in _TENS and follows.isalpha():
                end = match.end()
                continue
        words.append(_Word(match.group(), *match.span(), "\n" not in between))
        end = match.end()
    return words


def _numbers(words: list[_Word]) -> list[_Number]:
    found = []
    index = 0
    while index < len(words):
        number = _read(words, index)
        if number is None:
            index += 1
        else:
            found.append(number)
            index = number.last
    return found


def _read(words: list[_Word], first: int) -> _Number | None:
    """The number said from ``first`` on, as far as it goes; None when there isn't one, or when
    it can't be told how it is written."""

    if words[first].key not in _COUNT:
        return None
    last = first + 1
    while last < len(words) and words[last].joined and words[last].key in _NUMBER_WORDS:
        last += 1
    while words[last - 1].key in ("and", "point", "oh"):
        last -= 1
    keys = [word.key for word in words[first:last]]
    if "point" in keys:
        parts = " ".join(keys).split(" point ")
        written = [_said_digits(part.split()) for part in parts]
        if None in written or any("and" in part.split() for part in parts):
            return None
        return _Number(first, last, ".".join(map(str, written)), "version")
    if {"hundred", "and", *_SCALES} & set(keys):
        if (value := _counted(keys)) is not None:
            return _Number(first, last, str(value), "count")
        # "Twenty and thirty" are two numbers: the first by itself.
        if "and" not in keys:
            return None
        last = first + keys.index("and")
        keys = keys[: keys.index("and")]
        if {"hundred", *_SCALES} & set(keys):
            value = _counted(keys)
            return None if value is None else _Number(first, last, str(value), "count")
    digits = _said_digits(keys)
    if digits is None:
        return None
    single = len(keys) == 1 or (len(keys) == 2 and keys[0] in _TENS and 0 < _ones(keys[1]) < 10)
    return _Number(first, last, digits, "count" if single else "pairs")


def _ones(word: str) -> int:
    return _ONES.get(word, 0)


def _said_digits(keys: list[str]) -> str | None:
    """Said piece by piece: "eighty eighty" -> 8080, "four oh four" -> 404, "one two three"."""

    if not keys or "hundred" in keys or not _SCALES.keys().isdisjoint(keys):
        return None
    out = ""
    index = 0
    while index < len(keys):
        word = keys[index]
        if word == "oh":
            out += "0"
        elif word in _TENS and index + 1 < len(keys) and 0 < _ones(keys[index + 1]) < 10:
            out += str(_TENS[word] + _ones(keys[index + 1]))
            index += 1
        elif word in _COUNT:
            out += str(_COUNT[word])
        else:
            return None
        index += 1
    return out


def _counted(keys: list[str]) -> int | None:
    """Said as a quantity: "two hundred and forty" -> 240, "fifty two hundred" -> 5200. None
    when the words don't add up to one ("hundred" twice, "forty twenty hundred")."""

    total = group = 0
    room = 10**12  # what may still be added must be smaller
    index = 0
    while index < len(keys):
        word = keys[index]
        if word == "and":
            # Only within a number: "two hundred and forty", not "twenty and thirty".
            if keys[index - 1] not in ("hundred", *_SCALES):
                return None
        elif word == "hundred":
            if not 0 < group < 100 or group % 100 == 0:
                return None
            group *= 100
        elif word in _SCALES:
            if not group or _SCALES[word] >= room:
                return None
            room = _SCALES[word]
            total += group * room
            group = 0
        elif word in _TENS:
            if group % 100:
                return None
            group += _TENS[word]
        elif word in _ONES:
            value = _ONES[word]
            if value >= 10 and group % 100 or value < 10 and group % 10 or group % 100 in (10,):
                return None
            group += value
        else:
            return None
        index += 1
    return total + group


def _groups(words: list[_Word], numbers: list[_Number]) -> list[list[_Number]]:
    """Numbers that stand or change together: "lines forty to sixty", "ten or twenty pixels"."""

    groups: list[list[_Number]] = []
    for number in numbers:
        before = groups[-1][-1] if groups else None
        if (
            before is not None
            and number.first == before.last + 1
            and words[before.last].key in ("to", "or", "and", "by", "through", "-", "–")
            and words[number.first].joined
        ):
            groups[-1].append(number)
        else:
            groups.append([number])
    return groups


def _is_meant(words: list[_Word], group: list[_Number]) -> bool:
    """Whether what stands beside the numbers takes digits."""

    first, last = group[0].first, group[-1].last
    after = words[last].key if last < len(words) and words[last].joined else ""
    following = words[last + 1].key if after and last + 1 < len(words) else ""
    if after == "and" and following in ("a", "half"):
        return False  # "two and a half"
    kinds = {number.kind for number in group}
    read_out = kinds & {"pairs", "version"}
    # "The Postgres one", "the issues one by one", "two threads": a count under ten is seldom
    # a label, and reads as well in words where it is.
    if not read_out and all(int(number.digits) < 10 for number in group):
        return False
    before = [word.key for word in words[max(0, first - 4) : first]]
    if not words[first].joined:
        before = []
    spoken = [word.key for word in words[first:last]]
    if len(spoken) == 2 and spoken[0] == spoken[1] and 0 < _ones(spoken[0]) < 10:
        # "I need one one line of code" is a stumble; "port five five" is not.
        return bool(_label(before, kinds))
    if after in _UNITS:
        return True
    if after in _ANSWERS and len(group) == 1 and spoken[-1] == "hundred" and len(spoken) == 2:
        return _ones(spoken[0]) in range(1, 6)  # "a five hundred error"
    ends = not after or not after[0].isalpha() or after in _GOES_ON
    label = _label(before, kinds)
    if label == "ticket" and before[-1] in ("is", "was") and before[-2] == "ticket":
        label = ""  # "the ticket was eighteen fifty": what it cost, perhaps
    if label:
        # "Line forty of the parser", but not "Python twenty times" or "version ten people use".
        of_it = label.startswith("line") and after == "of"
        if read_out or ends or of_it or (label in _STRICT and not _counts(after)):
            return True
    if _set_to(before):
        if kinds == {"pairs"} and before[-2] in _MEASURES:
            feet = len(spoken) == 2 and _ones(spoken[0]) in range(3, 8) and _ones(spoken[1]) < 12
            if feet or before[-1] != "to":  # "the height to five ten", "the size is ten twelve"
                return ends and all(number.digits in _SCREENS for number in group)
        return ends or after in _TIMES
    if len(group) == 1 and kinds == {"version"}:
        # Three parts, or "three point twelve": no decimal is said so.
        whole, *rest = group[0].digits.split(".")
        return len(rest) > 1 or (_teen_after_point(spoken) and whole != "0")
    if len(group) > 1:
        return False
    if kinds == {"pairs"}:
        if after in _LABELLED:
            return True
        if after in _MONEY:
            return False
        clock = (before and before[-1] in _CLOCK) or after in _HOURS
        counting = _counts(after) and group[0].digits[:2] == "20"
        if counting or (clock and len(group[0].digits) < 4) or not _read_out(spoken):
            return False
        street = after != "" and words[last].text[0].isupper() and after not in _CAPITAL_ANYWAY
        beside = after in _AMOUNTS or (street and not _paid_or_won(before))
        return beside or _known(spoken, group[0].digits, before)
    # "The Radeon fifty two hundred", "it is a fifty two hundred": a model, not a quantity.
    if spoken[-1] == "hundred" and len(spoken) > 2 and before:
        named = words[first - 1].text[:1].isupper() and first > 1 and words[first - 1].joined
        return (named and not _counts(after)) or (before[-1] in ("a", "the") and ends)
    return False


def _read_out(spoken: list[str]) -> bool:
    """Whether these words are how a written number is read out, and nothing else: not a time
    ("four thirty"), a guess ("twenty thirty people"), "fifty fifty" or counting aloud."""

    if len(spoken) == 3 and spoken[1] == "oh":
        return 0 < _ones(spoken[0]) < 10 and 0 < _ones(spoken[2]) < 10  # four oh four
    pieces: list[int] = []
    for word in spoken:
        if 0 < _ones(word) < 10 and pieces and pieces[-1] in _TENS.values():
            pieces[-1] += _ones(word)
        else:
            pieces.append(_COUNT.get(word, 0))
    if len(pieces) != 2 or pieces[1] < 10:
        return False
    first, second = pieces
    if first < 13 and second < 60:  # a time of day
        return False
    if first == second:  # said twice, but for the ports everybody has
        return first in (80, 90)
    if first + second == 100:  # "sixty forty"
        return False
    if second in (95, 99) and first not in (18, 19, 20):  # "fourteen ninety nine": a price
        return False
    # "Fifteen seventeen people" is a guess, "twenty twenty six" a year.
    return not 0 < second - first <= 10 or (first == 20 and second % 5 != 0)


def _known(spoken: list[str], digits: str, before: list[str]) -> bool:
    """Whether a pair with nothing beside it is one number all the same: "four oh four", a year,
    or a port or a resolution everybody has."""

    if spoken[1] == "oh" or digits in _KNOWN:
        return True
    if len(digits) != 4:
        return False
    if before and before[-1] in _IN_A_YEAR:
        return digits < "2100"
    return digits[:2] in ("18", "19", "20") and not _paid_or_won(before)


def _paid_or_won(before: list[str]) -> bool:
    if before[-1:] in (["up"], ["down"]):  # "we were up twenty eighteen"
        return True
    year = before[-1:] in (["for"], ["from"]) and not _PRICED.isdisjoint(before[-2:])
    return not year and not _PAID_OR_WON.isdisjoint(before)


def _label(before: list[str], kinds: set[str]) -> str:
    """The label that ends just before: "port", "port number", "exit code of", or ""."""

    sure = kinds <= {"version", "pairs"}
    for back in range(1, 3):
        if len(before) < back or any(
            word not in _BETWEEN for word in before[len(before) - back + 1 :]
        ):
            return ""
        label = before[-back]
        if tuple(before[-back - 1 : len(before) - back + 1]) in _PAIRED:
            return "request"
        if label in _LABELS and (back == 1 or sure or label in ("port", "version", "status")):
            # "The issue is twenty of them", "windows to ten": a link needs a sure number.
            return label
    return ""


def _set_to(before: list[str]) -> bool:
    """ "... the batch size to", "max retries is"."""

    return len(before) > 1 and before[-1] in ("to", "is", "at") and (before[-2] in _SETTINGS)


def _counts(after: str) -> bool:
    """Whether the word after a number is what it counts: "people", "times"."""

    return after in ("people", "percent", "more", "of") or (
        len(after) > 3
        and after.endswith("s")
        and after not in ("does", "this", "yes", "was", "has")
    )


def _teen_after_point(keys: list[str]) -> bool:
    after = keys[keys.index("point") + 1 :]
    return after[0] in _TENS or _ones(after[0]) >= 10


def _grouped(number: _Number, words: list[_Word]) -> str:
    """The digits, with commas in a large quantity ("200,000 tokens") but not in a label's."""

    follows = words[number.last].key if number.last < len(words) else ""
    if number.kind == "count" and len(number.digits) > 4 and follows in _UNITS:
        return f"{int(number.digits):,}"
    return number.digits
