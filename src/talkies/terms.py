"""The words of a question and of a transcript, as Ask compares them.

One tokeniser reads both, so a term found in the question is the same term in what was said:

- A word is letters, digits and the marks that go with them. Python's ``\\w`` leaves out the vowel
  signs of Devanagari, Bengali, Tamil and the rest, which would cut "लॉन्च" into pieces.
- Names people give code are one word: C++, C#, .NET, node.js, auth-service, worker_v2, Q3. Their
  parts are words too, so "auth service" and "NodeJS" are found by "auth-service" and "node.js".
- Go the language is told from the verb by what stands around it, R and C are only the languages
  as capitals, and IT, US and WHO in capitals aren't "it", "us" and "who".
- Words that say nothing about which meeting is meant are dropped, in English, in Hindi, and in
  Hindi written in Roman letters. (In any other language a common word is in every meeting, and
  so counts for little: see retrieval.py.)

Words are compared folded (fold.py) and without their endings: "decides", "decided" and "decide"
are one, and so are "तारीख" and "तारीखें".
"""

from __future__ import annotations

import re
import unicodedata
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from functools import lru_cache

from .fold import fold


def _set(listed: str) -> frozenset[str]:
    return frozenset(listed.split())


# Words searched for, at most (a long question's first distinctive ones).
MAX_TERMS = 8

# Words that say nothing about which meeting is meant.
ENGLISH = _set("""
    a about above after again against all also am an and any are as at be because been before
    being below between both but by can could did do does doing done down during each either
    else ever few for from further get got had has have having he her here hers him his how i
    if in into is it its itself just know let like made make me might more most much must my
    no nor not now of off on once one only or other our ours out over own said say saying says
    she should so some such than that the their theirs them then there these they thing things
    this those through to too under until up us very was we were what when where whether which
    while who whom whose why will with would yes yet you your yours anything something everything
    meeting meetings call calls talk talked talking discuss discussed discussion mention
    mentioned tell told think thought anyone someone somebody people last time times
    ok okay go goes going gone went don didn doesn isn aren wasn weren hasn haven hadn couldn
    shouldn wouldn won ain eg ie etc vs versus happen happened happening
    become becomes became
    """)
HINDI = _set("""
    क्या कब कहाँ कहां कौन कौनसा कौनसी किस किसने किसको किसकी किसका किसके किसे किन क्यों क्यूं कैसे कैसा
    कैसी कितना कितनी कितने है हैं था थी थे हो होना होगा होगी होंगे हुआ हुई हुए होता होती होते का की के को से
    में मे पर ने और या भी तो ही यह ये वह वे वो इस इसे इसका इसकी इसके उस उसे उसका उसकी उसके इन इनका
    इनकी इनके उन उनका उनकी उनके उसने उन्होंने इसने हम हमने हमें हमारा हमारी हमारे आप आपने आपका आपकी आपके
    तुम तुमने मैं मैंने मुझे मेरा मेरी मेरे अपना अपनी अपने कर करना करने करनी किया किए करते करता करती
    करेंगे करेगा करेगी गया गई गए गयी गये जाना रहा रही रहे जो जब तब अब अभी कुछ कोई किसी सब सभी लिए लिये साथ
    बारे बाद पहले तक नहीं नही न ना मत लेकिन मगर अगर बात बातें चर्चा कहा कहते बोला बोली बोले बताया बताओ बताइए
    मीटिंग बैठक कॉल दिया दी दिए वाला वाली वाले जी हाँ हां अच्छा ठीक फिर यहाँ वहाँ वगैरह
    """)
# Hindi in Roman letters. None of these is an English word a question would turn on.
HINGLISH = _set("""
    kya kab kahan kahaan kaun kaunsa kaunsi kis kisne kisko kiska kiski kiske kise kyu kyun kyon
    kaise kaisa kaisi kitna kitni kitne hai hain tha thi ho hoga hogi honge hua hui hota hoti hote
    ka ki ke ko se mein mai maine mujhe mera meri mere ne aur ya bhi toh hi yeh ye woh wo wahi iska
    iski iske uska uski uske usne unka unki unke unhone inka inki inke hum humne hamne humein hame
    hamara hamari hamare aap aapne aapka aapki tum tumne apna apni apne kar karna karne karni kiya
    kiye karte karta karti karenge karega karegi gaya gayi gaye jana raha rahi rahe jo jab ab abhi
    kuch koi kisi liye saath baare baad pehle tak nahi nahin mat lekin magar agar baat charcha
    kaha kehte bola boli bole bataya batao diya diye wala wali wale haan ji accha acha theek thik
    phir usme isme jaise waise matlab bhai yaar
    """)
