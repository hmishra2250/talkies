"""Run 11 formatter for Cohere Nano (protocol: docs/research/on-device-asr/nano-follow-up.md).

Ported from Run 11's harness/nano_format.py (candidate nano-full-c1) with the algorithm and the
dictionary unchanged: only the dictionary file's place (beside this file) and the line layout
differ. The dictionary is built from Princeton WordNet 3.0; its licence is WORDNET-LICENSE here.

It may only restore (H) a canonical spelling from an explicit dictionary, or (N) a digit form in an
unambiguous numeric context. Everything else is left exactly as the recognizer wrote it.

H  dictionary hyphen  "fine tune" -> "fine-tune" (hyphen_dict.json, from WordNet 3.0; the
   user's own Talkies dictionary is applied the same way when one is given). Adjective/adverb-only
   entries change only when the next word is a content word (a built-in mic; not "built in 2020").
N1 cardinal >= 10     "twenty four" -> "24", "one hundred twenty-eight" -> "128"
N2 currency           "two thousand dollars" -> "$2,000"; other currency words keep the word
N3 percent            "fifteen percent" -> "15%"
N4 technical unit     "two GB" -> "2 GB"
N5 decimal            "two point five" -> "2.5"
Never: a number written in capitals (TEN VAD), a run that is not one well-formed number (twenty
twenty, ten thirty, one two three), a leading zero/oh, ordinals (twenty first), a bare magnitude
(a hundred, thousand), numbers below ten outside N2-N5, spelled sequences, anything already in
digits. Signs and negation words stay.

format_text(text, dictionary=None) -> (new_text, [intervention, ...]); each intervention records the
rule ID, the original span, the new span and the character offset in the input. Talkies keeps only
how many there were, by rule: never the spans, which are the user's words.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

HERE = Path(__file__).resolve().parent
DICT_PATH = HERE / "hyphen_dict.json"

UNITS = {
    "zero": 0,
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
}
TEENS = {
    "ten": 10,
    "eleven": 11,
    "twelve": 12,
    "thirteen": 13,
    "fourteen": 14,
    "fifteen": 15,
    "sixteen": 16,
    "seventeen": 17,
    "eighteen": 18,
    "nineteen": 19,
}
TENS = {
    "twenty": 20,
    "thirty": 30,
    "forty": 40,
    "fifty": 50,
    "sixty": 60,
    "seventy": 70,
    "eighty": 80,
    "ninety": 90,
}
SCALES = {"thousand": 1_000, "million": 1_000_000, "billion": 1_000_000_000}
NUMBER_WORDS = set(UNITS) | set(TEENS) | set(TENS) | set(SCALES) | {"hundred"}
ORDINAL = re.compile(
    r"^(first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth|eleventh|"
    r"twelfth|\w+teenth|\w+tieth|hundredth|thousandth|millionth)$"
)
CURRENCY_SYMBOL = {"dollars": "$", "dollar": "$", "bucks": "$"}
CURRENCY_WORD = {"euros", "euro", "pounds", "rupees", "rupee", "yen", "cents", "cent"}
PERCENT = {"percent", "per cent"}
# measurement units only; count nouns (cores, GPUs, nodes) are style, not numeric context
TECH_UNITS = {
    "gb",
    "mb",
    "kb",
    "tb",
    "gig",
    "gigs",
    "gigabytes",
    "gigabyte",
    "megabytes",
    "megabyte",
    "terabytes",
    "terabyte",
    "kilobytes",
    "kilobyte",
    "ghz",
    "mhz",
    "khz",
    "hz",
    "ms",
    "milliseconds",
    "millisecond",
    "px",
    "fps",
    "dpi",
    "kg",
    "km",
    "cm",
    "mm",
    "mbps",
    "gbps",
    "kbps",
    "rpm",
}
_FUNCTION_NEXT_WORDS = """
a an the and or but nor so yet for of to in on at by up down off out over under
into onto from with without as is are was were be been being am do does did have has had it its
this that these those he she we they you i me him her us them my your our their his not no
how what when where who why which there here than then too very just if because while"""
FUNCTION_NEXT = set(_FUNCTION_NEXT_WORDS.split())

WORD = re.compile(r"[A-Za-z]+(?:[-'][A-Za-z]+)*|\d[\d,.]*%?|\S")


def _tokens(text: str):
    return [(m.group(0), m.start(), m.end()) for m in WORD.finditer(text)]


def _number_parts(tok: str) -> list[str] | None:
    """'twenty-four' -> ['twenty', 'four']; None if the token is not a number word."""
    low = tok.lower()
    parts = low.split("-")
    if all(p in NUMBER_WORDS for p in parts):
        if len(parts) == 2 and not (parts[0] in TENS and parts[1] in UNITS and parts[1] != "zero"):
            return None
        return parts
    return None


def _value(words: list[str]) -> int | None:
    """Value of one well-formed cardinal, or None (malformed: 'twenty twenty', 'ten thirty')."""
    total, current, last = 0, None, None  # last: kind of the previous word
    seen_scales: list[int] = []
    for w in words:
        if w == "and":
            if last != "hundred":
                return None
            last = "and"
            continue
        if w in UNITS:
            if last in ("unit", "teen") or (
                last == "tens" and current is not None and current % 10
            ):
                return None
            if w == "zero" and (current is not None or total):
                return None
            current = (current or 0) + UNITS[w]
            last = "unit"
        elif w in TEENS:
            if last in ("unit", "teen", "tens"):
                return None
            current = (current or 0) + TEENS[w]
            last = "teen"
        elif w in TENS:
            if last in ("unit", "teen", "tens"):
                return None
            current = (current or 0) + TENS[w]
            last = "tens"
        elif w == "hundred":
            if current is None or current >= 10 or last == "hundred":
                return None
            current *= 100
            last = "hundred"
        elif w in SCALES:
            scale = SCALES[w]
            if current is None or (seen_scales and scale >= seen_scales[-1]):
                return None
            total += current * scale
            current = None
            seen_scales.append(scale)
            last = "scale"
    if last in ("and",):
        return None
    return total + (current or 0)


def _fmt(n: int, *, currency: bool = False) -> str:
    if currency or n >= 10_000:
        return f"{n:,}"
    return str(n)


def load_dictionary(extra: dict[str, str] | None = None) -> dict:
    data = json.loads(DICT_PATH.read_text())["entries"]
    entries = {k: dict(v) for k, v in data.items()}
    for spoken, form in (extra or {}).items():  # the user's own dictionary, identical for every arm
        entries[spoken.lower()] = {"form": form, "pos": ["user"]}
    return entries


_DICT_CACHE: dict | None = None


def _hyphenate(text: str, entries: dict, log: list) -> str:
    toks = _tokens(text)
    maxlen = max((len(k.split()) for k in entries), default=1)
    out, i, cursor = [], 0, 0
    while i < len(toks):
        hit = None
        for n in range(min(maxlen, len(toks) - i), 1, -1):
            span = toks[i : i + n]
            if not all(re.fullmatch(r"[A-Za-z]+", w) for w, _, _ in span):
                continue
            # parts must be separated by single spaces only (no punctuation in between)
            if any(text[span[k][2] : span[k + 1][1]] != " " for k in range(n - 1)):
                continue
            key = " ".join(w.lower() for w, _, _ in span)
            e = entries.get(key)
            if not e:
                continue
            if set(e["pos"]) <= {"a", "s", "r"}:
                nxt = toks[i + n][0] if i + n < len(toks) else ""
                if i + n < len(toks) and text[span[-1][2] : toks[i + n][1]] != " ":
                    continue
                if not re.fullmatch(r"[A-Za-z]+", nxt) or nxt.lower() in FUNCTION_NEXT:
                    continue
            hit = (n, e["form"])
            break
        if hit:
            n, form = hit
            start, end = toks[i][1], toks[i + n - 1][2]
            orig = text[start:end]
            new = (
                form
                if form[0] != orig[0].lower() or not orig[0].isupper()
                else form[0].upper() + form[1:]
            )
            if e["pos"] == ["user"]:
                new = form
            if new != orig:
                out.append(text[cursor:start])
                out.append(new)
                cursor = end
                log.append(
                    {
                        "rule": "H" if e["pos"] != ["user"] else "H-user",
                        "at": start,
                        "from": orig,
                        "to": new,
                    }
                )
            i += n
        else:
            i += 1
    out.append(text[cursor:])
    return "".join(out)


def _numbers(text: str, log: list) -> str:
    toks = _tokens(text)
    out, cursor, i = [], 0, 0
    while i < len(toks):
        parts = _number_parts(toks[i][0])
        if parts is None:
            i += 1
            continue
        # gather a maximal run of number words (and 'and' after hundred), joined by single spaces
        j, words = i, list(parts)
        while j + 1 < len(toks) and text[toks[j][2] : toks[j + 1][1]] == " ":
            nxt = toks[j + 1][0]
            np_ = _number_parts(nxt)
            if np_ is not None:
                words += np_
                j += 1
            elif (
                nxt.lower() == "and"
                and words[-1] == "hundred"
                and j + 2 < len(toks)
                and _number_parts(toks[j + 2][0])
            ):
                words.append("and")
                j += 1
            else:
                break
        start, end = toks[i][1], toks[j][2]
        prev = toks[i - 1][0].lower() if i else ""
        after = toks[j + 1][0] if j + 1 < len(toks) else ""
        after_low = after.lower()
        gap_after = text[end : toks[j + 1][1]] if j + 1 < len(toks) else ""
        value = _value(words)
        rule, new, consume_to = None, None, end
        caps = any(len(toks[q][0]) > 1 and toks[q][0].isupper() for q in range(i, j + 1))
        if (
            caps
            or value is None
            or words[0] in ("zero",)
            or words[0] in SCALES
            or words[0] == "hundred"
        ):
            pass  # malformed run, leading zero, or bare magnitude: leave as spoken
        elif gap_after == " " and ORDINAL.match(after_low):
            pass  # twenty first
        elif prev in ("a", "an") and words[0] in SCALES:
            pass
        elif gap_after == " " and after_low == "point" and j + 2 < len(toks):
            # N5 decimal: <number> point <single digits...>
            k, digits = j + 2, []
            while (
                k < len(toks)
                and toks[k][0].lower() in UNITS
                and text[toks[k - 1][2] : toks[k][1]] == " "
            ):
                digits.append(str(UNITS[toks[k][0].lower()]))
                k += 1
            if digits:
                rule, new, consume_to = "N5", f"{value}.{''.join(digits)}", toks[k - 1][2]
                if (
                    k < len(toks)
                    and toks[k][0].lower() == "percent"
                    and text[toks[k - 1][2] : toks[k][1]] == " "
                ):
                    new, consume_to = new + "%", toks[k][2]
        elif gap_after == " " and after_low in CURRENCY_SYMBOL:
            rule, new, consume_to = (
                "N2",
                f"{CURRENCY_SYMBOL[after_low]}{_fmt(value, currency=True)}",
                toks[j + 1][2],
            )
        elif gap_after == " " and after_low in CURRENCY_WORD:
            rule, new = "N2", _fmt(value, currency=True)
        elif gap_after == " " and after_low == "percent":
            rule, new, consume_to = "N3", f"{_fmt(value)}%", toks[j + 1][2]
        elif gap_after == " " and after_low in TECH_UNITS:
            rule, new = "N4", _fmt(value)
        elif value >= 10:
            rule, new = "N1", _fmt(value)
        if rule:
            orig = text[start:consume_to]
            if text[start].isupper() and start == 0:
                pass  # digits have no case
            out.append(text[cursor:start])
            out.append(new)
            cursor = consume_to
            log.append({"rule": rule, "at": start, "from": orig, "to": new})
            # skip tokens consumed
            while j + 1 < len(toks) and toks[j + 1][2] <= consume_to:
                j += 1
        i = j + 1
    out.append(text[cursor:])
    return "".join(out)


def format_text(text: str, dictionary: dict | None = None) -> tuple[str, list[dict]]:
    global _DICT_CACHE
    if dictionary is None:
        if _DICT_CACHE is None:
            _DICT_CACHE = load_dictionary()
        dictionary = _DICT_CACHE
    log: list[dict] = []
    if not text:
        return text, log
    text = _numbers(text, log)
    text = _hyphenate(text, dictionary, log)
    return text, log
