"""A word said twice in a row: a stumble ("open the the file"), or two words that happen to be
the same, where one clause ends and the next begins ("once you find it it becomes easy").

Taking out the second kind loses a word that was meant; leaving in the first only looks untidy. So
a repeat goes when the word can't end a clause ("the", "and", "we"), or nothing before it could
have made one, and stays wherever both copies may have been meant.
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
    # French "nous nous retrouvons", "vous vous connectez"; German "die, die gestern kam".
    " nous vous die der das sie"
)
# These never end a clause, so a second one is a stumble.
_ENDS_NOTHING = one_of(
    "the a an i we they he she my your our their its and or but if when because while of to at"
    " from with into than as i'm i'll i've i'd it's we're we'll they're he's she's that's there's"
    " you're you'll don't doesn't didn't can't for by about what how which why who some any every"
    " each other another many new not just like only also will would should could am be get make"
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
_WORD = re.compile(r"[\w'’]+")
_SENTENCE_END = re.compile(r"[.!?;:\n]")


def once(text: str) -> str:
    """The text with a word that was stumbled over said once."""

    return _TWICE.sub(lambda match: _kept(text, match), text)


def _kept(text: str, match: re.Match[str]) -> str:
    word, said = match.group(1), match.group(0)
    key = word.casefold().replace("’", "'")
    if key in _ON_PURPOSE or key.isdigit():
        return said
    if key in _ENDS_NOTHING or len(key) == 1:
        return word
    sentence = _SENTENCE_END.split(text[: match.start()])[-1]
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
    later = _SENTENCE_END.split(text[match.end() :])[0].partition(",")[2]
    to_come = "," not in said and len(_WORD.findall(later)) > 2
    return said if len(copies) == 2 and _ends_a_clause(before) and not to_come else word


def _ends_a_clause(before: list[str]) -> bool:
    """Whether a word after ``before`` may end a clause with another to come: "if you need to stop,
    stop and ask", but not "when the build build fails"."""

    opened = [index for index, word in enumerate(before) if word in _OPENS_CLAUSE]
    return bool(opened) and any(
        word not in _DETERMINERS and word not in _OPENS_CLAUSE for word in before[opened[-1] + 1 :]
    )