# These are English words as well: they say nothing only in a question that is Hindi otherwise.
HINGLISH_AMONG_OTHERS = _set("main par tab log bare hue man kin fir kal sab me ho hi do")
STOPWORDS = ENGLISH | HINDI | HINGLISH

# Two letters say something when they are one of these, however they are written; any other pair
# only in capitals ("HR", "EU").
SHORT = _set("ai ml ux ui qa pr ci cd js ts db vm os hr ip id tv hq vp vc ar vr bi pm eu uk 3d")
# In capitals these aren't the everyday word, and are kept apart from it.
CAPITALS = frozenset({"IT", "US", "WHO"})


def _marks() -> str:
    """The marks that join a letter (vowel signs, viramas, accents), as a character class."""

    spans: list[list[int]] = []
    for low, high in ((0x0300, 0x1CFF), (0x1DC0, 0x1DFF), (0x20D0, 0x20FF), (0xA800, 0xABFF)):
        for code in range(low, high + 1):
            if unicodedata.category(chr(code)).startswith("M"):
                if spans and spans[-1][1] == code - 1:
                    spans[-1][1] = code
                else:
                    spans.append([code, code])
    # Joiners sit inside a word too (Hindi and Malayalam are written with them).
    return "".join(f"{chr(a)}-{chr(b)}" for a, b in spans) + "\u200c\u200d"


_MARKS = _marks()
_L = rf"(?:[^\W_]|[{_MARKS}])"
WORD = re.compile(
    rf"""(?P<sharp>(?<![\w{_MARKS}])[A-Za-z][A-Za-z0-9]*(?:\+\+|\#)(?![\w{_MARKS}]))
      |  (?P<net>(?<![\w{_MARKS}])\.net(?![\w{_MARKS}]))
      |  (?P<and>(?<![\w{_MARKS}])[A-Za-z]&[A-Za-z](?![\w{_MARKS}]))
      |  (?P<word>{_L}+(?:[.\-_'’]{_L}+)*)""",
    re.VERBOSE | re.IGNORECASE,
)
_JOINED = re.compile(r"[.\-_]")
# How a recogniser may write a name it heard spelled out, on one line of folded text.
SPOKEN = (
    (re.compile(r"(?<!\w)c plus plus(?!\w)|(?<!\w)cpp(?!\w)", re.IGNORECASE), "C++"),
    (re.compile(r"(?<!\w)c sharp(?!\w)|(?<!\w)csharp(?!\w)", re.IGNORECASE), "C#"),
    (re.compile(r"(?<!\w)f sharp(?!\w)", re.IGNORECASE), "F#"),
    (re.compile(r"(?<!\w)dot ?net(?!\w)", re.IGNORECASE), ".NET"),
    (re.compile(r"(?<!\w)go ?lang(?!\w)", re.IGNORECASE), "Golang"),
)
_SPOKEN_HINT = re.compile(r"plus|cpp|sharp|dot ?net|lang", re.IGNORECASE)


@dataclass(frozen=True, slots=True)
class Word:
    """One word: as compared (``key``), its parts if it is a name made of several, and as it
    was written."""

    key: str
    parts: tuple[str, ...]
    written: str
    plain: str  # folded, endings kept: what a stopword is looked up by


_STOP = re.compile(r"[.?!:\n।…]")


def _raw(text: str) -> list[tuple[str, str, bool]]:
    """Words, before what a word means among its neighbours is decided: the kind of each, as
    written, and whether it begins a sentence."""

    if _SPOKEN_HINT.search(text):
        for pattern, written in SPOKEN:
            text = pattern.sub(written, text)
    found = []
    end = 0
    for match in WORD.finditer(text):
        begins = not found or bool(_STOP.search(text, end, match.start()))
        found.append((match.lastgroup or "word", match.group(), begins))
        end = match.end()
    return found


def words(text: str) -> list[Word]:
    """The words of ``text``, in order: every one, common words too."""

    raw = _raw(text)
    found: list[Word] = []
    for index, (kind, written, begins) in enumerate(raw):
        if kind != "word":
            key = fold(written)
            found.append(Word(key, (key,), written, key))
            continue
        if written in _CONTEXT:
            around = [raw[at][1] if 0 <= at < len(raw) else "" for at in _around(index)]
            key = _in_context(written, begins, *around)
            if key:
                found.append(Word(key, (key,), written, key))
                continue
        if written.lower() == "pm" and index and raw[index - 1][1][-1:].isdigit():
            continue  # 3 pm: a time, not a product manager
        found.extend(_word(written))
    return found


