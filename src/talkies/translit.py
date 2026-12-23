"""A word in Roman letters found in Devanagari, and the other way: "launch" in "लॉन्च की तारीख",
"प्रिया" in "Priya will call".

People who mix Hindi and English ask in one script about what was said in the other, and a speech
recogniser writes the same word in either. No dictionary holds everyone's names, so the word is
compared by sound: its consonants in order, those that sound alike counted as one (त and ट are
both "t"), with any vowels between them. A word of only two consonants ("Neha", "Ravi") says too
little that way, so there its vowels must agree too.
"""

from __future__ import annotations

import re
from functools import lru_cache

_DEVANAGARI = re.compile("[\u0900-\u097f]")
# What a consonant sounds like, written in each script.
_SOUNDS = {
    "k": ("[कख]", "(?:kh|ck|k|c|q)"),
    "g": ("[गघ]", "(?:gh|g)"),
    "G": ("[गघजझ]", "(?:gh|g|j)"),  # "g" before e or i: "budget", "get"
    "c": ("[चछ]", "(?:chh|tch|ch|t(?=u))"),
    "j": ("[जझ]", "(?:jh|j|z|dg|g(?=[eiy])|s(?=e?$))"),
    "t": ("[टठतथ]", "(?:tth|th|tt|t)"),
    "d": ("[डढदध]", "(?:ddh|dh|dd|d)"),
    "n": ("(?:[नणङञ]|[ंँ])", "(?:nn|n|m(?=[pb]))"),
    "p": ("प", "(?:pp|p(?!h))"),
    "f": ("फ", "(?:ph|ff|f)"),
    "b": ("[बभ]", "(?:bh|bb|b)"),
    "m": ("[मं]", "(?:mm|m)"),
    "y": ("[यई]", "(?:y|i(?=[aeo]))"),
    "Y": ("य?", "y?"),  # the glide in "प्रिया" and "इंजीनियर", heard but not always written
    "r": ("[रऋृड]", "(?:rr|r)"),
    "l": ("[लळ]", "(?:ll|l)"),
    "v": ("[वब]", "(?:v|w)"),
    "s": ("[शषसज]", "(?:sh|ss|s|c(?=[eiy])|t(?=ion)|z)"),
    "h": ("ह", "h"),
}
_FROM_ROMAN = [
    (re.compile(pattern), sounds)
    for pattern, sounds in (
        ("tion", "sn"),
        ("ture", "cr"),
        ("tch|chh?", "c"),
        ("sh|c(?=[eiy])", "s"),
        ("ph|f+", "f"),
        ("dg(?=e)|jh?|z", "j"),
        ("t+h?", "t"),
        ("d+h?", "d"),
        ("kh|ck|k+|q|c+", "k"),
        ("g(?=[ei])", "G"),
        ("gh?", "g"),
        ("b+h?", "b"),
        ("x", "ks"),
        ("n+", "n"),
        ("p+", "p"),
        ("m+", "m"),
        ("r+", "r"),
        ("l+", "l"),
        ("[vw]", "v"),
        ("s+", "s"),
        ("y(?=[aeiou])", "y"),
        ("h(?=[aeiou])", "h"),
    )
]
_FROM_DEVANAGARI = {
    letter: sound
    for sound, letters in {
        "k": "कख",
        "g": "गघ",
        "c": "चछ",
        "j": "जझ",
        "t": "टठतथ",
        "d": "डढदध",
        "n": "नणङञंँ",
        "p": "प",
        "f": "फ",
        "b": "बभ",
        "m": "म",
        "y": "य",
        "r": "रऋृ",
        "l": "लळ",
        "v": "व",
        "s": "शषस",
        "h": "ह",
    }.items()
    for letter in letters
}
_VIRAMA_NUKTA = "\u094d\u093c\u200c\u200d"
# Any vowel, or none: between two consonants, and around the whole.
_LOOSE = (f"[अ-औा-ौ{_VIRAMA_NUKTA}ॅंँयह]*", "[aeiouyhw]*")
# The vowels of a short word: (from Roman, in Devanagari, from Devanagari, in Roman).
_VOWELS = (
    ("a(?=[b-df-hj-np-tv-z]e$)", "[एऐेै]", "", ""),  # late, date
    ("e$", "", "", ""),
    ("aa|a(?![iuy])", f"[अआा{_VIRAMA_NUKTA}]*", "अआा", "a{1,2}"),
    ("ee|ea|ii|i|y$", "[इईिीय]{1,2}", "इईिी", "(?:ee|ea|ii|i|y)"),
    ("oo|uu|u", "[उऊुू]", "उऊुू", "(?:oo|uu|u)"),
    ("ai|ay|ei|ey|e", "[एऐेै]", "एऐेै", "(?:ai|ay|ei|ey|e)"),
    ("au|aw|oa|ou|o", "[ओऔऑोौॉ]", "ओऔऑोौॉ", "(?:au|oa|ou|o)"),
)


