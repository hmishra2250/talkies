"""Is "comma" the mark, or the word?

Saying "comma" writes a comma, but people also talk about commas: "explain the word comma",
"split on comma", "the trial period". This module finds the command words that are being talked
about, so that text.py leaves them as words.

The default reading is the command: somebody who says "comma" in the middle of a dictation
nearly always wants one. A word is kept only on evidence next to it:

- it is quoted, or named ("the word comma", "called period", "a branch named semicolon");
- it is the object of a verb that would be left hanging without one ("type comma twice",
  "replace comma with semicolon"), unless that object came earlier ("the tools we use, mostly",
  "what should I type?");
- it is a noun with its article or adjective ("a comma", "the trailing comma", "a big question
  mark"), a delimiter ("split on comma"), or part of a compound ("comma separated", "colon cancer",
  "trial period"), also one that isn't known where the sentence runs on ("the sprint period ends");
- it is joined by "and", "or" or "not" to another one that is.

Words that both end a clause and begin a noun ("that", "each", "same", "first") prove nothing on
their own: "after that comma we left" has a comma in it.

And there is a way to insist: "literal comma" is always the word, and "literal" goes.
"""

from __future__ import annotations

import re

# Put inside a word that must stay a word while the marks around it are written; taken out after.
KEEP = "\u2060"
_CAPITAL = "\u2061"  # the next letter takes the capital of the "Literal" before it

_PUNCTUATION_WORDS = (
    "comma",
    "period",
    "full stop",
    "question mark",
    "exclamation point",
    "exclamation mark",
    "semi colon",
    "semicolon",
    "colon",
    "ellipsis",
    "dot dot dot",
    "open quote",
    "begin quote",
    "close quote",
    "end quote",
    "unquote",
    "open parenthesis",
    "open paren",
    "close parenthesis",
    "close paren",
    "em dash",
)
_LAYOUT_WORDS = ("new paragraph", "skip a line", "new line", "next line", "line break")
_COMMANDS = re.compile(
    r"\b(?:" + "|".join((*_PUNCTUATION_WORDS, *_LAYOUT_WORDS)) + r")\b", re.IGNORECASE
)
# Come in pairs, so two of them with "and" between are ordinary: "close paren and open quote".
_PAIRED = ("open", "close", "begin", "end", "unquote")


def _one_of(*words: str) -> frozenset[str]:
    return frozenset(word for group in words for word in group.split())


_PRONOUNS = _one_of("i you we they he she it someone somebody anyone nobody everyone people users")
_MODALS = _one_of(
    "can could should must may might will would shall do does did don't doesn't didn't can't"
    " couldn't shouldn't won't wouldn't mustn't cannot"
)
_ADVERBS = _one_of(
    "also always never just only then still even actually really now often simply usually ever not"
)
# A clause begins after these: what follows is a fresh verb phrase, not one missing its object.
_CLAUSE_STARTS = _one_of(
    "and or but so then please when whenever if once before after because since until unless while"
    " think sure hope maybe let's lets where why"
)
# The object has already been said: "what I typed", "the one we use", "all you need".
_FRONTED = _one_of("what whatever which whichever who whom that as like")
_FRONTED_HEADS = _one_of(
    "one ones thing things stuff way place all everything anything nothing something else only"
)
# "You have to type comma", but not "easy to type, so".
_BEFORE_TO = _one_of(
    "have has had need needs needed want wants wanted try trying tried remember forget how used"
    " got going supposed sure not able ought like him her it me us them you"
)
# Verbs that need an object, in the plain form and as "-ing".
_VERBS = _one_of(
    "add insert append prepend remove delete strip trim escape replace change swap convert turn"
    " type press hit use put include ignore allow avoid ban parse match treat quote detect count"
    " find see read spell enter output print support handle say drop dictate pronounce"
)
_VERBS_ING = _one_of(
    "adding inserting appending removing deleting stripping escaping replacing changing converting"
    " pressing using saying quoting matching treating allowing avoiding"
)
_BEFORE_ING = _one_of(
    "by of after before when while without avoid try keep keeps kept stop stopped start started"
    " for from about than like recommend suggest consider and or"
)
_VERBS_S = _one_of(
    "bans treats escapes strips inserts replaces converts removes types allows ignores matches"
    " supports"
)
# "I'd say, let's wait", "sad to say, it failed": "say" needs nothing after it.
_SAY_ALONE = re.compile(
    r"(?:\b(?:i|we|they|some|people|he|she|you)(?: must| might| would| could| have to| want to"
    r"| wanted to| need to| just want to)? |\b(?:i|we|they|you|he|she)'d |\blet's |\blets "
    r"|\bneedless to |\bsad to |\bsorry to |\bhappy to |\bthat is to |\bthat's to |\bdare i )say$"
)
_ARTICLES = _one_of("the a an every your my our their its whose")
_DEMONSTRATIVES = _one_of("this that")
_ORDINALS = _one_of("first second third fourth fifth last next final previous only other")
# "The trailing comma": adjectives for a mark. The second set also stands alone ("it's missing").
_MARK_ADJECTIVES = _one_of(
    "trailing stray oxford serial dangling unescaped escaped unmatched unbalanced redundant"
    " misplaced superfluous unnecessary closing opening inverted decimal"
)
_PLAIN_ADJECTIVES = _one_of("literal simple plain regular normal ordinary actual real")
_LOOSE_ADJECTIVES = _one_of("missing extra leading single double optional")
# "A big question mark": what is in doubt. Not "a little", which is whole without a noun.
_BIG = _one_of("big bigger biggest huge giant major massive enormous")
_BE = _one_of("is are was were be been being it's that's what's he's she's there's isn't")

