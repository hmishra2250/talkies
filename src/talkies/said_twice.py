"""A word said twice in a row: a stumble ("open the the file"), or two words that happen to be
the same, where one clause ends and the next begins ("once you find it it becomes easy").

Taking out the second kind loses a word that was meant; leaving in the first only looks untidy. So
a repeat goes when the word can't end a clause ("the", "and", "we"), or nothing before it could
have made one, and stays wherever both copies may have been meant. Hindi doubles words on purpose,
also written in Roman letters: "kabhi kabhi" is sometimes, "ek ek karke" one by one.
"""

from __future__ import annotations

import re

from .project_terms import one_of

# Said twice on purpose: "had had", "that that", "very very", "no no", "bye bye".
_ON_PURPOSE = one_of(
    "had that very no yes bye really so well is"
    # "sorry sorry sorry", "please please".
    " sorry please ha"
    # Signs said aloud: "dash dash dry run", "dot dot dot", "a equals equals b".
    " dash hyphen minus slash backslash dot equals equal star asterisk colon plus underscore"
    " ampersand pipe backtick tilde hash"
    # Digits read out: "GH four four seven", "twenty twenty three", "double one one".
    " zero oh one two three four five six seven eight nine ten eleven twelve twenty thirty forty"
    " fifty sixty seventy eighty ninety hundred thousand"
    # "A long long time", "much much better".
    " much many long far"
    # French "nous nous retrouvons", "vous vous connectez"; German "die, die gestern kam".
    " nous vous die der das sie"
)
# Said twice in Hindi: "ek ek karke", "alag alag tables". None is an ordinary English word.
_HINDI_TWICE = one_of(
    "kabhi ek dheere dhire baar alag thoda thodi thode jaldi saath sath kya kaun kaunse kaunsa"
    " kaunsi jo chhota chhoti chhote chota choti chote bada badi bade abhi ghar roz kahin kahan"
    " kaise apna apni apne haan nahi nahin bas chalo chal acha accha achha theek garam thanda bahut"
    " bohot kuch kisi sab kitna kitne kitni itna itne itni jaise jahan jagah naya naye nayi paas"
    " sach arre ji kab raat subah karte karke kal aaj paanch saat aath sau hazaar lakh"
)
# English words too: "do do licence" is two each, "are are" hey, "log log in" people logging in.
# Both copies stay with Hindi around them; "so so" and "ha ha" always do.
_HINDI_TOO = one_of("do are log hum main bar teen char che par door din pal tab jab koi")
_HINDI = _HINDI_TWICE | one_of(
    "hai hain hoon ho hota hoti hote hoga hogi tha thi ka ki ke ko se mein aur ya bhi toh yeh woh"
    " unko usko isko mujhe humko humein tum aap mera meri tera uska unka har kar karo karna kiya"
    " kiye rakho rakhna dena dedo diya lena lelo liya gaya gayi gaye raha rahe rahi wala wale wali"
    " liye phir agar lekin kyunki matlab yaar bhai batao dekho bolo pehle baad chahiye rupaye unhe"
    " inhe na aaya aaye aayi"
)
_AROUND = 3  # words on either side
# These never end a clause, so a second one is a stumble.
_ENDS_NOTHING = one_of(
    "the a an i we they he she my your our their its and or but if when because while of to at"
    " from with into than as i'm i'll i've i'd it's we're we'll they're he's she's that's there's"
    " you're you'll don't doesn't didn't can't for by about what how which why who some any every"
    " each other another new not just like only also will would should could am be get make"
    " want them him me us then"
)
# The object of one clause and the subject of the next.
_OBJECT_TOO = one_of("it you this her")
# After these a pronoun is a subject, so there is only one clause: "because it it needs a key".
_BEFORE_SUBJECT = one_of(
    "and or but so because if when while as that then than since once until unless whether where"
    " why how what which now maybe think thinks thought guess hope believe sure is are was were"
    " can could will would should does did has have may might must"
)
# "Log in in the staging build", "turn it on on Monday".
_PARTICLES = one_of("in on")
_TAKES_PARTICLE = one_of(
    "it them that this log logs logged logging sign signs signed signing turn turned turning came"
    " come comes coming go goes going went switch switched check checked plug plugged move moved"
    " work working worked build built depend depends rely based hold keep carry carried"
)
_OPENS_CLAUSE = one_of(
    "if when whenever once while where wherever whoever whatever what who how until unless after"
    " before because since as whether although though"
)
_DETERMINERS = one_of("the a an my your our their his her its this that these those")