@lru_cache(maxsize=2_000)
def across(word: str) -> re.Pattern[str] | None:
    """What finds ``word`` (folded) written in the other script, as a whole word; None for one
    in neither script, or too short to say anything by its sound."""

    if len(word) < 3:
        return None
    if _DEVANAGARI.search(word):
        return _pattern(_devanagari_sounds(word), 1)
    if word.isascii() and word.isalpha():
        return _pattern(_roman_sounds(word), 0)
    return None


def _roman_sounds(word: str) -> list[tuple[str, str]]:
    """The word's sounds: ("consonant", its key in _SOUNDS) and ("vowel", its Devanagari)."""

    found: list[tuple[str, str]] = []
    at = 0
    while at < len(word):
        for pattern, sounds in _FROM_ROMAN:
            match = pattern.match(word, at)
            if match:
                found += [("consonant", sound) for sound in sounds]
                at = match.end()
                break
        else:
            for pattern, devanagari, _, _ in _VOWELS:
                match = re.compile(pattern).match(word, at)
                if match:
                    found.append(("vowel", devanagari))
                    at = match.end()
                    break
            else:
                at += 1
    return found


def _devanagari_sounds(word: str) -> list[tuple[str, str]]:
    found: list[tuple[str, str]] = []
    bare = False  # a consonant with no vowel sign after it holds an "a"
    for at, letter in enumerate(word):
        sound = _FROM_DEVANAGARI.get(letter)
        if letter == "य" and word[at - 1 : at] in ("ि", "ी"):
            sound = "Y"
        if sound:
            if bare and letter not in "ंँ":
                found.append(("vowel", "a?"))
            found.append(("consonant", sound))
            bare = letter not in "ंँ"
            continue
        bare = False
        for _, _, devanagari, roman in _VOWELS:
            if letter in devanagari:
                found.append(("vowel", roman))
                break
    return found


def _pattern(sounds: list[tuple[str, str]], script: int) -> re.Pattern[str] | None:
    consonants = [key for kind, key in sounds if kind == "consonant"]
    loose = _LOOSE[script]
    # A doubled letter is written twice in Devanagari: छुट्टी.
    sound_of = {
        key: f"(?:{pair[0]}\u094d)?{pair[0]}" if script == 0 else pair[1]
        for key, pair in _SOUNDS.items()
    }
    if len(consonants) >= 3:
        opening = "" if sounds[0][0] == "consonant" else f"(?=[अ-औ]|[aeiou]){loose}"
        body = opening + loose.join(sound_of[key] for key in consonants) + loose
    elif len(consonants) == 2 and any(kind == "vowel" for kind, _ in sounds):
        body = "".join(sound_of[key] if kind == "consonant" else key for kind, key in sounds)
        if script == 1:
            body += "a?"
    else:
        return None
    edge = r"[\w\u0900-\u097f]"
    return re.compile(f"(?<!{edge}){body}(?!{edge})")