_SEEMS = _BE | _one_of(
    "look looks looked sound sounds sounded feel feels felt seem seems seemed work works went get"
    " gets got"
)

# "Trial period", "grace period": always the noun.
_PERIOD_NAMES = _one_of("grace trial probation probationary")
# Ordinary words that make a period with an article or preposition before them ("the billing
# period", "in trial period"); the second set can also end a sentence ("I need the rest.").
_PERIOD_KINDS = _one_of(
    "long short brief busy quiet reporting current previous prior fiscal financial tax retention"
    " billing waiting cooling vesting colonial victorian medieval set fixed given certain"
    " specified limited extended prolonged initial earlier later early late sampling polling"
    " lookback observation incubation settling blackout renewal accounting free whole entire"
    " different new difficult hard tough rough tricky exciting challenging stressful intense"
    " critical strange stable calm good great bad reasonable longer shorter comparable similar"
    " transitional introductory"
)
_PERIOD_NOUNS = _one_of(
    "time rest notice review evaluation exam class test testing transition support timeout freeze"
    " holiday subscription warranty lockout same"
)
_DURING = _one_of("during over within throughout in for after before until of")
# "After a trying period we", "every pay period we": so far the clause has only said when.
_ONLY_WHEN = re.compile(
    r"(?:(?:during|over|within|throughout|in|for|after|before|until) (?:the|an?|this|that|my|your"
    r"|our|their|its|his|her|every|each)|every|each)(?: [\w'-]+){1,2} $"
)
_OPENS = r" (?:i|you|we|they|he|she|it|then|and|but|so)\b"  # a sentence after "the test."
# What goes on with "the sprint period", and doesn't begin a sentence after "the sprint."
_RUNS_ON = re.compile(
    r" (?!(?:in the meantime|in the end|in short|after that|before that|for now|for example"
    r"|to be honest|that(?: is| was|['’]s))\b)"
    r"(?:(?:is|isn't|was|wasn't|were|has|had|will|won't|would|could|should|must|may|might|can"
    r"|does|doesn't|did|didn't)(?! (?:it|he|she|they|we|you|i|there|this|that)\b)"
    r"|ends|ended|starts|started|begins|began|lasts|lasted|runs|ran|comes|came|goes|went|expires"
    r"|expired|covers|covered|applies|applied|in|on|over|of|for|from|to|between|before|after|until"
    r"|during|with|when|where|that|which|next to)\b",
    re.IGNORECASE,
)
_UNITS = r"(?:second|minute|hour|day|week|month|quarter|year)"
_NUMBERS = (
    r"(?:\d+|two|three|four|five|six|seven|eight|nine|ten|twelve|fifteen|twenty|thirty|sixty"
    r"|ninety|several|few|multi)"
)