# Not "question question mark": the second word is part of the spoken mark.
_TWICE = re.compile(
    r"(?<![\w'’-])([\w'’]+)(?:,?[ \t]+\1)+(?![\w'’-])(?! mark\b| point\b)", re.IGNORECASE
)
# Another single capital to either side marks a spelling, as in "M I L L" or "L L O Y D".
_LETTER_BEFORE = re.compile(r"(?<!\w)[A-Z][ \t]+$")
_LETTER_AFTER = re.compile(r"[ \t]+[A-Z](?!\w)")
_WORD = re.compile(r"[\w'’]+")
_ENDS = ".!?;:\n"
_SENTENCE_END = re.compile(f"[{_ENDS}]")


def last_mark(text: str, end: int, marks: str = ".!?") -> int:
    """Where the last of ``marks`` before ``end`` is, or the start of the text. What concerns only
    the sentence before a word is looked for from there, not in all that was said."""

    last = 0
    for mark in marks:
        last = max(last, text.rfind(mark, last, end))
    return last


def _sentence_before(text: str, end: int) -> str:
    return _SENTENCE_END.split(text[last_mark(text, end, _ENDS) : end])[-1]


def _sentence_after(text: str, start: int) -> str:
    stop = _SENTENCE_END.search(text, start)
    return text[start : stop.start() if stop else len(text)]


def once(text: str) -> str:
    """The text with a word that was stumbled over said once."""

    return _TWICE.sub(lambda match: _kept(text, match), text)


def _kept(text: str, match: re.Match[str]) -> str:
    word, said = match.group(1), match.group(0)
    key = word.casefold().replace("’", "'")
    if key in _ON_PURPOSE or key in _HINDI_TWICE or key.isdigit():
        return said
    if key in _HINDI_TOO and _hindi_around(text, match):
        return said
    if (
        len(word) == 1
        and word.isascii()
        and word.isupper()
        and said.isupper()
        and "," not in said
        and (
            _LETTER_BEFORE.search(text, max(0, match.start() - 32), match.start())
            or _LETTER_AFTER.match(text, match.end())
        )
    ):
        return said
    if key in _ENDS_NOTHING or len(key) == 1:
        return word
    sentence = _sentence_before(text, match.start())
    clause = sentence.rpartition(",")[2]
    before = [each.casefold() for each in _WORD.findall(clause)]
    previous = before[-1] if before else ""
    copies = _WORD.findall(said)
    if key in _OBJECT_TOO:
        meant = bool(previous) and previous not in _BEFORE_SUBJECT
        # Three of them hold a stumble as well.
        return (said if len(copies) == 2 else f"{word} {word}") if meant else word
    if key in _PARTICLES:
        meant = previous in _TAKES_PARTICLE
        return (said if len(copies) == 2 else f"{word} {word}") if meant else word
    # "If you want to run run the tests, start it": with the main clause still to come, only one
    # of them was meant.
    later = _sentence_after(text, match.end()).partition(",")[2]
    to_come = "," not in said and len(_WORD.findall(later)) > 2
    return said if len(copies) == 2 and _ends_a_clause(before) and not to_come else word


def _hindi_around(text: str, match: re.Match[str]) -> bool:
    before = _WORD.findall(_sentence_before(text, match.start()))[-_AROUND:]
    after = _WORD.findall(_sentence_after(text, match.end()))[:_AROUND]
    return any(word.casefold() in _HINDI for word in (*before, *after))


def _ends_a_clause(before: list[str]) -> bool:
    """Whether a word after ``before`` may end a clause with another to come: "if you need to stop,
    stop and ask", but not "when the build build fails"."""

    opened = [index for index, word in enumerate(before) if word in _OPENS_CLAUSE]
    return bool(opened) and any(
        word not in _DETERMINERS and word not in _OPENS_CLAUSE for word in before[opened[-1] + 1 :]
    )