_LANGUAGES = _set(
    "js javascript typescript ts python rust java kotlin swift ruby php scala elixir golang node "
    "node.js nodejs c c++ c# f# r .net julia perl haskell zig"
)
_JOINS = _set("or and vs versus than ya aur to")
# What follows the verb: "go to", "go ahead", "go live".
_AFTER_VERB = _set(
    "to ahead back over through live on up down into out away home there here further public "
    "forward wrong off around along deeper first next"
)
_BEFORE_VERB = _set(
    "i we you they he she it to let lets us will would can could should must may might gonna not "
    "don didn doesn won did do does people things"
)
_BEFORE_LANGUAGE = _set("in using uses used use learn learning written mein")
_AFTER_LANGUAGE = _set(
    "code module modules service services routine routines backend binary compiler runtime "
    "developer developers engineer engineers program sdk client server worker version library "
    "package language script studio"
)
_CONTEXT = frozenset({"Go", "go", "R", "C", *CAPITALS})


def _around(index: int) -> tuple[int, int, int, int]:
    return index - 2, index - 1, index + 1, index + 2


def _in_context(
    written: str, begins: bool, before2: str, before: str, after: str, after2: str
) -> str:
    """The key of a word whose meaning hangs on its neighbours (two each side, and whether it
    begins a sentence), or "" for its everyday sense."""

    if written in CAPITALS:
        # In a line all in capitals they are only words.
        shouted = any(len(w) > 3 and w.isupper() and w.isalpha() for w in (before, after))
        return "" if shouted else written
    if written in {"R", "C"}:
        return written
    # "written in Go", "a Go service", "Go or Rust", "is Go fast enough"; not "go ahead",
    # "should we go with JS", "Go through the list".
    previous, following = before.lower().replace("’", "'").split("'")[0], after.lower()
    if (following in _JOINS and after2.lower() in _LANGUAGES) or (
        previous in _JOINS and before2.lower() in _LANGUAGES
    ):
        return "golang"
    if written == "Go" and following == "to" and after2.lower() in _LANGUAGES:
        return "golang"  # from Go to Rust
    if following in _AFTER_VERB or (written == "go" and previous in _BEFORE_VERB):
        return ""
    if previous in _BEFORE_LANGUAGE or following in _AFTER_LANGUAGE:
        return "golang"
    # A capital inside a sentence is a name ("moving to Go"); at the start of one it is only a
    # capital ("Go and ask her").
    return "golang" if written == "Go" and not begins else ""


@lru_cache(maxsize=50_000)
def _word(written: str) -> tuple[Word, ...]:
    """The word (or words: "l'équipe" is two) in a run of letters with what joins them."""

    text = written.replace("’", "'")
    if "'" in text:
        head, _, tail = text.partition("'")
        if tail.lower() in {"s", "re", "ve", "ll", "d", "m"}:
            return _word(head)  # Priya's, we're
        if tail.lower() == "t":
            return ()  # didn't
        return tuple(word for piece in text.split("'") for word in _word(piece) if len(piece) > 1)
    plain = fold(text)
    if not plain:
        return ()
    if _JOINED.search(text):
        pieces = [piece for piece in _JOINED.split(plain) if piece]
        whole = "".join(pieces)
        if all(piece.isdigit() for piece in pieces):
            return (Word(plain, (plain,), written, plain),)  # 3.5
        parts = tuple(stem(piece) for piece in pieces)
        return (Word(stem(whole), parts, written, whole),)
    key = stem(plain)
    return (Word(key, (key,), written, plain),)


# Endings ---------------------------------------------------------------------------------------

IRREGULAR = {
    **dict.fromkeys(("goes", "going", "went", "gone"), "go"),
    **{"paid": "pay", "sent": "send", "built": "build", "bought": "buy", "sold": "sell"},
    **{"chose": "choos", "chosen": "choos", "wrote": "writ", "written": "writ", "met": "meet"},
    **{"spent": "spend", "spoke": "speak", "spoken": "speak", "hired": "hire", "hiring": "hire"},
    **{"apis": "api", "kpis": "kpi", "clis": "cli", "axes": "axis", "news": "news"},
}
_VOWEL = re.compile("[aeiouy]")
_DEVANAGARI = re.compile("[\u0900-\u097f]")
_NASAL = re.compile("[\u0919\u091e\u0923\u0928\u092e]\u094d(?=[\u0915-\u0939])")
# Written either way for the same sound: ँ and ं, a nukta or none, ॉ and ा (लॉन्च, लांच).
_SAME = (
    ("\u0901", "\u0902"),
    ("\u093c", ""),
    ("\u0949", "\u093e"),
    ("\u0911", "\u0906"),
    ("\u200c", ""),
    ("\u200d", ""),
)
_HINDI_ENDINGS = sorted(_set("ियों ियां ाओं ुओं ाएं ों ें ीं ां ो े ा ी ि ु ू"), key=len, reverse=True)