_NAMED = re.compile(
    r"(?:\b(?:word|words|character|char|glyph|punctuation)"
    r"|\b(?:named|labelled|labeled|titled|captioned)) $"
)
# "Spread the word, people", "in other words, no": not the word for a mark.
_WORD_IDIOM = re.compile(
    r"(?:\b(?:other|few|own|my|your|his|her|their|our|in a|in the) words?"
    r"|\b(?:spread|get|got|give|gave|have|send|sent|put in) (?:the|a|my|your) word) $"
)
_NAME_FOR = re.compile(
    r"\b(?:shortcut|hotkey|symbol|key|code|keycode|codepoint|entity|regex|name|word|sign|escape)"
    r" for $"
)
_DELIMITER = re.compile(
    r"\b(?:delimiter|separator|terminator)s?\b[\w' ]{0,25}?\b(?:is|are|was|be|to|as|equals|from)"
    r"(?: a| an)? $"
)
_SPLIT_ON = re.compile(
    r"\b(?:split|splits|splitting|separate|separates|separated|break|breaks|tokenize|tokenise)\b"
    r"[\w' ]{0,30}?\b(?:on|by|at|with|using) $"
    r"|\b(?:join|joins|joined|joining|delimit|delimits|delimited|terminated|followed|preceded"
    r"|surrounded|prefixed|suffixed)\b[\w' ]{0,30}?\b(?:by|with|using) $"
    r"|\b(?:ends?|ended|ending|starts?|started|starting|begins?|beginning)\b(?: \w+)?"
    r" (?:with|in) $"
)
_PREPOSITION = re.compile(r"\b(?:with|without|than|of) $")
_NO_PREPOSITION = re.compile(r"\b(?:(?:kind|sort|or) (?:of|without|with)|or without) $")
# "A comma separated list", "the period key at the end", "comma-separated".
_COMPOUND = re.compile(
    r"-[a-z]|[ ](?:separated|delimited|splices?|separators?|delimiters?|terminated)\b"
    r"|[ ](?:keys?|characters?|chars?|symbols?|operators?|tokens?|usage|placement|escaping|feed)"
    r"(?=$|[.,;:!?\n]| (?:is|are|was|in|on|at|from|to|and|or|that|which|with|after|before|as|for"
    r"|should|must|between|when|if|does|doesn't|has|twice)\b)",
    re.IGNORECASE,
)
_PERIOD_COMPOUND = re.compile(
    r" (?:of (?!course\b)|dramas?\b|pieces?\b|costumes?\b|pains?\b|cramps\b|poverty\b|trackers?\b"
    r"|tracking\b|instruments?\b|furniture\b|property\b)",
    re.IGNORECASE,
)
_COLON_COMPOUND = re.compile(
    r" (?:cancer|cleanse|surgery|polyps?|health|screening|infection|tissue|resection)\b", re.I
)
# What a mark spoken of goes on to do: "comma is the default", "this comma breaks it".
_DOES = re.compile(
    r" (?:(?:is|isn't|was|wasn't|are|has|does|doesn't|should|shouldn't|must|needs|breaks|causes"
    r"|means|goes|belongs|looks|makes|works|separates|marks|comes|ends|gets|becomes)\b"
    r"(?! (?:it|he|she|they|we|you|i|there|this|that)\b))",
    re.IGNORECASE,
)
_REPEATED = re.compile(r" (?:twice|out loud|aloud)\b", re.IGNORECASE)
# After "type colon", words that go on with the sentence rather than say what to type.
_GOES_ON = re.compile(
    r"\s*(?:$|[.,;:!?\n]|(?:to|and|or|then|instead|rather|at|before|after|in|into|on|for|as|when"
    r"|if|with|from|because|so|by|here|there|between|out|is)\b)",
    re.IGNORECASE,
)
_ENDS = re.compile(r"[ \t]*[.!?…]*[ \t]*(?:$|\n)")
_LETTER_HEADS = _one_of(
    "option plan grade step vitamin section part appendix group team column type class series"
    " exhibit variable point level tier schedule unit block node vertex paren set case"
)
_LAYOUT_ADVERBS = _one_of("brand whole completely entirely totally very")  # "a brand new line of"
_LAYOUT_ARTICLES = _one_of("another each no any his her extra blank empty single double per")
# "New Line Cinema", "New Line is the poetry night": a name, capitalised as one and running on.
_LAYOUT_NAME = re.compile(r"(?:New Line|Next Line|Line Break|New Paragraph)(?= [A-Za-z])")

