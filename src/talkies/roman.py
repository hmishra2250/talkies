"""Hindi in Latin letters, as people type it to each other: "कल की meeting के लिए slides बनानी हैं"
is "kal ki meeting ke liye slides banani hain".

A speech model writes Hindi in Devanagari, which hardly anybody who mixes it with English types.
This is not a transliteration for scholars ("maiṁ nahīṁ jānatā") but the everyday spelling: no
marks, the silent vowels left out ("karna", not "karana"), and the common words as they are
usually written ("main", "nahi", "hai"). Where people differ ("nahi", "nahin", "nai") one
spelling is used, always the same.

No model: the common words are a list, the others follow from their letters. Text that is not
in Devanagari is left exactly as it is.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable
from typing import Any

from .fold import fold
from .translit import across

_WORD = re.compile("[\u0900-\u0963\u0970-\u097f]+")
_DIGITS = {ord("०") + number: str(number) for number in range(10)}


def _pairs(text: str) -> dict[str, str]:
    return dict(pair.split(":") for pair in text.split())


# The words that make up most of what is said, and those whose usual spelling their letters
# don't give. Written as they are said, a pair each.
_COMMON = _pairs(
    """
    आ:aa माँ:maa मां:maa कंपनी:company कम्पनी:company
    है:hai हैं:hain हूँ:hoon हूं:hoon हो:ho था:tha थी:thi थे:the थीं:thi मैं:main में:mein मै:main
    मे:mein हम:hum तुम:tum आप:aap तू:tu वह:woh वो:woh यह:yeh ये:ye वे:ve इस:is उस:us इन:in उन:un
    इसे:ise उसे:use इन्हें:inhe उन्हें:unhe इन्होंने:inhone उन्होंने:unhone मुझे:mujhe तुझे:tujhe
    हमें:hume तुम्हें:tumhe तुम्हारा:tumhara तुम्हारी:tumhari तुम्हारे:tumhare हमारा:hamara
    हमारी:hamari हमारे:hamare नहीं:nahi नही:nahi ना:na न:na मत:mat हाँ:haan हां:haan जी:ji
    का:ka की:ki के:ke को:ko से:se ने:ne पर:par पे:pe तक:tak भी:bhi ही:hi तो:toh और:aur या:ya
    कि:ki क्योंकि:kyunki लेकिन:lekin मगर:magar अगर:agar जब:jab तब:tab अब:ab कब:kab सब:sab
    क्या:kya क्यों:kyun क्यूँ:kyun कैसे:kaise कैसा:kaisa कैसी:kaisi कौन:kaun कहाँ:kahan कहां:kahan
    यहाँ:yahan यहां:yahan वहाँ:wahan वहां:wahan जहाँ:jahan जहां:jahan कितना:kitna कितने:kitne
    कितनी:kitni कुछ:kuch कोई:koi किसी:kisi किस:kis जो:jo जिस:jis बहुत:bahut ज़्यादा:zyada
    ज्यादा:zyada थोड़ा:thoda थोड़ी:thodi थोड़े:thode बस:bas फिर:phir अभी:abhi कभी:kabhi
    आज:aaj कल:kal परसों:parson सुबह:subah शाम:shaam रात:raat दिन:din अच्छा:accha अच्छी:acchi
    अच्छे:acche ठीक:theek सही:sahi ग़लत:galat गलत:galat वाला:wala वाली:wali वाले:wale
    एक:ek दो:do तीन:teen चार:chaar पाँच:paanch पांच:paanch छह:chhe छः:chhe सात:saat आठ:aath
    नौ:nau दस:das दूर:dur क्यूंकि:kyunki इसलिए:isliye चाहिए:chahiye हुआ:hua हुई:hui हुए:hue
    गया:gaya गई:gayi गयी:gayi गए:gaye गये:gaye भाई:bhai यार:yaar पता:pata मतलब:matlab
    वगैरह:vagairah तरह:tarah जगह:jagah वजह:wajah शायद:shayad वैसे:waise ऐसे:aise ऐसा:aisa
    ऐसी:aisi जैसे:jaise जैसा:jaisa वक्त:waqt वक़्त:waqt हफ़्ते:hafte हफ्ते:hafte हफ्ता:hafta
    साल:saal महीने:mahine लोग:log लोगों:logon बिल्कुल:bilkul बिलकुल:bilkul सिर्फ:sirf सिर्फ़:sirf
    ज़रूर:zaroor जरूर:zaroor ज़रूरी:zaroori जरूरी:zaroori ज़रूरत:zaroorat जरूरत:zaroorat
    शुरू:shuru काफी:kaafi काफ़ी:kaafi बाकी:baaki बाक़ी:baaki पूरा:poora पूरी:poori पूरे:poore
    धन्यवाद:dhanyavaad शुक्रिया:shukriya नमस्ते:namaste ओके:okay ओह:oh अरे:arre कृपया:kripya
    मीटिंग:meeting कॉल:call टीम:team ऑफिस:office ऑफ़िस:office फोन:phone फ़ोन:phone प्लीज़:please
    प्लीज:please थैंक:thank थैंक्स:thanks यू:you सॉरी:sorry हैलो:hello हेलो:hello टाइम:time
    लॉन्च:launch प्रोजेक्ट:project डिज़ाइन:design डिजाइन:design कोड:code बग:bug टेस्ट:test
    फाइल:file फ़ाइल:file ईमेल:email मेल:mail मैसेज:message रिलीज़:release रिलीज:release
    अपडेट:update सर्वर:server कंप्यूटर:computer लैपटॉप:laptop क्लाइंट:client डेटा:data
    रिपोर्ट:report प्लान:plan स्टार्ट:start स्टॉप:stop चेक:check शेयर:share लिंक:link वीडियो:video
    """
)

_CONSONANTS = {
    "क": "k", "ख": "kh", "ग": "g", "घ": "gh", "ङ": "n", "च": "ch", "छ": "chh", "ज": "j",
    "झ": "jh", "ञ": "n", "ट": "t", "ठ": "th", "ड": "d", "ढ": "dh", "ण": "n", "त": "t",
    "थ": "th", "द": "d", "ध": "dh", "न": "n", "प": "p", "फ": "ph", "ब": "b", "भ": "bh",
    "म": "m", "य": "y", "र": "r", "ल": "l", "ळ": "l", "व": "v", "श": "sh", "ष": "sh",
    "स": "s", "ह": "h",
}  # fmt: skip
_WITH_DOT = {"क": "q", "ख": "kh", "ग": "g", "ज": "z", "फ": "f", "ड": "d", "ढ": "dh"}
_VOWELS = {
    "अ": "a", "आ": "A", "इ": "i", "ई": "I", "उ": "u", "ऊ": "U", "ऋ": "ri", "ए": "e", "ऐ": "ai",
    "ओ": "o", "औ": "au", "ऑ": "o", "ऍ": "e", "ऎ": "e", "ऒ": "o",
}  # fmt: skip
_SIGNS = {
    "ा": "A", "ि": "i", "ी": "I", "ु": "u", "ू": "U", "ृ": "ri", "े": "e", "ै": "ai", "ो": "o",
    "ौ": "au", "ॉ": "o", "ॅ": "e", "ॆ": "e", "ॊ": "o",
}  # fmt: skip
_DOT, _VIRAMA = "\u093c", "\u094d"
_NASAL = "ँं"

# One sound of a word: its consonants as written in Latin letters, its vowel ("" for one that is
# not said; capitals are the long ones), whether it ends through the nose, and whether the vowel
# is written in Devanagari.
_Sound = list[Any]


def has_devanagari(text: str) -> bool:
    return _WORD.search(text) is not None


def romanized(text: str, *, names: Iterable[str] = ()) -> str:
    """``text`` with what is in Devanagari in Latin letters, and a sentence's first one capital.
    One of ``names`` (the user's dictionary, names on screen) is spelled as it is there."""

    if not has_devanagari(text):
        return text
    # Hindi's full stop ends the sentence as a point does; a space may stand before it.
    text = re.sub(r"\s*[।॥]", ".", unicodedata.normalize("NFC", text)).translate(_DIGITS)
    by_sound = [(name, sound) for name in names if (sound := across(fold(name)))]
    out: list[str] = []
    at = 0
    for found in _WORD.finditer(text):
        before = text[at : found.start()]
        word = _name(found.group(), by_sound) or romanized_word(found.group())
        sofar = "".join(out) + before if len(out) < 3 else (out[-1] + before)
        if not sofar.strip() or re.search(r"[.!?]\s+$|\n\s*$", sofar):
            word = word[:1].upper() + word[1:]
        out += [before, word]
        at = found.end()
    return "".join([*out, text[at:]])


def _name(word: str, by_sound: list[tuple[str, re.Pattern[str]]]) -> str | None:
    if _known(word):  # "है" is no name, whatever it sounds like
        return None
    return next((name for name, sound in by_sound if sound.fullmatch(word)), None)


def romanized_word(word: str) -> str:
    """One word of Devanagari as it is usually typed."""

    if known := _known(word):
        return known
    sounds = _sounds(word)
    _drop_silent(sounds)
    return _spelled(sounds)


_DECOMPOSED = {unicodedata.normalize("NFD", word): roman for word, roman in _COMMON.items()}


def _known(word: str) -> str | None:
    return _DECOMPOSED.get(unicodedata.normalize("NFD", word))


def _sounds(word: str) -> list[_Sound]:
    letters = unicodedata.normalize("NFD", word)
    sounds: list[_Sound] = []
    cluster: list[str] = []
    at = 0
    while at < len(letters):
        letter = letters[at]
        if letter in _CONSONANTS:
            dotted = letters[at + 1 : at + 2] == _DOT
            plain = _CONSONANTS[letter]
            cluster.append(_WITH_DOT.get(letter, plain) if dotted else plain)
            at += 2 if dotted else 1
            after = letters[at : at + 1]
            if after == _VIRAMA:
                at += 1
                if at < len(letters):
                    continue
                sounds.append([cluster, "", False, True])
            elif after in _SIGNS and after:
                sounds.append([cluster, _SIGNS[after], False, True])
                at += 1
            else:
                sounds.append([cluster, "a", False, False])  # the vowel nobody writes
            cluster = []
        elif letter in _VOWELS:
            sounds.append([[], _VOWELS[letter], False, True])
            at += 1
        else:
            if letter in _NASAL and sounds:
                sounds[-1][2] = True
            at += 1
    return sounds


def _drop_silent(sounds: list[_Sound]) -> None:
    """The unwritten vowel is silent at the end of a word, and between a vowel and a consonant
    that has one: "करना" is "karna", "समझना" is "samajhna", and "नमक" stays "namak"."""

    if len(sounds) > 1 and not sounds[-1][3] and not sounds[-1][2]:
        last = sounds[-1]
        # After several consonants a little of it is heard ("mitr", "satya"): said with "y" only.
        if not (len(last[0]) > 1 and last[0][-1] == "y"):
            last[1] = ""
    for at in range(len(sounds) - 2, 0, -1):
        cluster, vowel, nasal, written = sounds[at]
        before, after = sounds[at - 1], sounds[at + 1]
        if vowel != "a" or written or nasal or len(cluster) != 1:
            continue
        if before[1] and not before[2] and after[1] and len(after[0]) == 1:
            sounds[at][1] = ""


def _spelled(sounds: list[_Sound]) -> str:
    said = [sound for sound in sounds if sound[1]]
    # "kaam", "theek", "doodh": in a word of one syllable that ends in a consonant, a long
    # vowel is written twice. Elsewhere once: "kala", "pani", "dusra".
    closed = len(said) == 1 and bool(sounds) and (not sounds[-1][1] or len(sounds) > 1)
    out = ""
    for at, (cluster, vowel, nasal, _written) in enumerate(sounds):
        after = sounds[at + 1] if at + 1 < len(sounds) else None
        out += _consonants(cluster, vowel, first=not out, last=after is None and not vowel)
        if not cluster and at:
            out = _joined(out, vowel, last=after is None)
        if vowel == "a" and at == 0 and after and after[0] == ["h"] and after[1] in {"", "a"}:
            # "pehle", "kehna", "shehar": but "tarah", where it is not the first.
            vowel = "e"
        if vowel in {"A", "I", "U"}:
            short, double = {"A": ("a", "aa"), "I": ("i", "ee"), "U": ("u", "oo")}[vowel]
            starts = vowel == "A" and not out and after is not None
            vowel = double if closed or starts else short
        out += vowel
        if nasal:
            follows = after[0][0] if after and after[0] else ""
            out += "m" if follows[:1] in {"p", "b"} else "n"
    return out


def _joined(out: str, vowel: str, *, last: bool) -> str:
    """The glide people write between two vowels: "liye", "gayi", "aaye"; none in "koi", "hue"."""

    if vowel == "e" and out[-1:] in {"i", "a"}:
        return out + "y"
    if vowel == "I" and out[-2:] == "aa":
        return out + "y"
    if vowel == "A" and out[-1:] == "i":
        return out + "y"
    return out


def _consonants(cluster: list[str], vowel: str, *, first: bool, last: bool) -> str:
    text = "".join(cluster)
    text = text.replace("chchh", "cch").replace("chch", "cch").replace("jn", "gy")
    text = text.replace("kksh", "ksh")
    if text.endswith("chh") and not first:
        text = text[:-1] if last or len(cluster) == 1 else text  # "kuch", "peeche", "accha"
    if text.endswith("v") and vowel == "A":
        text = text[:-1] + "w"  # "wapas", "jawab", "karwana"
    return text
