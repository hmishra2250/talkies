"""Where "um" and "er" are words: German "um drei Uhr", "er kommt", Portuguese "um café", Dutch and
Scandinavian "er". Dropped as hesitations there, they take the sense of the sentence with them.

Told by the small words around them, since the language set in Settings says what the recogniser was
built for and not what was spoken: Parakeet hears 25 languages whatever it is set to. Where the
words don't tell ("um momento"), the setting does.
"""

from __future__ import annotations

import re

from .project_terms import one_of

# Small words of each language that English has not ("die", "was", "am" and "in" say nothing).
_SMALL_WORDS = {
    "de": one_of(
        "der das und ist nicht wir uns ich sie ein eine einen einem einer zu mit auf für von den"
        " dem auch aber wenn dass haben habe sind kann noch wird bei nach uhr es zum zur schon hier"
        " heute morgen bitte kommt geht über oder mir mich sich immer mehr mal ob wie als nur ja"
        " nein sein seine ihr ihre im vom beim muss soll gibt gestern jetzt dann drei vier"
        " fünf sechs sieben acht neun zehn zwei"
    ),
    "pt": one_of(
        "e que não uma para com por os da em na nas nos eu você ele ela isso este esta mais como"
        " mas se foi está preciso tem meu minha ao às é são ser ter quando onde muito também já só"
        " pelo pela num numa favor obrigado hoje amanhã de aqui"
    ),
    "nl": one_of(
        "een het de niet ik dat van op zijn wij voor met maar naar ook wordt deze dit bij nog al"
        " wel geen kan moet hebben heeft daar hier nu dan je jij hij zij ons"
    ),
    "da": one_of(
        "og ikke det jeg til af på som med vi den en et kan hun han har endnu der de du sig men"
        " om skal vil var være nu her"
    ),
    "no": one_of(
        "og ikke det jeg til av på som med vi den en et kan hun han har ennå der de du seg men"
        " om skal vil var være nå her"
    ),
    "sv": one_of(
        "och inte det jag till av på som med vi den en ett kan hon han har de du sig men om ska"
        " vill var vara nu här är"
    ),
}
_ENGLISH = one_of(
    "the and of to a that it you this for on be are with have not but they we i my your so what"
    " when can will do does did if from at by our he she there then because should would just"
    " please open run add"
)
# The sounds that are words there.
_WORDS = {
    "de": frozenset({"um", "er"}),
    "pt": frozenset({"um"}),
    "nl": frozenset({"er"}),
    "da": frozenset({"er"}),
    "no": frozenset({"er"}),
    "sv": frozenset({"er"}),
}
_ALSO = {"nb": "no", "nn": "no"}
_WORD = re.compile(r"[^\W\d_]+")


def words_not_sounds(text: str, language: str = "") -> frozenset[str]:
    """Which of "um" and "er" are words in ``text``: none of them in English."""

    said = [word for word in _WORD.findall(text.casefold()) if word not in ("um", "er")]
    counts = {code: sum(word in small for word in said) for code, small in _SMALL_WORDS.items()}
    most = max(counts.values())
    english = sum(word in _ENGLISH for word in said)
    if most > english:
        # Several languages may count the same ("det er en"): what is a word in any of them stays.
        return frozenset().union(*(_WORDS[code] for code, n in counts.items() if n == most))
    code = language.casefold().partition("-")[0]
    return _WORDS.get(_ALSO.get(code, code), frozenset()) if most == english else frozenset()


def not_english(text: str) -> str:
    """The language of these that ``text`` is surely in, "" for English or where few of its words
    tell: "no" and "as" alone are small words of Portuguese too."""

    said = _WORD.findall(text.casefold())
    counts = {code: sum(word in small for word in said) for code, small in _SMALL_WORDS.items()}
    code = max(counts, key=lambda one: counts[one])
    enough = counts[code] >= 3 and counts[code] > sum(word in _ENGLISH for word in said)
    return code if enough else ""


def german(text: str) -> bool:
    """Whether ``text`` is in German, where any noun is written with a capital, as a name is."""

    return words_not_sounds(text) == _WORDS["de"]