_LITERAL = re.compile(r"\bliteral[ ]+(?=(" + _COMMANDS.pattern + r"))", re.IGNORECASE)
# "A literal comma", "a string literal, then": the ordinary word.
_NOT_ESCAPE = re.compile(
    r"\b(?:a|an|the|this|that|any|each|every|no|string|template|object|array|number|regex|numeric"
    r"|boolean|is|are|was|not|very|too|so|more|less|as) $",
    re.IGNORECASE,
)
_JOINED = re.compile(
    r"[ ]*(?P<comma>,)?[ ]*(?P<word>and|or|vs\.?|versus|nor|not|to|into|with|instead of"
    r"|rather than)?[ ]*(?:a |an |the )?",
    re.IGNORECASE,
)


def keep_mentions(text: str) -> str:
    """The text with every command word that is being talked about marked to be left alone
    (``KEEP`` inside it), and each "literal comma" reduced to a "comma" marked the same way."""

    if not _COMMANDS.search(text):
        return text
    text = _LITERAL.sub(lambda match: _escape(match, text), text)
    found = [match for match in _COMMANDS.finditer(text)]
    kept = [_is_word(text, match) for match in found]
    _keep_joined(text, found, kept)
    out, position = [], 0
    for match, keep in zip(found, kept, strict=True):
        if keep:
            out.append(text[position : match.start() + 1] + KEEP)
            position = match.start() + 1
    return "".join(out) + text[position:]


def release(text: str) -> str:
    """The text without the signs keep_mentions put in it."""

    if KEEP not in text:
        return text
    text = re.sub(f"{_CAPITAL}(.)", lambda match: match.group(1).upper(), text)
    return text.replace(KEEP, "")


def _escape(match: re.Match[str], text: str) -> str:
    if _NOT_ESCAPE.search(text[: match.start()]):
        return match.group(0)
    # The word takes KEEP after its first letter in keep_mentions, by the mark left here; and the
    # capital of the "Literal" it stood behind.
    return KEEP + (_CAPITAL if match.group(0)[0].isupper() else "")


def _keep_joined(text: str, found: list[re.Match[str]], kept: list[bool]) -> None:
    """Spread "it is a word" along "comma, period or colon", in place."""

    links: list[tuple[bool, str]] = []
    for one, two in zip(found, found[1:], strict=False):
        between = _JOINED.fullmatch(text, one.end(), two.start())
        joined = between is not None and bool(between["comma"] or between["word"])
        links.append((joined, (between["word"] or "").casefold() if between else ""))
    start = 0
    for end in range(len(found)):
        if end < len(links) and links[end][0]:
            continue
        run, words = range(start, end + 1), [word for _, word in links[start:end]]
        start = end + 1
        if len(run) == 1:
            continue
        listed = any(word in ("and", "or", "nor", "vs", "vs.", "versus") for word in words)
        paired = any(found[i].group().casefold().startswith(_PAIRED) for i in run)
        if listed and (any(kept[i] for i in run) or not paired):
            for i in run:
                kept[i] = True
            continue
        for i in (*run[:-1], *reversed(run[:-1])):  # "comma, not colon", "comma to colon"
            word = words[i - run[0]]
            if word and (kept[i] or kept[i + 1] or word in ("not", "nor")):
                kept[i] = kept[i + 1] = True