@lru_cache(maxsize=50_000)
def stem(word: str) -> str:
    """A folded word without its ending. Only ever a shorter start of the word (its Hindi
    spelling made regular first) or a form of an IRREGULAR one, so that what the stem starts
    can be looked for in text not yet cut into words (holds)."""

    if word in IRREGULAR:
        return IRREGULAR[word]
    if not word.isascii() and _DEVANAGARI.search(word):
        word = regular(word)
        for ending in _HINDI_ENDINGS:
            if word.endswith(ending) and _letters(word[: -len(ending)]) >= 2:
                return word[: -len(ending)]
        return word
    if not word.isascii() or not word.isalpha():
        return word
    if word[:-1] in SHORT and word.endswith("s"):
        return word[:-1]  # PRs, VMs
    if word.endswith("s") and len(word) > 3 and not word.endswith(("ss", "us", "is")):
        word = word[:-1]
        if word.endswith(("she", "che", "xe", "sse")):
            word = word[:-1]
    for ending in ("ing", "ed"):
        cut = word[: -len(ending)]
        if word.endswith(ending) and len(cut) >= 3 and _VOWEL.search(cut):
            if len(cut) > 3 and cut[-1] == cut[-2] and cut[-1] not in "aeiouls":
                cut = cut[:-1]  # shipping, planned
            word = cut
            break
    if len(word) > 4 and word[-1] in "ey" and word[-2] not in "aeiou":
        return word[:-1]  # release, policy
    if len(word) > 4 and word.endswith("ie"):
        return word[:-2]  # policies
    return word


def regular(text: str) -> str:
    """Devanagari with one spelling for what is written several ways; any other text as it is."""

    if text.isascii() or not _DEVANAGARI.search(text):
        return text
    text = unicodedata.normalize("NFD", text)
    for written, kept in _SAME:
        text = text.replace(written, kept)
    return _NASAL.sub("\u0902", text)


def _letters(word: str) -> int:
    return sum(not unicodedata.category(ch).startswith("M") for ch in word)


# A question's terms ----------------------------------------------------------------------------


def question_words(question: str) -> list[Word]:
    """The question's distinctive words, each once, in order: at most MAX_TERMS."""

    found = words(question)
    hinglish = any(word.plain in HINGLISH for word in found)
    letters = [ch for ch in question if ch.isalpha()]
    shouted = bool(letters) and "".join(letters).isupper()
    kept: dict[str, Word] = {}
    for word in found:
        if _says_something(word, hinglish=hinglish, shouted=shouted):
            kept.setdefault(word.key, word)
    return list(kept.values())[:MAX_TERMS]


def _says_something(word: Word, *, hinglish: bool, shouted: bool) -> bool:
    plain = word.plain
    if plain in STOPWORDS or (hinglish and plain in HINGLISH_AMONG_OTHERS):
        return False
    if word.key in CAPITALS or word.key == "golang" or len(word.parts) > 1:
        return True
    if word.key in {"R", "C"}:
        return not shouted
    if any(ch.isdigit() or ch in "+#.&" for ch in plain):
        return True
    if not plain.isascii():
        return _letters(plain) >= 2 or len(plain) >= 2
    if len(plain) == 2:
        return plain in SHORT or (word.written.isupper() and not shouted)
    return len(plain) > 2


def question_terms(question: str) -> list[str]:
    """The question's distinctive words as they are compared: "launch", "releas", "c++"."""

    return [word.key for word in question_words(question)]


def term_hits(said: str | list[Word], terms: Iterable[str]) -> Counter[str]:
    """How often each of ``terms`` (from question_terms) is in what was said (or its ``words``,
    to look more than once): as a word, a part of a joined one, or the start of a longer one
    ("auth" in "authentication"). One or two letters are a word of their own only: "ai" is not
    in "aim"."""

    hits: Counter[str] = Counter()
    terms = list(terms)
    for word in words(said) if isinstance(said, str) else said:
        for term in terms:
            whole = term == word.key or term in word.parts
            if whole or (len(term) > 2 and word.key.startswith(term)):
                hits[term] += 1
    return hits