def _is_word(text: str, match: re.Match[str]) -> bool:
    start, end = match.span()
    mark = match.group().casefold()
    if text[max(0, start - 1) : start] in (KEEP, _CAPITAL):
        return True  # said as "literal comma"
    ahead = text[end : end + 60]
    before = text[max(0, start - 120) : start]
    # A flag, path, member or address already written by the recogniser is literal.
    # Keep the sentence-ending dot eligible: "hello period." still means "hello.".
    if (before and before[-1] in "./\\@_=+-#") or (
        ahead and (ahead[0] in "/\\@_=+-" or re.match(r"\.\w", ahead))
    ):
        return True
    quote = before[-1:]
    if quote in "\"'“‘`" and quote and ahead[:1] in "\"'”’`" and ahead[:1]:
        return True
    if mark == "unquote" and re.search(r"\bquote[ ,-]+$", before, re.IGNORECASE):
        return True  # "a quote unquote expert"
    if _COMPOUND.match(ahead):
        return True
    if mark == "period" and _PERIOD_COMPOUND.match(ahead):
        return True
    if mark == "colon" and _COLON_COMPOUND.match(ahead):
        return True
    layout = mark in _LAYOUT_WORDS
    if layout and _LAYOUT_NAME.match(text, start):
        return True
    # The clause so far, as plain words; anything but one space before the mark is a pause.
    clause = re.split(r"[.,;:!?…()\n“”\"]", before)[-1]
    spoken = clause.replace("’", "'").casefold().lstrip()
    if spoken and not spoken.endswith(" "):
        return False
    words = spoken.split()
    opens = not words and not re.search(r"[,;:][ ]*$", before)
    if not words:
        return bool(opens and _DOES.match(ahead)) or bool(_REPEATED.match(ahead))
    last = words[-1]
    asks = mark == "question mark" and _ENDS.match(ahead) is not None
    if _article(clause, words, ahead, layout):
        return True
    if last in _LAYOUT_ARTICLES and layout:
        return True
    if last in _LAYOUT_ADVERBS and layout and words[-2:-1] and words[-2] in _ARTICLES:
        return True
    if _NAMED.search(spoken) and not _WORD_IDIOM.search(spoken):
        return True
    if last == "called":
        return len(words) > 1 and words[-2] not in _PRONOUNS and not _FRONTED & set(words)
    if _NAME_FOR.search(spoken) or _DELIMITER.search(spoken):
        return True
    fronted = _object_said(words)
    if _SPLIT_ON.search(spoken) and not fronted:
        return True
    if _PREPOSITION.search(spoken) and not asks and not mark.startswith("exclamation"):
        return not (fronted or _NO_PREPOSITION.search(spoken))
    if mark == "period" and _period_noun(words, ahead):
        return True
    if _adjective(words, asks) or _big(words, ahead):
        return True
    if _demonstrative(words, mark, ahead):
        return True
    if mark == "skip a line":
        return last in _MODALS | _PRONOUNS | {"to", "not", "never"}
    if _REPEATED.match(ahead) or (last == "from" and re.match(r" to\b", ahead, re.IGNORECASE)):
        return True
    return _object_of_verb(words, spoken, mark, ahead)


def _article(clause: str, words: list[str], ahead: str, layout: bool) -> bool:
    last = words[-1]
    if last not in _ARTICLES:
        return False
    if last == "a":
        # "Option A comma option B", "A comma B": the letter.
        letter = clause.rstrip()[-1:] == "A" and len(words) > 1
        listed = re.match(r"\s*[b-hj-z]\b(?!')", ahead, re.IGNORECASE)
        headed = len(words) > 1 and words[-2] in _LETTER_HEADS
        return layout or not (letter or listed or headed)
    return not (last == "my" and words[-2:-1] == ["oh"])


def _adjective(words: list[str], asks: bool) -> bool:
    """ "The trailing comma", "the last semicolon", "no trailing comma"; not "it's missing,"."""

    last, before = words[-1], words[-2] if len(words) > 1 else ""
    if last in _MARK_ADJECTIVES:
        return True
    if last in _LOOSE_ADJECTIVES:
        return before not in _BE and not (before in _ADVERBS and set(words) & _BE)
    if last in _ORDINALS or last in _PLAIN_ADJECTIVES:
        return before in _ARTICLES and not asks
    if last == "another":
        return before not in ("or", "after", "one")
    if last == "no":
        return before in ("has", "have", "had", "with", "needs", "there's") or bool(
            re.search(r"\bthere (?:is|was) no$", " ".join(words))
        )
    if last in ("each", "any"):
        return before in _DURING | _VERBS | _VERBS_ING | {"", "between", "around", "with", "if"}
    return False


def _big(words: list[str], ahead: str) -> bool:
    """ "There's a big question mark over it", "the biggest question mark is the date"; not "is that
    the biggest?"."""

    if words[-1] not in _BIG:
        return False
    before = next((word for word in reversed(words[:-1]) if word not in _ADVERBS | {"very"}), "")
    if before in ("a", "an", "one", "another"):
        return True  # "a big" needs its noun
    return before in _ARTICLES | _DEMONSTRATIVES and _RUNS_ON.match(ahead) is not None


def _demonstrative(words: list[str], mark: str, ahead: str) -> bool:
    if words[-1] not in _DEMONSTRATIVES:
        return False
    before = words[-2] if len(words) > 1 else ""
    if mark == "period" and words[-1] == "this" and _RUNS_ON.match(ahead):
        return True  # "Sales this period were up"
    if mark == "period" and before in _DURING:
        return before in ("during", "within", "throughout", "over") or not _ENDS.match(ahead)
    if not before or before in _CLAUSE_STARTS - {"before", "after"}:
        return _DOES.match(ahead) is not None
    # "Remove that comma" is about a comma; "remove that." and "remove that?" are the marks.
    closing = mark in ("period", "full stop", "question mark") or mark.startswith("exclamation")
    return before in ("remove", "delete", "drop", "insert", "escape", "strip") and not closing


def _period_noun(words: list[str], ahead: str) -> bool:
    last = words[-1]
    phrase = " ".join(words)
    if last in _PERIOD_NAMES or (last == "off" and words[-2:-1] == ["cooling"]):
        return True
    if re.search(rf"\b{_NUMBERS}[ -]{_UNITS}$", phrase) or re.search(
        rf"\b(?:a|an|the|this|that|each|every) (?:\S+[ -]){{0,2}}(?:one|1)[ -]{_UNITS}$", phrase
    ):
        return True
    if ahead[:1] == " " and _ONLY_WHEN.fullmatch(phrase + " "):
        return True
    if last not in _PERIOD_KINDS | _PERIOD_NOUNS:
        # "The sprint period ends", "the summer holiday period was": the noun before it is any.
        lead = words[:-1]
        if lead and lead[-1] in _PERIOD_KINDS | _PERIOD_NOUNS | _ORDINALS:
            lead = lead[:-1]
        named = bool(lead) and lead[-1] in _ARTICLES | _DEMONSTRATIVES | {"any", "some", "each"}
        return named and _RUNS_ON.match(ahead) is not None
    lead = words[-4:-1]
    if next((word for word in reversed(lead) if word not in _ADVERBS | {"very"}), "") in _SEEMS:
        return False  # "this is good." and "that looks good."
    during = bool(set(lead) & (_DURING - {"of"}))
    article = bool(set(lead[-2:]) & (_ARTICLES | _DEMONSTRATIVES | {"any", "some", "each"}))
    if last in _PERIOD_KINDS:
        return article or during
    if not (article or during):
        return False
    if _ENDS.match(ahead):
        return during and article and last not in ("same",) and "at" not in lead
    # "Over the same period and I'd like", but "add the test period and then run it".
    span = during or bool(set(lead) & {"start", "beginning", "middle", "end", "rest", "length"})
    opens = r" (?:i|you|we|they|he|she|it|then|but|so)\b" if span else _OPENS
    return re.match(opens, ahead, re.IGNORECASE) is None


def _object_said(words: list[str]) -> bool:
    """Whether what the clause's last verb or preposition is about was said before it: "what we
    started with", "the one it ends in", "which is easy to use"."""

    if {"what", "whatever", "which", "whichever", "who", "whom", "where"} & set(words[:-1]):
        return True
    return bool(_FRONTED_HEADS & set(words[:-1]))


def _object_of_verb(words: list[str], spoken: str, mark: str, ahead: str) -> bool:
    """The mark is what a verb is done to: "type comma", "you should escape semicolon"."""

    verb, left = words[-1], words[:-1]
    if verb in _VERBS_ING:
        return not left or left[-1] in _BEFORE_ING
    if verb in _VERBS_S:
        return not _object_said(words) and not (
            left and left[-1] in _PRONOUNS and len(left) > 1 and left[-2] not in _CLAUSE_STARTS
        )
    if verb not in _VERBS:
        return False
    if verb == "say" and left and _SAY_ALONE.search(spoken.rstrip()):
        # "When I say comma" is about the word; "I say, let's go" is not.
        conditional = len(left) > 1 and left[-2] in ("when", "whenever", "if", "once", "time")
        if not conditional:
            if _FRONTED & set(left):
                return False  # "whatever you say, boss"
            return left[-1] == "you" or left[-2:] in (["you", "can"], ["you", "have"])
    announces = mark == "colon" and verb in ("type", "say", "enter", "use", "print", "add", "press")
    if announces and not _GOES_ON.match(ahead):
        return False  # "type: npm install"
    while left:
        word = left[-1]
        if word in _ADVERBS or word in _MODALS:
            left = left[:-1]
        elif word == "to":
            if len(left) == 1:
                return True  # "To type comma, hold Shift"
            if left[-2] not in _BEFORE_TO:
                return False  # "easy to use", "nothing to add"
            if left[-2] == "how":
                return True
            left = left[:-2]
        else:
            break
    if not left or left[-1] in _CLAUSE_STARTS:
        return True
    if left[-1] in _PRONOUNS:
        rest = left[:-1]
        while rest and rest[-1] in _MODALS | _ADVERBS:
            rest = rest[:-1]
        if _FRONTED & set(rest) or _FRONTED_HEADS & set(rest):
            return False
        return not rest or rest[-1] in _CLAUSE_STARTS or rest[-1] == "how"
    # "The placeholder should read period": a short subject and a helping verb.
    helped = len(words) > 1 and words[-2] in _MODALS
    return helped and len(left) <= 3 and not (_FRONTED | _FRONTED_HEADS) & set(left)


# ---- bullet points -------------------------------------------------------------------------------

_BULLET = re.compile(
    r"(?<![\w'])(?:(?:(?:new|next)\s+)?bullet\s+point|(?:new|next)\s+bullet)(?![\w'])[,:]?",
    re.IGNORECASE,
)
_BULLET_ARTICLE = r"\b(?:an?|the|my|your|our|their|its|every|each|another)"
# "The second bullet point", "my most important bullet point".
_BULLET_OF_ONE = re.compile(
    _BULLET_ARTICLE + r"(?:\s+(?:very|most|first|second|third|fourth|fifth|last|next|final"
    r"|previous|only|other|new|old|main|top|single|whole|empty|extra|missing|long|short|same"
    r"|important|key)){0,3}\s+$",
    re.IGNORECASE,
)
# "The budget bullet point is too long", "this bullet point needs a source".
_BULLET_NAMED = re.compile(
    rf"(?:{_BULLET_ARTICLE}(?:\s+[\w'’-]+){{1,2}}|\b(?:this|that|his|her|one|no))\s+$",
    re.IGNORECASE,
)
_BULLET_NUMBER = re.compile(rf" (?:number )?(?:one|{_NUMBERS})\b", re.IGNORECASE)


def bullet_points(text: str) -> list[re.Match[str]]:
    """Each "bullet point" that begins an item, and not those talked about: "the second bullet
    point", "bullet point three needs a source"."""

    return [match for match in _BULLET.finditer(text) if not _bullet_is_noun(text, match)]


def _bullet_is_noun(text: str, match: re.Match[str]) -> bool:
    before, end = text[max(0, match.start() - 80) : match.start()], match.end()
    if _BULLET_OF_ONE.search(before):
        return True
    if _BULLET_NAMED.search(before) and _DOES.match(text, end):
        return True
    number = _BULLET_NUMBER.match(text, end)
    return number is not None and _DOES.match(text, number.end()) is not None
