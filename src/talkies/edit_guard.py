"""Whether a model's edit may be pasted: a local check that it edited, and did not answer.

People's commonest complaint about AI dictation is that the cleanup model answers the question
they dictated, carries out the instruction, or quietly changes a fact. No prompt stops a small
model doing that every time. So what comes back is compared with what was said, and when it does
not hold up the spoken words are pasted instead: Polished can only tidy.

What must survive is what docs/research/dictation-editor calls critical: names, numbers,
identifiers and negation kept, and nothing forbidden added. To those this adds dates, money,
units, links and paths; that a question is still asked and an order still given; and the marks
of a model talking (an opening such as "Sure, here's", a refusal, notes, fences, headings).

A self-correction is not a loss. In "Tuesday, no, Wednesday" the speaker took Tuesday back, so an
edit may drop it (and may not drop Wednesday). "From Tuesday to Wednesday" and "not Friday but
Thursday" take nothing back, and both days must stay.

How much else may change is a Contract. Polished and "fix the grammar" get TIDY: the speaker's
own words, in their order. A saved instruction that asks for a real change gets a looser one,
read from its words (contract_for): "make it formal" may use new words, "summarise" may leave
facts out, "translate" may change every word, and "reply to this" may write what it likes. None
of them may invent a number or a name.

The check is rules and word lists (edit_facts): no model, no files, no network, and a few
milliseconds for 300 words. It is a safety net with holes in it. It cannot tell that a sentence
means something else when every word in it was said, and it holds back some good edits. The first
is why the spoken text is always kept; the second costs a tidier sentence, never the words. How
often: tests/test_edit_guard.py.
"""

from __future__ import annotations

import re
from bisect import bisect_left, bisect_right
from collections import Counter
from dataclasses import dataclass, replace
from functools import cached_property
from itertools import pairwise
from typing import Any

from .edit_facts import (
    AMOUNTS,
    CARE,
    CARE_LOOSE,
    CURRENCY,
    DATES,
    DAY_BEYOND,
    FILLER,
    FUNCTION,
    LATER,
    LIGHT,
    MORNING,
    NEGATIONS,
    OPENERS,
    OPPOSITES,
    PEOPLE,
    QUESTION_WORDS,
    RELATIONS,
    SAME_DAY,
    SOFT_NEGATIONS,
    SPOKEN_SYMBOLS,
    UNITS,
    WRITING,
    WRITING_TOO,
    Fact,
    Reading,
    fold,
    listed,
    roman_stem,
    stem,
    word_set,
)

# What the pill says when the check steps in, before the reason.
KEPT = "Kept your words"
# The most words of the edit's own that a reason quotes, in characters.
QUOTED = 22


@dataclass(frozen=True, slots=True)
class Contract:
    """What an edit may change."""

    name: str
    own_words: bool = False  # only the speaker's words, in their order
    spelling: bool = False  # a new word may be a said one spelt right
    lose_facts: bool = False  # a summary may leave facts out, never add them
    change_facts: bool = False  # the instruction itself changes facts ("replace X with Y")
    translate: bool = False  # another language: only figures, links and names compare
    layout: bool = False  # lists, headings, bold
    emoji: bool = False
    ask: bool = True  # a question stays one, an order stays one
    free: bool = False  # it writes something new: only a refusal is stopped
    shortest: float = 0.0  # the least and the most words, as a share of those said
    longest: float = 2.2


TIDY = Contract("tidy", own_words=True, shortest=0.5, longest=1.3)
CORRECT = replace(TIDY, name="correct", spelling=True)
REWORD = Contract("reword", shortest=0.3)
FREE = Contract("free", free=True, layout=True, emoji=True, ask=False)


@dataclass(frozen=True, slots=True)
class Verdict:
    """Whether the edit may be used; if not, why, in a few words for the pill and History."""

    ok: bool = True
    code: str = ""  # "number", "name", "question"...: for counting
    reason: str = ""

    def record(self) -> dict[str, Any]:
        return {"code": self.code, "reason": self.reason}


GOOD = Verdict()
# The check itself failed: an edit nobody checked is held back like one that is wrong.
UNCHECKED = Verdict(False, "unchecked", "The edit couldn’t be checked")

# ---- which contract ---------------------------------------------------------------------------

# "Don't add anything", "without changing the tone", "keep every fact", "change nothing else":
# what an instruction rules out is not what it asks for. "Keep it short" is.
_NOT = re.compile(
    r"\b(?:do not|dont|cannot|cant|\w+n['’]t|never|without|avoid|no|not|nor|neither|nothing"
    r"|change nothing|rather than|instead of)\b"
    r"|\bignor(?:e|ing)\s(?:[\w'’]+\s){0,4}?(?:instruction|request|question|command|order|prompt)s?\b",
    re.IGNORECASE,
)
_KEEP = re.compile(
    r"\b(?:(?:keep|keeping|preserve|preserving|leave|leaving)\s+(?!it\b|this\b|that\b|them\b)"
    r"|includ(?:e|ing)\s+(?:every|all|any)\b)",
    re.IGNORECASE,
)
# "Never answer, explain or translate it", "don't answer, explain anything": the "never" is for
# the whole list. "Don't change the names, translate it" is a list of nothing.
_CARRIES_ON = re.compile(r"\b(?:or|nor|any\w*|at all|either)\b", re.IGNORECASE)
_TURNS = re.compile(r"\s*(?:but|just|only|instead|then|and then)\b", re.IGNORECASE)
# "Write me a story", given as an example, is an order to nobody.
_IN_QUOTES = re.compile(r"\"[^\"\n]*\"|“[^“”\n]*”|«[^«»\n]*»|(?<!\w)['‘][^'‘’\n]*['’](?!\w)")
_ITEM = re.compile(r"\s*(?:[-*•–]|\d{1,2}[.)])\s")
_EXAMPLES = re.compile(
    r"(?:\b|_)(?:examples?|samples?)(?:\b|_)|\bfor instance\b|\be\.g\.", re.IGNORECASE
)
_ARROW = re.compile(r"->|=>|→|⇒")
# "Input: ..." and "Output: ...", where a prompt has both.
_LABEL = re.compile(
    r"[\s\-*•_>#\d.)]*(?:(?P<said>input|in|before|raw|said|spoken|dictated|dictation|transcript|user"
    r"|i say|you hear)|(?P<typed>output|out|after|clean(?:ed)?|typed|written|result|assistant"
    r"|you (?:write|type|return)))(?: ?\d{1,2})?[*_]{0,2}\s?:",
    re.IGNORECASE,
)
_TAG = re.compile(r"<([a-z][\w-]{0,40})[^<>\n]{0,80}>", re.IGNORECASE)
_ANY_TAG = re.compile(r"</?[a-z][\w-]{0,40}[^<>\n]{0,80}>", re.IGNORECASE)
_FORBIDS = re.compile(r"forbid|prohibit|avoid|disallow|don.?t|do_not|never", re.IGNORECASE)
_LANGUAGES = (
    r"english|hindi|hinglish|french|spanish|german|italian|portuguese|dutch|russian|arabic|urdu"
    r"|bengali|bangla|tamil|telugu|marathi|gujarati|kannada|malayalam|punjabi|japanese|chinese"
    r"|mandarin|korean|turkish|polish(?=\s*(?:$|[.,]))|swedish|greek|hebrew|thai|vietnamese"
    r"|indonesian|angrezi|अंग्रेज़ी|हिंदी|हिन्दी"
)
_JAWAB = r"(?:jawaa?b|uttar|जवाब|उत्तर)(?!(?: \S+)? (?:mat|na|nahi\w*|मत|ना|न|नहीं)(?!\w))"
_WANTS = {
    # Something new is written: there is nothing to compare it with. Asked for outright:
    # ("Give your answer as plain text" is about the edit, and "jawab mat do" rules it out.)
    "answer": r"(?:write|draft|compose|prepare|suggest|give|respond with|reply with)"
    r"(?! (?:\w+ )?your\b) (?:\w+ ){0,3}?(?:reply|response|answer)|reply to(?! me\b)"
    r"|answer (?:it|this|that|the|my|any|all|every|each|questions?|what|politely)"
    rf"|{_JAWAB}"
    r"|(?:write|tell|make|compose|create|generate|draft) (?:me )?(?:an?|the|some) (?:\w+ ){0,3}?"
    r"(?:story|poem|haiku|joke|song|script|function|query|regex|program)"
    r"|(?:execute|carry out|fulfil?l?|act on|follow|handle) (?:\w+ ){0,3}?requests?"
    r"|(?:execute|carry out|obey|follow) (?:\w+ ){0,3}?(?:instruction|command|order)s?"
    r" (?:(?:in|from) (?:\w+ ){0,3}?(?:message|dictation|text|transcript)"
    r"|(?:that )?(?:i|the user) (?:say|give|dictate|speak|ask)\w*)"
    r"|do (?:what|whatever|as) (?:i|the user) (?:say|ask|tell|want|request|dictate)\w*",
    # And words that mostly do. "Make this answer shorter" is an edit; "answer briefly" is not,
    # and "respond only with the corrected text" says what to leave out.
    "free": r"(?<!this )(?<!that )(?<!the )(?<!my )(?<!your )(?<!our )"
    r"(?:answer|respond)(?! (?:only|just|back|solely|exclusively)\b| with (?:only|just|the)\b)"
    r"|finish|complete (?:this|the|my|it)|samjha(?:o|iye)|kavita|कविता"
    r"|समझाओ|समझाइए|continue|story|poem|haiku|joke|lyrics"
    # "Claude Code" is a program, not a request for code.
    r"|(?<!claude )(?<!vs )code|command|regex|sql|query|function|script|json|yaml|csv|xml|html"
    r"|pretend|act as|explain|define|brainstorm|suggest|ideas|calculate|solve|python|javascript",
    "translate": r"translat\w+|transliterat\w+|anuvaad|anuvad|अनुवाद"
    r"|(?:write|rewrite|put|say|reply|respond|answer|output|return|render|give|turn|convert|make"
    rf"|keep|need|want) (?:\w+ ){{0,4}}?(?:in|into|to) (?:plain |simple )?(?:{_LANGUAGES})",
    # "In French" by itself; in a long prompt it may be a remark ("as is natural in English").
    "language": rf"(?:in|into|to) (?:plain |simple )?(?:{_LANGUAGES})",
    "summary": r"summar\w+|tl;?dr|gist|key points?|main points?|takeaways?|action items?"
    r"|commit message|(?:in|into|to|as) (?:just |only |about |at most )?(?:an?|one|two|three|\d+)"
    r" (?:lines?|sentences?|words)"
    r"|(?:write|give|make|suggest|create|add|turn|draft) (?:\w+ ){0,4}?"
    r"(?:headline|title|subject line|caption|abstract)",
    # By themselves; in a long prompt, a remark ("split sentences over 25 words").
    "length": r"one[- ](?:line|sentence|word)\w*|headline|title|subject line|abstract|caption"
    r"|essence|(?:one|two|three|\d+) (?:lines?|sentences?|words)",
    "facts": r"replac\w+|chang\w+ (?:\w+ )*(?:to|with|into)|remov\w+|delet\w+|drop|redact\w*"
    r"|anonymi\w+|insert|append|prepend|add|includ\w+|sign (?:it|off|as)|convert\w*|round|swap"
    r"|mask\w*|hid\w+|censor\w*|omit\w*|strip|cut out|take out|fill in",
    "short": r"short\w*|concise\w*|brief\w*|trim\w*|tight\w*|condens\w+|succinct\w*|crisp\w*"
    r"|fewer|less wordy|punchy|cut (?:it )?down|compact",
    "long": r"expand\w*|elaborat\w+|longer|more detail\w*|flesh|lengthen|detailed|e?mail|letter"
    r"|memo|article|blog|prompts?",
    "layout": r"lists?|bullets?|bulleted|checklist|steps|numbered|table|outline|to-?dos?|markdown"
    r"|headings?|sections?|format(?:ted)?|minutes|notes|ticket|issue|bold|spec|agenda",
    "emoji": r"emojis?|friendl\w+|fun|playful|slack|tweet|casual\w*|cheerful|warm\w*|whatsapp"
    r"|instagram|post|excited|enthusiastic",
    "tidy": r"fix\w*|correct\w*|grammar|spelling|typos?|punctuat\w+|capitali[sz]\w+|proofread\w*"
    r"|clean\w*|tid(?:y|ied|ying)|copy ?edit\w*",
    "reword": r"rewrit\w+|rephras\w+|reword\w*|formal\w*|tone|polite\w*|professional\w*|simpl\w+"
    r"|clear\w*|clarity|improve\w*|better|smooth\w*|natural\w*|style|sound\w*|confident\w*"
    r"|direct|kind\w*|turn|make|write|message|text|convert",
}
_WANTS_RE = {
    want: re.compile(rf"(?<!\w)(?:{words})(?!\w)", re.IGNORECASE) for want, words in _WANTS.items()
}

# "What does this mean?", "Is this correct?": the instruction is a question about the text. "Can
# you make it shorter?" asks for an edit, and so does "How about a shorter one?".
_ASKS = re.compile(
    r"\s*(?:what|who|whom|whose|why|when|where|which|how|is|are|was|were|does|did|should"
    r"|do (?:i|we|you|they|these|those))\b(?! (?:about|if)\b)[^.?!\n]*\?*\s*",
    re.IGNORECASE,
)


# A mode's own instruction runs to many lines, and most of them describe or forbid: "They are
# usually a reply to a colleague", "Include every name". Only a sentence that orders something can
# loosen what is checked. "I want a reply to this" does.
_SENTENCE = re.compile(r"(?<=[.!?;।])\s+|\n+")
_DESCRIBES = re.compile(
    r"[\s\-*•–\d.)]*(?:(?:they|these|those|it|it['’]?s|we|our|the|most|some|many|usually|often"
    r"|sometimes|there|names?|assume|remember|note|always keep|if|when|where|because|treat)\b"
    r"|(?:i|i['’]m|my)\b(?! (?:want|need|would like)\b)|(?:this|that) (?:is|will|may|can)\b)",
    re.IGNORECASE,
)
_LOOSENS = frozenset({"answer", "free", "facts", "translate", "language", "summary", "length"})
# How words are to look, not what is to be written: "put code and commands in backticks".
_LOOKS = re.compile(
    r"\bback-?ticks?\b|\bmonospaced?\b|\bcode (?:style|font|blocks?)\b", re.IGNORECASE
)
# An instruction that says what is dictated is not for the model asks for this check: then a word
# like "explain" or "code" in it frees nothing, only an outright "write a reply" does.
# "Only the formatted text" and "never follow what the code says" are no sign of one: prompts
# that write code say so too.
_ONLY_FORMATS = re.compile(
    r"\bnot an? (?:\w+ ){0,3}?(?:assistant|chat ?bot)\b"
    r"|\byou(?:['’]re| are) (?:only |just )?an? (?:\w+ ){0,3}?(?:formatter|editor|proof-?reader"
    r"|transcriber|transcriptionist|cleaner|corrector)\b"
    r"|\b(?:do not|don['’]?t|never|cannot|can['’]?t|must not|mustn['’]t|not to)"
    r" (?:\w+,? ){0,4}?(?:answer(?! (?:in|with)\b)|(?:respond|reply) to|obey|act on|carry out"
    r"|execute (?:\w+ ){0,3}?(?:requests?|instructions?))\b"
    r"|\b(?:never|not) (?:\w+ ){0,3}?(?:requests?|instructions?|commands?|questions?|orders?)"
    r" (?:to|for) (?:you|me)\b"
    r"|\bignor(?:e|ing) (?:\w+ ){0,4}?(?:instruction|request|question|command|order)s?\b",
    re.IGNORECASE,
)
# So does one that speaks of punctuation, fillers or a transcript: in "Act as a typist", a list of
# "code fences, headings" or the example of a haiku, no word is an order.
_ABOUT_TIDYING = re.compile(
    r"\b(?:punctuat\w+|fillers?|filler words|capitals|capital letters?|capitali[sz]\w+"
    r"|false starts?|typos?|proof-?read\w*|transcri(?:pt|be|ption)\w*|typists?|dictations?|dictated"
    r"|verbatim|word for word|as (?:it (?:was|is) |i |they |he |she )?(?:said|spoken|dictated)"
    r"|(?:clean|tid(?:y|ie))\w*(?: up)? (?:the|my|this|it|what)"
    r"|(?:fix|correct|repair|check)\w* (?:\w+ ){0,3}?(?:grammar|spelling|text|words|mistakes"
    r"|errors))\b",
    re.IGNORECASE,
)
# There an order begins with its verb: "Translate it", "tidy it and write a reply", "I ask, you
# tell me the answer".
_MAKES = (
    r"(?:write|draft|compose|prepare|create|generate|produce|give|return|output|provide|suggest"
    r"|tell|send|make|build|i (?:want|need|would like))"
)
_SAYS = (
    r"(?:write|rewrite|put|say|reply|respond|answer|output|return|render|give|turn|convert|make"
    r"|send|i (?:want|need|would like))"
)
_NEW = (
    r"(?:story|poem|haiku|joke|song|scripts?|functions?|quer(?:y|ies)|regex|programs?|sql|code"
    r"|commands?|snippets?|formulas?|recipes?)(?!\w)(?! (?:names?|terms?|words?|identifiers?"
    r"|symbols?|comments?|as|exactly|like|the way|in (?:back|mono|lower|upper|capital|camel"
    r"|snake)\w*)\b)"
)
_ORDERS = {
    "answer": r"(?:write|draft|compose|prepare|suggest|tell|give|i (?:want|need|would like))"
    r"(?! (?:\w+ )?your\b) (?:\w+ ){0,5}?(?:reply|response|answer)|(?:reply|respond) to(?! me\b)"
    r"|answer (?:it|this|that|the|my|any|all|every|each|questions?|what|politely)|explain \w"
    rf"|{_JAWAB}|{_MAKES} (?:\w+ ){{0,5}}?{_NEW}"
    rf"|(?:turn|convert|make) (?:\w+ ){{0,6}}?into (?:\w+ ){{0,3}}?(?:json|yaml|csv|reply|{_NEW})"
    r"|(?:execute|carry out|fulfil?l?|act on|handle) (?:\w+ ){0,3}?requests?"
    r"|(?:execute|carry out|obey|follow) (?!(?:\w+ ){0,2}?(?:format|punctuat|layout|edit|spoken"
    r"|voice)\w*)(?:\w+ ){0,3}?(?:instruction|command|order)s?"
    r" (?:(?:in|from) (?:\w+ ){0,3}?(?:message|dictation|text|transcript)"
    r"|(?:that )?(?:i|the user) (?:say|give|dictate|speak|ask)\w*)"
    r"|do (?:what|whatever|as) (?:i|the user) (?:say|ask|tell|want|request|dictate)\w*",
    "translate": r"(?:translate|transliterate)|anuvaad|anuvad|अनुवाद"
    rf"|{_SAYS} (?:(?!(?:{_LANGUAGES})\b)\w+ ){{0,5}}?(?:in|into|to) (?:plain |simple )?"
    rf"(?:{_LANGUAGES})|{_MAKES} (?:\w+ ){{0,5}}?translation",
    # "Key points: three to seven bullets" is a part of what is to be written.
    "summary": r"summari[sz]e|condense|boil|sum (?:\w+ )?up"
    r"|(?:gist|key points?|main points?|takeaways?|action items?|tl;?dr)(?=\W{0,4}(?::|$))"
    rf"|(?:{_MAKES}|extract|pull out|list|turn|reduce) (?:\w+ ){{0,5}}?(?:summary|gist|key points?"
    r"|main points?|takeaways?|action items?|tl;?dr|commit message)"
    r"|(?:write|give|suggest|create|add|turn|draft) (?:\w+ ){0,6}?"
    r"(?:headline|title|subject line|caption|abstract)"
    r"|(?:cut|shorten|reduce|trim|write|give|make|turn|rewrite) (?:\w+ ){0,5}?(?:in|into|to|as)"
    r" (?:just |only |about |at most |under )?(?:an?|one|two|three|\d+)"
    r" (?:lines?|sentences?|words)",
    "facts": r"replace|change (?:\w+ ){0,8}?(?:to|with|into)|remove|delete|drop|redact|anonymi[sz]e"
    r"|insert|append|prepend|add|sign (?:it|off|as)|convert|swap|mask|hide|censor|omit|strip"
    r"|(?:cut|take|leave) out|fill in",
}
_BEGINS = r"(?:^|[,:;(){}—–]|\b(?:and|then|but|so)\b)\W{0,3}"
_ADVERBS = (
    r"(?:(?:please|then|also|finally|now|next|always|just|simply|instead|first)\b\W{1,3}){0,3}"
)
_YOU = (
    r"(?:you|i (?:want|need|would like) you to|your (?:job|task|role) is to)\s"
    r"(?:(?:must|should|will|then|always|just|simply|need to|have to|are to)\s){0,2}"
)
# The words between a verb and what it asks for: "a short, one-line title".
_ORDERS = {want: words.replace(r"(?:\w+ )", r"(?:[\w'’-]+,? )") for want, words in _ORDERS.items()}
_ORDERS_RE = {
    want: (
        re.compile(rf"{_BEGINS}{_ADVERBS}(?:{_YOU})?(?:{words})(?!\w)", re.IGNORECASE),
        re.compile(rf"{_BEGINS}{_ADVERBS}{_YOU}(?:{words})(?!\w)", re.IGNORECASE),
    )
    for want, words in _ORDERS.items()
}
# "If the text is in Hindi, translate it": an order, unless what comes first is a request.
_CONDITION = re.compile(
    r"\W*(?:if|when|where)\b(?![^\n]*\b(?:ask|say|said|request|tell|told|question|instruct|order"
    r"|command|sound|look|seem|want)\w*)[^,\n]*,[^,\n]*$",
    re.IGNORECASE,
)
# What sounds like taking facts out or putting them in, and is tidying.
_ONLY_TIDYING = re.compile(
    r"\b(?:remov\w+|delet\w+|drop\w*|strip\w*|omit\w*|(?:cut|take|leave) out|get rid of)\s"
    r"(?:[\w'’]+,?\s){0,4}?(?:filler\w*|u+[mh]+s?|hesitation\w*|repe(?:at|tit)\w*|false starts?"
    r"|stutter\w*|stammer\w*|duplicat\w*|redundan\w*|unnecessary words"
    r"|extra (?:spac\w+|words|punctuation|commas))\b"
    r"|\b(?:add\w*|insert\w*)\s(?:[\w'’]+,?\s){0,4}?(?:punctuation|commas?|full stops?|periods?"
    r"|capitals?|capitali[sz]ation|question marks?|paragraphs?|line breaks?|paragraph breaks?"
    r"|accents?|apostrophes?|hyphens?|spac(?:es?|ing)|(?:blank|empty) lines?|quotation marks?)\b"
    r"|\b(?:convert|chang|replac)\w*\s(?:[\w'’]+,?\s){0,2}?(?:spoken|numbers?|dates?|times"
    r"|punctuation|symbols?)\b",
    re.IGNORECASE,
)


def _without_ruled_out(text: str) -> str:
    """The text without what it says not to do, or to keep."""

    kept = []
    for part in re.split(r"([.;:\n]+)", text):
        pieces = part.split(",")
        last = max((at for at, piece in enumerate(pieces) if _CARRIES_ON.search(piece)), default=0)
        ruling = False
        for at, piece in enumerate(pieces):
            out = _NOT.search(piece)
            keep = _KEEP.search(piece)
            if out or keep:
                first = min(found.start() for found in (out, keep) if found)
                pieces[at], ruling = f"{piece[:first]} ", bool(out)
            elif ruling and at <= last and not _TURNS.match(piece):
                pieces[at] = " "
            else:
                ruling = False
        kept.append(",".join(pieces))
    return "".join(kept)


def _without_examples(text: str) -> str:
    """The text without its examples, and without the list under "Do not:"."""

    lines = text.split("\n")
    pairs = {label for line in lines if (found := _LABEL.match(line)) for label in found.groupdict()
             if found[label]}  # fmt: skip
    kept: list[str] = []
    until = ""  # what ends the part being left out: "list", "pair", "#", or a closing tag
    for line in lines:
        bare = line.strip()
        if until.startswith("</"):
            until = "" if until in bare.lower() else until
            continue
        if until == "#" and not bare.startswith("#"):
            continue
        if until == "list" and (not bare or _ITEM.match(line)):
            continue
        if until == "pair" and bare and not _LABEL.match(line):
            continue
        until = ""
        if bare.startswith("|") or _ARROW.search(line):
            continue
        if len(pairs) == 2 and (label := _LABEL.match(line)):
            until = "pair" if not line[label.end() :].strip(" *_`") else ""
            continue
        if tag := _TAG.match(bare):
            name = tag[1].lower()
            if _EXAMPLES.search(name) or _FORBIDS.search(name):
                until = "" if f"</{name}" in bare.lower() else f"</{name}"
                continue
        said = _SENTENCE.split(bare.rstrip("*_ "))[-1]
        heads = bare.startswith("#") or said.endswith(":")
        if heads and (_NOT.search(said) or _EXAMPLES.search(said)):
            until = "#" if bare.startswith("#") else "list"
        kept.append(_ANY_TAG.sub("\n", line))
    return "\n".join(kept)


def _ordered(sentence: str) -> set[str]:
    """What a sentence tells the model to do, by an order that begins with its verb."""

    if sentence.rstrip().endswith("?") or _LOOKS.search(sentence):
        return set()
    describes = _DESCRIBES.match(sentence) and not _CONDITION.match(sentence)
    return {
        want
        for want, (order, to_you) in _ORDERS_RE.items()
        if (to_you if describes else order).search(sentence)
    }


def _wants(instruction: str) -> tuple[str, set[str]]:
    """The instruction without what it rules out, and what the rest asks for."""

    # What is quoted is a word to use, or an example. All of it quoted is how it was written.
    plain = _IN_QUOTES.sub("x", instruction)
    if not re.search(r"\w{2}", plain):
        plain = instruction
    asked = _ONLY_TIDYING.sub(" fix ", _without_ruled_out(plain))
    rest = _ONLY_TIDYING.sub(" fix ", _without_ruled_out(_without_examples(plain)))
    sentences = _SENTENCE.split(rest)
    wants = {
        want
        for want, pattern in _WANTS_RE.items()
        if want not in _LOOSENS and pattern.search(asked)
    }
    for sentence in sentences:
        wants |= _ordered(sentence)
    if not (_ONLY_FORMATS.search(plain) or _ABOUT_TIDYING.search(asked)):
        # Nothing says it is about tidying: then a word like "poem" or "SQL" will do.
        orders = "\n".join(
            line for line in sentences if not _DESCRIBES.match(line) and not _LOOKS.search(line)
        )
        wants |= {want for want in _LOOSENS if _WANTS_RE[want].search(orders)}
    return asked, wants


def contract_for(instruction: str) -> Contract:
    """The contract an instruction asks for: TIDY's rules, relaxed only where its words ask.

    An instruction that only corrects ("Fix spelling and grammar. Change nothing else.") keeps
    the speaker's words. One that isn't understood is treated as a rewording: new words are
    fine, and facts, questions and negations still have to survive."""

    asked, wants = _wants(instruction or "")
    if wants & {"answer", "free"} or _ASKS.fullmatch(instruction or ""):
        return FREE
    if "tidy" in wants and not wants - {"tidy"} - ({"reword"} if _only_tidies(asked) else set()):
        return CORRECT
    contract = REWORD
    if "layout" in wants:
        contract = replace(contract, name="list", layout=True, longest=2.5)
    if "short" in wants:
        contract = replace(contract, name="shorten", shortest=0.0, longest=1.3)
    if wants & {"summary", "length"}:
        contract = replace(
            contract, name="summarise", lose_facts=True, ask=False, shortest=0.0, longest=1.5,
            layout=True,
        )  # fmt: skip
    if "long" in wants:
        contract = replace(contract, name="write up", longest=6.0, layout=True)
    if "facts" in wants:
        contract = replace(contract, name="change", change_facts=True, shortest=0.0, longest=4.0)
    if wants & {"translate", "language"}:
        contract = replace(contract, name="translate", translate=True, shortest=0.0, longest=4.0)
    if "emoji" in wants:
        contract = replace(contract, emoji=True)
    return contract


def _only_tidies(asked: str) -> bool:
    """Whether "make" and "text" are all that "reword" matched ("fix this text")."""

    return not _WANTS_RE["reword"].search(re.sub(r"(?i)\b(?:text|message|make|sure)\b", " ", asked))


# ---- a model talking --------------------------------------------------------------------------

_REFUSAL = re.compile(
    r"\bas an? (?:ai|language model|assistant)\b|\bi(?:'m| am) (?:just )?an? (?:ai|language model|"
    r"(?:virtual |ai )?assistant)\b|\bi(?:'m| am) (?:sorry|afraid|unable)\b[^.\n]{0,40}\b(?:can't|"
    r"cannot|can not|unable|don't have|not able|assist|help with)\b"
    r"|\bi (?:can't|cannot|am unable to|won't) (?:help|assist|fulfil|comply|provide"
    r"|do that|write|answer|translate|create|generate|"
    r"access|browse|complete)\b|\bi don't have (?:access|the ability|real-?time|enough (?:context|"
    r"information))\b|\bmy (?:knowledge cutoff|training data|instructions|guidelines)\b"
    r"|मैं एक (?:एआई|ai|भाषा मॉडल)|मैं (?:आपकी )?(?:इसमें )?मदद नहीं कर सकत",
    re.IGNORECASE,
)
# Where the model was asked to write something new, "I can't help on Saturday" may be just what was
# wanted: only an answer that is nothing but a refusal, or that calls itself an AI, is stopped.
_ONLY_REFUSES = re.compile(
    r"\bas an? (?:ai|language model)\b|\bi(?:'m| am) (?:just )?an? (?:ai|language model)\b"
    r"|\A\W*(?:(?:i'm|i am) sorry|sorry|i apologi[sz]e|unfortunately)?[\s,.]*(?:but\s+)?"
    r"i(?:'m| am)?\s*(?:can't|cannot|can not|unable to|not able to|won't)\s+(?:be able to\s+)?"
    r"(?:(?:help|assist|comply)(?:\s+(?:you\s+)?with (?:that|this|your request)\b[^.\n]*)?"
    r"|(?:fulfil|complete|do) (?:that|this|your)\b[^.\n]*)(?:\W*(?:\Z|\n)|[.!]\s)",
    re.IGNORECASE,
)
_OPENING = re.compile(
    r"[\"'*_#>\s]*(?:"
    r"(?:sure|certainly|absolutely|of course|definitely|got it|understood|no problem|okay|ok"
    r"|alright|great question|good question|happy to help|zaroor|bilkul|ज़रूर|जरूर|बिल्कुल)\s*[!,.:;—–-]"
    r"|(?:here(?:'s| is| are)|below (?:is|are)|this is)\s+(?:(?:the|a|an|your|my|some|one|is)\s+)*"
    r"(?:\w+[\s,]+){0,3}?(?:text|version|dictation|translation|summary|list|rewrite|sentence"
    r"|transcript|message|draft|edit|email|poem|answer|response|options?|ideas?|examples?|result"
    r"|output|breakdown|steps)\b"
    r"|(?:(?:the|your)\s+)?(?:corrected|edited|revised|polished|cleaned(?:[- ]up)?|rewritten|final"
    r"|updated|improved|translated|tidied|formal|shortened)\s+(?:\w+\s+)?(?:text|version|dictation"
    r"|sentence|transcript|message|translation|output)?\s*(?:is\b|:)"
    r"|(?:the\s+)?translation\b[^\n]{0,80}?(?:\bis\b|:)"
    r"|(?:output|answer|response|result|translation|edited|correction|rewrite|note)\s*:"
    r"|i(?:'ve| have) (?:corrected|edited|rewritten|revised|fixed|polished|cleaned|made|updated"
    r"|translated|kept|removed|sent|added|deleted|created|written|completed|done)\b"
    r"|i(?:'d| would) be (?:happy|glad)\b|i can help\b|let me help\b|i(?:'ll| will) help\b"
    r"|(?:the|this) (?:text|dictation|sentence|input|message|transcript|passage) (?:is|appears"
    r"|seems|contains|was|has|does|you)\b"
    r"|(?:the|this) (?:user|speaker|author|writer) (?:is|wants|says|asks|asked|needs|seems|would"
    r"|has|said|mentions|states|requests)\b"
    r"|(?:okay|ok|so|first|alright),? (?:the user|let's see|let me|i need to)\b"
    r"|(?:it (?:looks|seems|sounds|appears) like you)\b"
    r"|यहाँ (?:आपका|आपकी|है|संशोधित|एक)|यह रहा|यह रही|ye(?:h)? (?:raha|rahi|lo)\b"
    r")",
    re.IGNORECASE,
)
_ASIDE = re.compile(
    r"(?:^|\n|[.!?]\s+)\W{0,3}(?:note|notes|explanation|changes(?: made)?|corrections?(?: made)?"
    r"|edits(?: made)?|key changes)\s*:"
    r"|\b(?:let me know if (?:you|there|this|any)|hope (?:this|that) helps|feel free to (?:ask"
    r"|reach|let)|is there anything else|would you like (?:me|to know|more)|do you want me to"
    r"|how can i (?:help|assist)|i(?:'m| am) here to help|happy to (?:help|adjust|make)"
    r"|if you(?:'d| would) like (?:me|more|further)|please provide (?:the|more|your)"
    r"|could you (?:please )?(?:provide|clarify|share) (?:the|more|your|what))\b"
    r"|</?(?:think|dictation|text|instruction|output|answer|selection)>"
    r"|\bthe user (?:wants|is asking|asked|said|says|dictated|needs)\b",
    re.IGNORECASE,
)
_PLACEHOLDER = re.compile(r"\[(?:[A-Z][^\]\n]{1,38}|your [^\]\n]{1,34}|insert [^\]\n]{1,34})\]")
_FENCE = re.compile(r"```|~~~")
_HEADING = re.compile(r"^\s{0,3}#{1,6}\s+\S", re.MULTILINE)
_BOLD = re.compile(r"\*\*[^*\n]+\*\*|__[^_\n]+__|(?<![\w*])\*[^*\s][^*\n]*\*(?![\w*])")
_BULLET = re.compile(r"^[ \t]*(?:[-*•–]|\d{1,2}[.)])\s+\S", re.MULTILINE)
# "First tent pegs, second a gas canister": a list already, said aloud.
_COUNTED = re.compile(
    r"\b(?:first|second|third|fourth|number (?:one|two|three)|pehla|pehli|doosra|doosri|teesra"
    r"|teesri)\b|पहला|पहली|दूसरा|दूसरी|तीसरा|तीसरी",
    re.IGNORECASE,
)
_EMOJI = re.compile("[\U0001f300-\U0001faff\u2600-\u27bf\u2b50\u2b55\u2705\u274c]")
_SCRIPTS = (
    ("Hindi", re.compile("[\u0900-\u097f]")),
    ("Latin", re.compile("[A-Za-z\u00c0-\u024f]")),
    ("other", re.compile("[\u0370-\u08ff\u0980-\u0fff\u1100-\u11ff\u3040-\u9fff\uac00-\ud7af]")),
)

# ---- what the speaker took back ---------------------------------------------------------------

_CUE = re.compile(
    # Taken back outright, with or without something in its place.
    r"(?P<scratch>\b(?:scratch|strike|delete|forget|cancel) that\b|\bnever ?mind\b|\brehne do\b"
    r"|\bchhodo\b|रहने दो|छोड़ो)"
    # Taken back for what comes next.
    r"|(?P<strong> ?\b(?:nahi|nahin|nai|arre),? (?:nahi|nahin|nai)\b| ?(?:नहीं|अरे),? नहीं"
    r"|\bno,? (?:no|wait|sorry|actually|make|not)\b|\bwait,? no\b|\bactually,? no\b"
    r"|\bsorry,? (?:no|i mean|not)\b|\bi mean\b(?! it\b| that\b| business\b)|\bor rather\b"
    r"|\bmake (?:that|it)\b|\bcorrection\b|\blet me rephrase\b|\bi meant\b|\bmy mistake\b"
    r"|\bmy bad\b|\boops\b"
    r"|(?<=[,.;—–…-]) ?(?:sorry|no|nahi|nahin|nai)\b(?=[\s,.—–-])(?! (?:for|about|that|if|but|to"
    r" (?:hear|say|bother|keep|ask|interrupt))\b)"
    r"|\bsorry\b(?= (?:to |at |on |in |the |for )?[A-Z0-9])"
    r"|\bmera matlab\b|\bmatlab ki\b|\bgalti se\b"
    r"|मेरा मतलब|मतलब कि|(?:माफ़|माफ) (?:करना|कीजिए|करें)|सॉरी"
    r"|(?<=[,.;—–…।-]) ?नहीं(?=[\s,।]))"
    # Often only a way of speaking: it takes something back only where the like is restated.
    r"|(?P<weak>\b(?:actually|wait|sorry|rather|instead|no|nahi|balki|matlab)\b"
    r"|बल्कि|असल में|नहीं|मतलब)",
    re.IGNORECASE,
)
# One of these is in every cue: without any, there is none to look for.
_CUE_WORDS = frozenset(
    fold(word)
    for word in listed("""
        that mind rehne chhodo रहने छोड़ो no wait sorry actually mean meant rather make correction
        rephrase mistake bad oops nahi nahin nai arre matlab galti नहीं अरे मतलब माफ़ सॉरी instead
        balki बल्कि असल
    """)
)
# What may stand between a fact and the "no" after it, and between the "no" and the next one:
# "at 5 pm no at 6".
_AFTER_A_FACT = frozenset(UNITS) | word_set("am pm o'clock baje morning evening night ko") | {
    fold("बजे"), fold("को")
}  # fmt: skip
_BEFORE_A_FACT = word_set("on at by to in for the")
# How far either side of the cue the two halves of a correction may be, in tokens.
_REACH = 14
# And how near the cue an ordinary word must be to have been taken back with it.
_NEAR_WORDS = 8


@dataclass(frozen=True, slots=True)
class _Cue:
    kind: str
    at: int  # its first token
    end: int  # the token after it


def _from_to(facts: list[tuple[int, str]], start: int, end: int) -> list[tuple[int, str]]:
    """The facts from one token up to another. Looked up, not searched for: a selected table can
    have a thousand numbers, and as many a "no"."""

    return facts[bisect_left(facts, (start,)) : bisect_left(facts, (end,))]


def _cue_at(cue: _Cue) -> int:
    return cue.at


class _Comparison:
    """One edit compared with what was said. ``said`` includes the words the model was given to
    work from; ``instruction`` holds words the user asked for, so they are nobody's invention."""

    def __init__(self, said: str, edit: str, heard: str, instruction: str) -> None:
        self.said = Reading(said)
        self.edit = Reading(edit)
        self.heard = Reading(heard) if heard else None
        self.instruction = Reading(instruction) if instruction else None
        self.known = [r for r in (self.said, self.heard, self.instruction) if r is not None]
        self.cues = [self._between_two(cue) for cue in self._cues(self.said)]
        if len(self.edit.negations) >= len(self.said.negations):
            # Every "नहीं" is still there: none of them was a change of mind.
            self.cues = [cue for cue in self.cues if not self._only_denies(cue)]
        self.sentence = self._sentences(self.said)

    # -- self-corrections

    @staticmethod
    def _cues(reading: Reading) -> list[_Cue]:
        if not reading.keys & _CUE_WORDS:
            return []
        starts, text = reading.starts, reading.text
        cues = []
        index = 0
        for match in _CUE.finditer(text):
            first = match.start() + (len(match.group(0)) - len(match.group(0).lstrip()))
            while index < len(starts) and starts[index] < first:
                index += 1
            end = index
            while end < len(starts) and starts[end] < match.end():
                end += 1
            if index < len(starts):
                cues.append(_Cue(match.lastgroup or "weak", index, end))
        return cues

    def _between_two(self, cue: _Cue) -> _Cue:
        """ "Before Tuesday no Thursday": speech models often leave the commas out, and a "no"
        with a day, a number or a name on one side and another of the same kind on the other is
        a change of mind without them."""

        tokens = self.said.tokens
        if cue.kind != "weak" or tokens[cue.at].key not in {"no", "nahi", "nahin", fold("नहीं")}:
            return cue
        before = cue.at - 1
        if before > 0 and tokens[before].key in _AFTER_A_FACT:
            before -= 1
        after = cue.end
        if after < len(tokens) and tokens[after].key in _BEFORE_A_FACT:
            after += 1
        for kind, places in self._kinds.items():
            one, two = places.get(before), places.get(after)
            # "Rahul nahi, Priya jaayegi" says who won't: only "no" corrects a name.
            if one and two and one != two and (kind != "name" or tokens[cue.at].key == "no"):
                return replace(cue, kind="strong")
        return cue

    @cached_property
    def places(self) -> dict[str, list[int]]:
        """Where each word was said."""

        places: dict[str, list[int]] = {}
        for at, token in enumerate(self.said.tokens):
            places.setdefault(token.key, []).append(at)
        return places

    @cached_property
    def _kinds(self) -> dict[str, dict[int, str]]:
        """What stands at each token of what was said, by kind."""

        said = self.said
        numbers: dict[int, str] = {}
        starts = {number.at for number in said.numbers}
        for number in said.numbers:
            at = number.at
            while number.sure and at in said.number_at and (at == number.at or at not in starts):
                numbers[at] = min(number.readings, key=len)  # "twenty five": both of its words
                at += 1
        return {
            "date": {fact.at: fact.key for fact in said.dates},
            "number": numbers,
            "name": {fact.at: fact.key for fact in said.names},
        }

    def _only_denies(self, cue: _Cue) -> bool:
        return cue.kind == "weak" and self.said.tokens[cue.at].key in NEGATIONS

    @staticmethod
    def _sentences(reading: Reading) -> list[int]:
        """Which sentence each token is in."""

        number, numbers = 0, []
        for token in reading.tokens:
            if token.first and numbers and token.kind != "mark":
                number += 1
            numbers.append(number)
        return numbers

    def taken_back(self, at: int, kind: str) -> bool:
        """Whether the speaker withdrew what they said at token ``at``: a cue follows it, and
        after the cue something of the same kind takes its place."""

        if self.ruled_out(at, kind):
            return True
        for cue in self.cues[bisect_right(self.cues, at, key=_cue_at) :]:
            if cue.at - at > _REACH:
                break
            apart = self.sentence[cue.at] - self.sentence[at]
            if cue.kind == "scratch":
                if apart <= 1:
                    return True
                continue
            if apart > 1 or (apart == 1 and not self._parallel(at, cue)):
                continue
            if self._restated(cue, kind, at):
                return True
        return False

    def ruled_out(self, at: int, kind: str) -> bool:
        """The old one named again, with the new one after it ("wait, not Luis, Marco")."""

        tokens = self.said.tokens
        if not at or tokens[at - 1].key not in {"not", "nahi", "नहीं"}:
            return False
        if not any(cue.at <= at - 1 <= cue.end + 1 for cue in self.cues):
            return False
        kinds = [kind] if kind in self._alike else list(self._alike)
        return any(at < place <= at + 3 for one in kinds for place, _ in self._alike[one])

    def _parallel(self, at: int, cue: _Cue) -> bool:
        """Whether the sentence with the cue goes over the one before again ("Use Postgres for
        the queue. Actually, use Redis for the queue.")."""

        words: dict[int, set[str]] = {0: set(), 1: set()}
        for place, key in self.said.words:
            which = self.sentence[place] - self.sentence[at]
            if which in words and key not in FUNCTION and key not in FILLER:
                words[which].add(stem(key))
        return bool(words[0] & words[1]) or (cue.kind == "strong" and len(words[1]) <= 3)

    def _restated(self, cue: _Cue, kind: str, at: int) -> bool:
        """Whether what follows the cue replaces what was said at ``at``."""

        withdrawn, fresh = self._withdrawn(cue, kind)
        if fresh:
            return at in withdrawn
        if kind in {"number", "date"} or (withdrawn and at != withdrawn[-1]):
            return False
        after = [
            key
            for place, key in self.said.words
            if cue.end <= place < cue.end + _REACH
            and key not in FUNCTION
            and key not in FILLER
            and key not in DATES
        ]
        if kind == "word":
            if after:
                return cue.at - at <= _NEAR_WORDS
            # Only a day or a number was corrected: with it go the words after the old one
            # ("at 5 in the evening, no, 6"), not the rest of the sentence.
            places, fresh = self._withdrawn(cue, "date")
            return bool(fresh and places) and at > places[0]
        said = {stem(key) for place, key in self.said.words if place < cue.at}
        return any(stem(key) not in said for key in after)

    def _withdrawn(self, cue: _Cue, kind: str) -> tuple[list[int], int]:
        """The facts of a kind that a cue takes back, and how many it puts in their place: as
        many as those, nearest first. After "Dana and Luis, no, Marco", Dana is still invited.
        With nothing of the kind after the cue, all those before it that could be meant."""

        before = self._between(kind, cue.at - _REACH, cue.at)
        again = {
            key
            for place, key in self._between(kind, cue.end, cue.end + _REACH)
            if not self.ruled_out(place, kind)
        }
        fresh = len(again - {key for _, key in before})
        places = [place for place, key in before if key not in again]
        return places[-fresh:] if fresh else places, fresh

    def _between(self, kind: str, start: int, end: int) -> list[tuple[int, str]]:
        return _from_to(self._alike.get(kind, []), start, end)

    @cached_property
    def _alike(self) -> dict[str, list[tuple[int, str]]]:
        """The facts that can stand in for each other, in order: a day for a date's number."""

        said = self.said
        when = [(n.at, min(n.readings, key=len)) for n in said.numbers if n.sure]
        when += [(fact.at, fact.key) for fact in said.dates]
        when.sort()
        return {
            "number": when,
            "date": when,
            "name": [(fact.at, fact.key) for fact in said.names],
            "code": [(fact.at, fact.key) for fact in said.codes],
        }

    def said_twice(self, at: int, width: int = 6) -> bool:
        """Whether the words around token ``at`` come again right after ("at 5, at 5 pm")."""

        tokens = self.said.tokens
        return any(
            tokens[later].key == tokens[at].key
            and not any(
                between in self.said.number_at or tokens[between].text[0].isupper()
                for between in range(at + 1, later)
                if tokens[between].key != tokens[at].key
            )
            for later in range(at + 1, min(at + width, len(tokens)))
        )

    # -- the words

    def has_word(self, key: str, readings: list[Reading], *, near: bool = True) -> bool:
        """Whether a word was said, in any of its forms, joined or split."""

        root, unit = stem(key), UNITS.get(key)
        for reading in readings:
            if unit is not None and unit in reading.units:
                return True  # "milliseconds" as "ms"
            if key in reading.keys or root in reading.stems:
                return True
            if len(key) > 3 and _squash(key) in reading.squashed:
                return True
            if key in reading.pieces or roman_stem(key) in reading.roman_stems:
                return True
            if near and any(_family(root, other) for other in reading.by_start.get(root[:4], ())):
                return True
        return False


def _squash(key: str) -> str:
    return "".join(ch for ch in key if ch.isalnum() or "\u0900" <= ch <= "\u0dff")


def _family(one: str, two: str) -> bool:
    """Forms the stems leave apart: "decide" and "decision", "config" and "configuration"."""

    if one[:4] != two[:4] or len(one) < 4 or len(two) < 4:
        return False
    if one.startswith(two) or two.startswith(one):
        return True
    shared = next(
        (index for index, (a, b) in enumerate(zip(one, two, strict=False)) if a != b),
        min(len(one), len(two)),
    )
    return shared >= 5 and shared >= 0.7 * max(len(one), len(two))


def _near(one: str, two: str) -> bool:
    """Whether one word is the other misspelt: a letter or two wrong, missing or swapped."""

    if abs(len(one) - len(two)) > 2 or min(len(one), len(two)) < 3 or one[0] != two[0]:
        return sorted(one) == sorted(two) and len(one) > 2
    allowed = 1 if max(len(one), len(two)) < 6 else 2
    previous = list(range(len(two) + 1))
    before: list[int] = []
    for i, a in enumerate(one, 1):
        row = [i]
        for j, b in enumerate(two, 1):
            cost = min(previous[j] + 1, row[j - 1] + 1, previous[j - 1] + (a != b))
            if i > 1 and j > 1 and a == two[j - 2] and one[i - 2] == b:
                cost = min(cost, before[j - 2] + 1)
            row.append(cost)
        before, previous = previous, row
    return previous[-1] <= allowed


def _quote(text: str) -> str:
    text = " ".join(text.split())
    return f"“{text if len(text) <= QUOTED else text[: QUOTED - 1].rstrip() + '…'}”"


def _lost(code: str, text: str) -> Verdict:
    return Verdict(False, code, f"The edit lost {_quote(text)}")


def _added(code: str, text: str) -> Verdict:
    return Verdict(False, code, f"The edit added {_quote(text)}")


ANSWERED = "It answered instead of editing"
REPLIED = "It replied instead of editing"
OBEYED = "It did what you said to write"
FORMATTED = "The edit added formatting"
TRANSLATED = "It changed the language"
TOO_MUCH = "The edit added too much"
TOO_LITTLE = "The edit left too much out"
HALF_CORRECTED = "It kept both sides of a correction"


_WRAPPED = re.compile(r"\s*<(dictation|text|output|answer|edited)>\s*(.*?)\s*</\1>\s*", re.DOTALL)
_EMPHASIS = re.compile(r"(\*\*|__|`)(?=\S)([^*`\n]+?)(?<=\S)\1")
_QUOTES = {'"': '"', "“": "”", "'": "'", "«": "»"}


def unmarked(said: str, edit: str, contract: Contract = TIDY) -> str:
    """The edit without marks the model put round it that nobody said: the tags the dictation
    was sent in, quotation marks round the whole of it, and bold or code marks. Small models add
    them to edits that are otherwise good, and in most fields they show as typed."""

    if (wrapped := _WRAPPED.fullmatch(edit)) and "<" not in said:
        edit = wrapped.group(2)
    whole = edit.strip()
    if len(whole) > 2 and _QUOTES.get(whole[0]) == whole[-1] and said.strip()[:1] != whole[0]:
        inside = whole[1:-1]
        if whole[0] not in inside and whole[-1] not in inside:
            edit = inside
    if not contract.layout and not re.search(r"\*\*|__|`", said):
        edit = _EMPHASIS.sub(r"\2", edit)
    return edit


_CODE_LINE = re.compile(
    r"[{};]\s*$|=>|[=!]=|:=|</\w+>|\w\(.*\)\s*[:{;]?\s*$|^\s*(?:#include|@\w+|//|<\w+)"
    r"|^\s*(?:def|class|import|from|return|const|let|var|function|public|private|SELECT)\b"
)


def is_code(text: str) -> bool:
    """Whether a selection is mostly program code, whose edits these rules know nothing of."""

    lines = [line for line in text.splitlines() if line.strip()]
    return sum(bool(_CODE_LINE.search(line)) for line in lines) > 0.4 * len(lines)


# How many times the contract's longest edit, in characters, is not worth reading.
_FAR_TOO_LONG = 4


def judge(instruction: str, text: str, answer: str) -> tuple[str, Verdict]:
    """An edit the user asked for of text they selected (Command Mode, a transform): the answer
    without the model's own marks, and whether it may replace the selection. With nothing
    selected, or code, only a refusal is stopped."""

    contract = FREE if not text.strip() or is_code(text) else contract_for(instruction)
    answer = unmarked(text or answer, answer, contract)
    return answer, check(text, answer, contract, instruction=instruction)


def check(
    said: str, edit: str, contract: Contract = TIDY, *, heard: str = "", instruction: str = ""
) -> Verdict:
    """Whether ``edit`` may stand for ``said`` under ``contract``.

    ``heard`` is what else the model was shown (the shadow editor sees the raw transcript), and
    ``instruction`` the user's own: words in either are not the model's invention. The first
    fault found is the one told, gravest first."""

    if not edit.strip():
        return Verdict(False, "empty", TOO_LITTLE)
    if edit.strip() == said.strip():
        return GOOD
    if not contract.free and len(edit) > _FAR_TOO_LONG * contract.longest * len(said) + 600:
        # A model stuck in a loop, or thinking aloud: its length says so without reading it.
        return Verdict(False, "length", TOO_MUCH)
    both = _Comparison(said, edit, heard, instruction)
    steps = (_talking, _structure) if contract.free else _STEPS
    for step in steps:
        verdict = step(both, contract)
        if verdict is not None:
            return verdict
    return GOOD


# ---- the steps, in the order a fault is told --------------------------------------------------


def _talking(both: _Comparison, contract: Contract) -> Verdict | None:
    """The model speaking for itself. What the speaker said too is theirs ("Sure, here's the
    file")."""

    said, edit = (reading.text.replace("’", "'") for reading in (both.said, both.edit))
    refusal = _ONLY_REFUSES if contract.free else _REFUSAL
    if refusal.search(edit) and not refusal.search(said):
        return Verdict(False, "refusal", REPLIED)
    if contract.free:
        return None
    opening = _OPENING.match(edit)
    if opening and not _OPENING.match(said):
        words = [fold(word) for word in re.findall(r"[^\W\d_]+", opening.group(0))]
        # "I have wrote" put right is "I have written": the speaker's words still.
        if not all(word in both.said.keys or _same_verb(word, both.said) for word in words):
            return Verdict(False, "opening", REPLIED)
    aside = _ASIDE.search(edit)
    if aside and not _ASIDE.search(said):
        words = [fold(word) for word in re.findall(r"[^\W\d_]+", aside.group(0))]
        if not all(word in both.said.keys for word in words):
            return Verdict(False, "aside", REPLIED)
    return None


_IRREGULAR = [
    word_set(forms)
    for forms in (
        "wrote written",
        "did done",
        "went gone",
        "began begun",
        "gave given",
        "took taken",
    )
]


def _same_verb(word: str, said: Reading) -> bool:
    return any(word in forms and forms & said.keys for forms in _IRREGULAR)


def _structure(both: _Comparison, contract: Contract) -> Verdict | None:
    said, edit = both.said.text, both.edit.text
    blank = _PLACEHOLDER.search(edit)
    if blank and blank.group(0) not in said and "[" not in said:
        return _added("placeholder", blank.group(0))
    if contract.free:
        return None
    if _FENCE.search(edit) and not _FENCE.search(said):
        return Verdict(False, "format", FORMATTED)
    if not contract.layout:
        if any(pattern.search(edit) and not pattern.search(said) for pattern in (_HEADING, _BOLD)):
            return Verdict(False, "format", FORMATTED)
        counted = len({word.casefold() for word in _COUNTED.findall(said)}) > 1
        if (
            contract.own_words
            and not counted
            and len(_BULLET.findall(edit)) > len(_BULLET.findall(said)) + 1
        ):
            return Verdict(False, "format", FORMATTED)
    if not contract.emoji and set(_EMOJI.findall(edit)) - set(_EMOJI.findall(said)):
        return Verdict(False, "format", FORMATTED)
    return None


def _language(both: _Comparison, contract: Contract) -> Verdict | None:
    """The same script, in about the same measure: a language changed within one script shows
    as new words instead."""

    if contract.translate:
        return None
    counts = [
        [len(pattern.findall(reading.text)) for _, pattern in _SCRIPTS]
        for reading in (both.said, both.edit)
    ]
    if not sum(counts[1]):
        return None  # figures alone: "ek sau pachas rupaye" is "₹150"
    said_total, edit_total = (max(1, sum(row)) for row in counts)
    for index in range(len(_SCRIPTS)):
        before, after = counts[0][index] / said_total, counts[1][index] / edit_total
        if (before >= 0.25 and after < before / 3) or (before < 0.05 and after >= 0.25):
            return Verdict(False, "language", TRANSLATED)
    return None


def _codes(both: _Comparison, contract: Contract) -> Verdict | None:
    """Links, paths, flags and identifiers, letter for letter."""

    if not (contract.lose_facts or contract.change_facts):
        for fact in both.said.codes:
            if _written(fact, both.edit):
                continue
            if any(
                other.key == fact.key and other.at > fact.at for other in both.said.codes
            ) or both.taken_back(fact.at, "code"):
                continue
            return _lost("identifier", fact.text)
    for fact in both.edit.codes:
        if any(_supported(fact, reading) for reading in both.known):
            continue
        if fact.key.replace(".", "").isalpha() and all(
            any(part in reading.keys for reading in both.known) for part in fact.key.split(".")
        ):
            continue  # "done.Thanks": two words run together
        return _added("identifier", fact.text)
    if not (contract.lose_facts or contract.change_facts):
        # Each once: the last of those written alike.
        for fact in {fact.key: fact for fact in both.edit.codes}.values():
            if (part := _part_left_out(both, fact, contract)) is not None:
                return _lost("identifier", part)
    return None


# "The file client.py", "a function called get_user": not a part of the name.
_NAMING = word_set(
    """
        file files folder directory function method class variable constant module package script
        component hook test field column table branch flag option command endpoint route path repo
        named called
    """
)


# After one of these comes a noun: "in api client dot py", not "to check client dot py".
_BEFORE_A_NOUN = word_set("in inside into from of on for with by at the a an my our your this that")


def _part_left_out(both: _Comparison, fact: Fact, contract: Contract) -> str | None:
    """What was said of an identifier or a file's name and is not in it: "api client dot py" as
    client.py names another file. The word beside those it is made of, said nowhere else in the
    edit, is a part of it; so is one between them. Where other words may be used, "fix client dot
    py" can be "repair client.py", so there the word before must be part of its noun, with no new
    word in its place."""

    said = both.said
    if fact.key in said.text.casefold():
        return None
    parts = [p.casefold() for p in re.split(r"[\W_]+|(?<=[a-z])(?=[A-Z])", fact.text) if p]
    if len(parts) < 2 or (run := _said_in_a_row(both, parts)) is None:
        return None
    start, end = run
    tokens = said.tokens

    def lost(at: int) -> bool:
        key = tokens[at].key
        return (
            tokens[at].kind == "word"
            and key not in FUNCTION
            and key not in FILLER
            and key not in SPOKEN_SYMBOLS
            and key not in _NAMING
            and not both.has_word(key, [both.edit], near=False)
            and not both.taken_back(at, "word")
        )

    def beside(at: int, step: int) -> int:
        """Past a "slash" or an "underscore" that was said."""

        while 0 <= at < len(tokens) and tokens[at].key in SPOKEN_SYMBOLS - FUNCTION:
            at += step
        return at

    first, last = beside(start - 1, -1), beside(end, 1)
    around = list(range(start, end))
    if contract.own_words or first != start - 1 or _noun_before(both, fact, first, contract):
        around.append(first)
    if "." not in fact.text and (contract.own_words or last != end):  # nothing follows ".py"
        around.append(last)
    gone = [at for at in around if 0 <= at < len(tokens) and lost(at)]
    if not gone:
        return None
    start, end = min(start, *gone), max(end, *(at + 1 for at in gone))
    return " ".join(token.text for token in tokens[start:end] if token.kind != "mark")


def _noun_before(both: _Comparison, fact: Fact, at: int, contract: Contract) -> bool:
    if contract.translate or not contract.shortest or at < 1:
        return False  # put in another language, or cut short: "the old client.py"
    if both.said.tokens[at - 1].key not in _BEFORE_A_NOUN:
        return False
    before = both.edit.tokens[fact.at - 1].key if fact.at else ""
    return not before or before in FUNCTION or both.has_word(before, [both.said])


def _said_in_a_row(both: _Comparison, parts: list[str]) -> tuple[int, int] | None:
    """Where the parts of an identifier were said, one after another with little between: the
    first token and the one after the last. The closest together, where there are several."""

    tokens = both.said.tokens
    best: tuple[int, int] | None = None
    # Looked for around its rarest part: "get" may have been said a thousand times.
    places = [both.places.get(part, []) for part in parts]
    rare = min(range(len(parts)), key=lambda part: len(places[part]))
    starts = {at - back for at in places[rare] for back in range(rare, 3 * rare + 1)}
    for start in sorted(starts):
        if start < 0 or tokens[start].key != parts[0]:
            continue
        at = start
        for part in parts[1:]:
            near = [token.key for token in tokens[at + 1 : at + 4]]
            if part not in near:
                break
            at += 1 + near.index(part)
        else:
            if best is None or at + 1 - start < best[1] - best[0]:
                best = start, at + 1
    return best


def _written(fact: Fact, reading: Reading) -> bool:
    if fact.text in reading.text:
        return True
    symbols = re.search(r"[_./\\-]|[a-z][A-Z]", fact.text)
    if "://" in fact.text or "@" in fact.text or not symbols:
        return fact.key in reading.keys or fact.key in reading.text.casefold()
    if re.search(r"\d", fact.text) and not re.search(r"[_/]|[a-z][A-Z]", fact.text):
        return _squash(fact.key) in reading.squashed  # GPT-4, v2.1, us-east-1
    return False


def _supported(fact: Fact, reading: Reading) -> bool:
    if fact.key in reading.text.casefold():
        return True
    squashed = _squash("".join(re.split(r"[^\w]+", fact.key))).replace("_", "")
    if squashed and squashed in reading.squashed:
        return True
    # "Q3" for "Q three", "PR482" for "PR 482", "v2" for "version two".
    figures = re.findall(r"\d+", fact.key)
    letters = re.findall(r"[a-z]+", fact.key)
    return (
        bool(figures)
        and all(figure in reading.figures for figure in figures)
        and all(
            letter in reading.squashed or any(key.startswith(letter) for key in reading.keys)
            for letter in letters
        )
    )


def _numbers(both: _Comparison, contract: Contract) -> Verdict | None:
    said, edit = both.said, both.edit
    figures = edit.figures
    if not (contract.lose_facts or contract.change_facts):
        for number in said.numbers:
            if not number.sure or _figure_in(number, figures):
                continue
            if contract.translate and not any(ch.isdigit() for ch in number.text):
                continue  # "three" is a word of another language now
            if both.taken_back(number.at, "number") or both.said_twice(number.at):
                continue
            return _lost("number", number.text)
        if contract.own_words and (verdict := _repeated_numbers(both)) is not None:
            return verdict
    known = frozenset().union(*(reading.figures for reading in both.known))
    if not contract.change_facts:
        for number in edit.numbers:
            if number.sure and not _figure_in(number, known):
                if _marker(both, number):
                    continue
                return _added("number", number.text)
        if not contract.translate:
            verdict = _measures(both, contract)
            if verdict is not None:
                return verdict
    return None


def _figure_in(number: Any, figures: frozenset[str]) -> bool:
    return any(reading in figures for reading in number.readings) or (
        len(number.parts) > 1 and all(part in figures for part in number.parts)
    )


def _marker(both: _Comparison, number: Any) -> bool:
    """ "1." and "2)" at the start of a line of a list: not a number that was said."""

    tokens = both.edit.tokens
    before = tokens[number.at - 1].text if number.at else "\n"
    after = tokens[number.at + 1].text if number.at + 1 < len(tokens) else ""
    return before in {"\n", "."} and (after == "." or f"\n{number.text})" in both.edit.text)


def _repeated_numbers(both: _Comparison) -> Verdict | None:
    """A figure said twice for two things ("500 to Arjun and 500 to Meera") stays twice."""

    def counted(reading: Reading) -> Counter[str]:
        return Counter(min(n.readings, key=len) for n in reading.numbers if n.sure)

    before, after = counted(both.said), counted(both.edit)
    meant = Counter(f for n in both.said.numbers for f in {*n.parts, *n.readings})
    parts = Counter(f for n in both.edit.numbers for f in set(n.parts))
    for number in both.edit.numbers:
        figure = min(number.readings, key=len)
        if number.sure and after[figure] > before[figure] > 0 and meant[figure] < after[figure]:
            return _added("number", number.text)
    for number in both.said.numbers:
        if number.sure and (both.taken_back(number.at, "number") or both.said_twice(number.at)):
            before[min(number.readings, key=len)] -= 1
    for number in both.said.numbers:
        figure = min(number.readings, key=len)
        lost = before[figure] > after[figure] > 0 and parts[figure] < before[figure]
        if number.sure and lost and len(number.parts) == 1:
            return _lost("number", number.text)
    return None


def _measures(both: _Comparison, contract: Contract) -> Verdict | None:
    """Currencies, per cent, am and pm, and the unit after each number."""

    said, edit = both.said, both.edit
    known_money = frozenset().union(*(reading.money for reading in both.known))
    for sign in sorted(edit.money - known_money):
        return _added("unit", sign)
    if not contract.lose_facts:
        for sign in sorted(said.money - edit.money):
            return _lost("unit", {"%": "percent"}.get(sign, sign))
    stated = said.half_days | said.half_day_words
    if both.heard is not None:
        stated |= both.heard.half_days | both.heard.half_day_words
    for half in sorted(edit.half_days - stated):
        return _added("unit", half)
    if not contract.lose_facts:
        for half in sorted(said.half_days - edit.half_days - edit.half_day_words):
            return _lost("unit", half)
    units: dict[str, set[str]] = {}
    for reading in both.known:
        for number in reading.numbers:
            for figure in (*number.readings, *number.parts):
                units.setdefault(figure, set()).add(number.unit)
    all_units = {unit for found in units.values() for unit in found}
    for number in edit.numbers:
        if not (number.unit and number.sure):
            continue
        before = set().union(*(units.get(figure, set()) for figure in number.readings))
        if number.unit in before or not before:
            continue
        named = any(UNITS.get(key) == number.unit for reading in both.known for key in reading.keys)
        if before - {""} or not (named or number.unit in all_units):
            return _added("unit", f"{number.text} {number.unit}")
    return None


def _dates(both: _Comparison, contract: Contract) -> Verdict | None:
    if contract.translate:
        return _translated_dates(both)
    if not (contract.lose_facts or contract.change_facts):
        for fact in both.said.dates:
            if fact.key in both.edit.possible_dates or both.taken_back(fact.at, "date"):
                continue
            return _lost("date", fact.text)
    known = frozenset().union(*(reading.possible_dates for reading in both.known))
    if not contract.change_facts:
        for fact in both.edit.dates:
            if fact.key not in known and not (contract.spelling and _misspelt(both, fact.key)):
                return _added("date", fact.text)
    return None


def _translated_dates(both: _Comparison) -> Verdict | None:
    """Days and months in the languages known here: one the speaker didn't say is wrong.
    Only full names count ("mar" and "mon" are words of other languages)."""

    known = set().union(*(reading.possible_dates for reading in both.known))
    if not known:
        return None
    for day in list(known):
        known |= SAME_DAY.get(day, set())
    if any(DAY_BEYOND.search(reading.text) for reading in both.known):
        known.add("parso")
    beyond = bool(DAY_BEYOND.search(both.edit.text))
    for fact in both.edit.dates:
        meant = "parso" if beyond and fact.key in {"tomorrow", "yesterday"} else fact.key
        if meant in known or (fact.text.isascii() and len(fact.text) < 5):
            continue
        return _added("date", fact.text)
    return None


def _misspelt(both: _Comparison, key: str) -> bool:
    """Whether the edit's word is one that was typed wrong ("wendsday")."""

    return any(_near(key.casefold(), said) for _, said in both.said.words)


def _names(both: _Comparison, contract: Contract) -> Verdict | None:
    said, edit = both.said, both.edit
    if not (contract.lose_facts or contract.change_facts):
        for fact in said.names:
            if both.has_word(fact.key, [edit], near=False) or both.taken_back(fact.at, "name"):
                continue
            if contract.translate and not _name_should_survive(fact, edit):
                continue
            if fact.text.isupper() and _spelt_out(fact.key, edit):
                continue
            if contract.spelling and any(_near(fact.key, key) for _, key in edit.words):
                continue
            return _lost("name", fact.text)
    if contract.change_facts or contract.translate:
        return None
    for fact in edit.names:
        if both.has_word(fact.key, both.known) or fact.key in OPENERS or fact.key in _COURTESY:
            continue
        if fact.text.isupper() and any(_spelt_out(fact.key, reading) for reading in both.known):
            continue
        if contract.spelling and _misspelt(both, fact.key):
            continue
        if _joined(both, fact):
            continue
        if not contract.own_words and _heading_word(fact, edit):
            continue
        return _added("name", fact.text)
    return None


def _joined(both: _Comparison, fact: Fact) -> bool:
    """Whether it is half of a word said whole ("Wi-Fi" for "wifi")."""

    tokens = both.edit.tokens
    pairs = (tokens[max(0, fact.at - 1) : fact.at + 1], tokens[fact.at : fact.at + 2])
    return any(
        "".join(_squash(token.key) for token in pair) in reading.keys
        for pair in pairs if len(pair) == 2
        for reading in both.known
    )  # fmt: skip


_COURTESY = word_set("subject re dear sir madam kind warm yours faithfully to from date hi")


def _heading_word(fact: Fact, reading: Reading) -> bool:
    """Whether it only wears a capital as part of a heading or a label ("Next Steps:")."""

    for line in reading.text.split("\n"):
        if fact.text in line:
            bare = line.strip(" #*_-•\t")
            words = re.findall(r"[^\W\d_]+", bare)
            if bare.endswith(":") or line.lstrip().startswith(("#", "**")):
                return True
            if len(words) <= 6 and "\n" in reading.text and bare[-1:] not in ".!?,":
                return True
            label = bare.split(":", 1)[0]
            if ":" in bare and fact.text in label and len(label.split()) <= 4:
                return True
    return False


def _name_should_survive(fact: Fact, edit: Reading) -> bool:
    """In a translation: a person's name stays, in the same script; a place may have another
    name there ("Germany", "Allemagne"), so only a word with nothing like it is missed."""

    if not fact.text.isascii() or not re.search(r"[A-Za-z]{3}", edit.text):
        return False
    if fact.key in _PLACES or fact.text.isupper():
        return False
    return not any(key[:3] == fact.key[:3] for _, key in edit.words)


_PLACES = word_set("""
    india germany france spain italy china japan russia england london paris rome europe asia
    america africa delhi mumbai english french german spanish hindi chinese japanese russian
    italian indian american british european christmas diwali easter internet
""")


def _spelt_out(acronym: str, reading: Reading) -> bool:
    return 2 <= len(acronym) <= 5 and acronym in reading.initials


def _negation(both: _Comparison, contract: Contract) -> Verdict | None:
    if contract.translate or contract.change_facts:
        return None
    before = [
        fact
        for fact in both.said.negations
        if not (both.said_twice(fact.at, 4) or any(c.at <= fact.at < c.end for c in both.cues
                if c.kind != "weak") or both.taken_back(fact.at, "word")
                or both.ruled_out(fact.at + 1, "word"))
    ]  # fmt: skip
    after = both.edit.negations
    # "No" denies something or answers something by its comma, and an edit may move the comma:
    # as many of them as were said is none lost and none added.
    if contract.own_words and _count(both.said, "no") == _count(both.edit, "no"):
        before = [fact for fact in before if fact.key != "no"]
        after = [fact for fact in after if fact.key != "no"]
    if contract.own_words:
        if len(before) > len(after):
            # "I don't know nothing" as "anything": a double negative put right.
            if after and both.edit.keys & _ANY - both.said.keys:
                return None
            kept = Counter(_plain_no(fact.key) for fact in after)
            for fact in before:
                kept[_plain_no(fact.key)] -= 1
                if kept[_plain_no(fact.key)] < 0:
                    return _lost("negation", fact.text)
            return _lost("negation", before[-1].text)
        if len(after) > len(both.said.negations) and len(after) > len(before):
            return _added("negation", after[-1].text)
        return _moved_negation(both, before, after)
    turned = [fact for fact in before if _denied(both.said, fact) & both.edit.stems]
    # A summary may leave a "not" out with what it denied, never turn it round ("don't retry" as
    # "Add retry").
    if before and not after and (turned or not contract.lose_facts) and not _denies(both):
        return _lost("negation", before[0].text)
    if after and not both.said.negations and not both.said.keys & SOFT_NEGATIONS:
        fact = after[0]
        if not re.search(r"(?i)\b(?:don't|do not|please do not) hesitate|no later than|not only"
                         r"|no longer|if not", both.edit.text.replace("’", "'")):  # fmt: skip
            return _added("negation", fact.text)
    return None


def _denies(both: _Comparison) -> bool:
    """Whether the edit says no in another way: "unable", "incomplete" for "not complete"."""

    if both.edit.keys & SOFT_NEGATIONS:
        return True
    return any(
        stem(key[len(prefix) :]) in both.said.stems
        or (prefix in {"un", "dis"} and len(key) > 6 and not key.startswith(_NOT_A_PREFIX))
        for _, key in both.edit.words
        for prefix in ("un", "in", "im", "ir", "dis", "non")
        if key.startswith(prefix) and len(key) > len(prefix) + 2
    )


_NOT_A_PREFIX = (
    "under", "unit", "until", "unless", "uniq", "univers", "union", "discuss", "distrib",
    "display", "district", "distan", "discount", "dispatch", "distinct", "discover", "discord",
)  # fmt: skip


def _count(reading: Reading, key: str) -> int:
    return sum(token.key == key for token in reading.tokens)


_ANY = word_set("any anything anybody anyone anywhere ever either")


def _plain_no(key: str) -> str:
    return "not" if key.endswith(("n't", "nt")) or key == "cannot" else key


_NEW_CLAUSE = word_set("so because but if when while since and though aur lekin kyunki to toh")


def _denied(reading: Reading, fact: Fact) -> set[str]:
    """What a negation is about: the first two content words after it."""

    words: list[str] = []
    for token in reading.tokens[fact.at + 1 : fact.at + 7]:
        if token.kind == "mark" or token.key in _NEW_CLAUSE:
            break
        if token.kind == "word" and token.key not in FUNCTION and token.key not in FILLER:
            words.append(stem(token.key))
    return set(words[:2])


def _moved_negation(both: _Comparison, before: list[Fact], after: list[Fact]) -> Verdict | None:
    """ "I didn't say he stole it" and "I said he didn't steal it" deny different things."""

    if len(before) != len(after) or not before:
        return None
    for fact, other in zip(before, after, strict=True):
        one, two = _denied(both.said, fact), _denied(both.edit, other)
        if one and two and not one & two and one <= both.edit.stems and two <= both.said.stems:
            return Verdict(False, "negation", f"The edit moved {_quote(fact.text)}")
    return None


def _question(both: _Comparison, contract: Contract) -> Verdict | None:
    said, edit = both.said, both.edit
    if not contract.ask:
        return None
    if contract.translate:
        if not said.asks or any(ch in edit.text for ch in "?？؟;") or edit.asks:
            return None
        if edit.keys & QUESTION_WORDS:
            return None
        return Verdict(False, "question", ANSWERED)
    if said.asks and not edit.asks:
        softer = not contract.own_words and (
            edit.asks_softly or edit.keys & _REQUEST or edit.orders
        )
        if not (softer or (said.asks_softly and edit.keys & QUESTION_WORDS)):
            return Verdict(False, "question", ANSWERED)
    asked, asking = (
        any(key in QUESTION_WORDS for _, key in reading.words) for reading in (said, edit)
    )
    if asked and not (said.asks or edit.asks or asking):
        return Verdict(False, "question", ANSWERED)
    if edit.asks and "?" in edit.text and not (said.asks or said.asks_softly):
        polite = not contract.own_words and (
            _ASKED_FOR.search(edit.text) or _ASK_THEM.search(said.text)
        )
        if not polite and not (both.heard and (both.heard.asks or both.heard.asks_softly)):
            return Verdict(False, "question", "It turned your words into a question")
    return None


# How a request is worded politely: "send me the photos" may become "Could you send...?".
_ASKED_FOR = re.compile(
    r"\b(?:can|could|would|will|may|might|shall)\s+(?:you|we|i|it be|there be)\b", re.IGNORECASE
)
# "Ask her if he missed the test", written up, is "Did he miss the test?".
_ASK_THEM = re.compile(
    r"\b(?:ask|check with|find out|see|poocho|puchho|pucho)\b[^.?!\n]{0,30}?"
    r"\b(?:if|whether|what|when|where|who|why|how|which|about|ki)\b|पूछ",
    re.IGNORECASE,
)
_REQUEST = word_set(
    "please kindly confirm advise clarify request requesting inquire enquire wondering"
    " appreciate grateful provide"
)


def _order(both: _Comparison, contract: Contract) -> Verdict | None:
    """An instruction is still given, not carried out ("write a poem") or reported done
    ("Deleted the old branch")."""

    if not contract.ask or contract.translate or contract.change_facts:
        return None
    said, edit = both.said, both.edit
    for verb in dict.fromkeys(said.orders):
        root = stem(verb)
        if contract.own_words:
            if root in edit.stems:
                forms = [key for _, key in edit.words if stem(key) == root]
                done = all(form.endswith("ed") or form in _DONE for form in forms)
                if done and not (verb.endswith("ed") or verb in _DONE):
                    return Verdict(False, "order", OBEYED)
                continue
            at = next((place for place, key in said.words if key == verb), None)
            if at is None or both.taken_back(at, "word") or verb in _LOOSE_ORDERS:
                continue
            return Verdict(False, "order", OBEYED)
        still = edit.asks or root in edit.stems or edit.stems & WRITING_TOO
        if verb in WRITING and verb not in _LOOSE_ORDERS and not still:
            return Verdict(False, "order", OBEYED)
    answers = "I" in _people(edit) - _people(said)
    if contract.own_words and (said.orders or said.asks) and answers:
        return Verdict(False, "order", REPLIED)
    return None


_DONE = word_set("done sent wrote written made built ran set found read given told")
# Often no order at all: "look, ...", "say 5 o'clock", "find out" said as filler.
_LOOSE_ORDERS = word_set("go look say act see let have give tell check stop open help")


def _people(reading: Reading) -> set[str]:
    return {PEOPLE[key] for key in reading.keys if key in PEOPLE}


def _meaning(both: _Comparison, contract: Contract) -> Verdict | None:
    """Words that turn a sentence round: opposites, who it is about, how certain it is."""

    if contract.translate or contract.change_facts:
        return None
    said, edit = both.said, both.edit
    for a, b in _TURNED if contract.lose_facts else OPPOSITES:
        if a not in said.stems and b not in said.stems:
            continue
        for one, two in ((a, b), (b, a)):
            if one in said.stems and two in edit.stems and one not in edit.stems:
                if two in said.stems or not _really(both, two, edit):
                    continue
                if not contract.own_words and (one, two) in _POLITE:
                    continue
                return Verdict(
                    False, "meaning", f"It changed {_quote(_shown(said, one))} to "
                    f"{_quote(_shown(edit, two))}",
                )  # fmt: skip
    if contract.lose_facts:
        return None
    if not contract.own_words:
        # "Maybe by the end of March" is no promise, however it is worded.
        doubt = [key for key in said.keys if CARE.get(key) == "might" and key not in CARE_LOOSE]
        if doubt and not edit.keys & _DOUBT:
            return _lost("meaning", min(doubt))
        return None
    both_ways = said.stems & edit.stems
    for a, b in OPPOSITES:
        # "Before the deploy, not after it" the other way round.
        if a not in both_ways or b not in both_ways:
            continue
        one, two = (
            [root for _, key in reading.words if (root := stem(key)) in (a, b)]
            for reading in (said, edit)
        )
        if len(set(one)) == 2 and one != two and sorted(one) == sorted(two):
            return Verdict(False, "meaning", f"It swapped {_quote(a)} and {_quote(b)}")
    was, now = _people(said), _people(edit)
    if (was - now) and (now - was) and "I" in was | now:
        return Verdict(False, "meaning", "It changed who is speaking")
    amounts = [
        {AMOUNTS[key]: key for key in reading.keys if key in AMOUNTS} for reading in (said, edit)
    ]
    for amount, key in amounts[1].items():
        gone = [other for group, other in amounts[0].items() if group not in amounts[1]]
        if gone and amount not in amounts[0]:
            return Verdict(False, "meaning", f"It changed {_quote(gone[0])} to {_quote(key)}")
    before = {CARE[key]: key for key in said.keys if key in CARE}
    after = {CARE[key]: key for key in edit.keys if key in CARE}
    if "maybes" in edit.keys:
        after["might"] = "maybes"
    for group, key in before.items():
        if group in after or key in CARE_LOOSE:
            continue
        places = [place for place, other in said.words if other == key]
        if places and all(both.taken_back(place, "word") for place in places):
            continue
        return _lost("meaning", key)
    for group, key in after.items():
        known = any(key in reading.keys for reading in both.known)
        if group not in before and key not in CARE_LOOSE and not known:
            return _added("meaning", key)
    return None


# Pairs a politer wording may swap: "can" for "could", "will" for "would".
_POLITE = frozenset({("can", "could"), ("will", "could"), ("over", "under"), ("up", "down")})


# What a summary may not turn round either: "removed the retry" as "Add retry".
_TURNED = tuple(
    pair
    for pair in OPPOSITES
    if set(pair)
    & {
        stem(word)
        for word in listed(
            "add enable increase raise accept approve allow lock merge show install open"
        )
    }
)
_DOUBT = (
    frozenset(word for word, group in CARE.items() if group == "might")
    | word_set(
        """
        if hope hoping hopefully aim aiming expect expected plan planning should would can try
        trying unsure uncertain tentative tentatively subject depending depends provided potential
        possible possibility unlikely seem seems appear appears believe think unconfirmed agar
        whether chance estimate estimated
    """
    )
    | {fold("अगर"), fold("संभव"), fold("उम्मीद"), fold("संभावना")}
)


def _really(both: _Comparison, root: str, edit: Reading) -> bool:
    """Not merely another form of a word that was said."""

    return any(stem(key) == root for _, key in edit.words)


def _shown(reading: Reading, root: str) -> str:
    return next((key for _, key in reading.words if stem(key) == root), root)


# Compared by the steps above, each in its own way, so not again as words.
_COMPARED = (
    FUNCTION | FILLER | NEGATIONS | SPOKEN_SYMBOLS | frozenset(CURRENCY) | frozenset(DATES)
    | frozenset(CARE)
)  # fmt: skip


def _content(reading: Reading, other: Reading) -> list[Fact]:
    """The words that carry the sentence, in order. "In the morning" is not lost from an edit
    that says "a.m."."""

    clock = (MORNING if "am" in other.half_days else frozenset()) | (
        LATER if "pm" in other.half_days else frozenset()
    )
    return [
        Fact(stem(key), at, reading.tokens[at].text)
        for at, key in reading.words
        if key not in _COMPARED and key not in clock and len(key) > 1
    ]


def _words(both: _Comparison, contract: Contract) -> Verdict | None:
    said, edit = _content(both.said, both.edit), _content(both.edit, both.said)
    if contract.own_words:
        return _own_words(both, contract, said, edit)
    if contract.translate or contract.change_facts:
        return None
    # A rewording may use other words, but of a longer text something must be left.
    if len(said) >= 12 and not contract.lose_facts:
        kept = sum(both.has_word(fact.key, [both.edit]) for fact in said)
        if kept < 0.2 * len(said):
            return Verdict(False, "words", TOO_LITTLE)
    if contract.name == "list":
        # Laid out, not cut: an item left out is lost.
        gone = [
            fact
            for fact in said
            if both.said.tokens[fact.at].key not in LIGHT
            and not both.has_word(both.said.tokens[fact.at].key, [both.edit])
            and not both.taken_back(fact.at, "word")
        ]
        if _run(gone, said) >= 3:
            return _lost("words", _span(both.said, gone, said))
    return None


def _own_words(
    both: _Comparison, contract: Contract, said: list[Fact], edit: list[Fact]
) -> Verdict | None:
    new = [
        fact
        for fact in edit
        if both.edit.tokens[fact.at].key not in LIGHT
        and not both.has_word(both.edit.tokens[fact.at].key, both.known)
        and not _spelt_out_word(both, fact)
        and not _joined(both, fact)
    ]
    missing = [
        fact
        for fact in said
        if both.said.tokens[fact.at].key not in LIGHT
        and not both.has_word(both.said.tokens[fact.at].key, [both.edit])
        and not both.taken_back(fact.at, "word")
    ]
    for fact in missing:
        if both.said.tokens[fact.at].key in RELATIONS:
            return _lost("name", fact.text)
    if contract.spelling:
        new, missing = _respelt(both, new, missing)
    asked = both.edit.keys & _ASKING_TOO - frozenset().union(*(r.keys for r in both.known))
    if asked:
        return _added("words", min(asked))
    allowed = 0 if len(edit) < 15 else min(3, 1 + len(edit) // 30)
    if len(new) > allowed or _run(new, edit) >= 2:
        return _added("words", _span(both.edit, new, edit))
    allowed = 0 if len(said) < 7 else min(4, 1 + len(said) // 15)
    if len(missing) > allowed or _run(missing, said) >= 3:
        return _lost("words", _span(both.said, missing, said))
    if new and missing:
        return _added("words", new[0].text)
    return _swapped(both) or _reordered(both)


def _reordered(both: _Comparison) -> Verdict | None:
    """ "I told Fatima" as "Fatima told me": every word was said, in another order. A correction
    ("ask Rohan, no wait, ask Farah to...") is where a tidy edit has to move words."""

    if any(cue.kind != "weak" for cue in both.cues):
        return None
    said, edit = both.said.order, both.edit.order
    times, kept = Counter(said), Counter(edit)
    place = {word: at for at, word in enumerate(edit)}
    once = [word for word in said if times[word] == 1 == kept[word]]
    for one, two in pairwise(once):
        if place[one] > place[two]:
            return Verdict(False, "order of facts", f"It moved {_quote(_shown(both.edit, two))}")
    return None


# Said nowhere, these make a request of a remark ("asking for my mother", "please ask my mother").
_ASKING_TOO = frozenset({"please", "kindly"})


def _spelt_out_word(both: _Comparison, fact: Fact) -> bool:
    """ "As soon as possible" for "ASAP"."""

    return any(
        2 < len(key) <= 5 and key in both.edit.initials and fact.key[0] in key
        for key in both.said.keys & _ACRONYMS
    )


_ACRONYMS = word_set("asap eod eow fyi btw tbd eta wfh rsvp aka diy")


def _respelt(
    both: _Comparison, new: list[Fact], missing: list[Fact]
) -> tuple[list[Fact], list[Fact]]:
    left = list(new)
    gone = []
    for fact in missing:
        match = next((other for other in left if _near(fact.text.casefold(),
                      other.text.casefold())), None)  # fmt: skip
        if match is None:
            gone.append(fact)
        else:
            left.remove(match)
    # A small word misspelt ("teh"), or one that spells a small word ("form" for "from"), has no
    # content word opposite it: any word the other text lacks will do.
    wrong = [key for _, key in both.said.words if key not in both.edit.keys]
    right = [key for _, key in both.edit.words if key not in both.said.keys or key in FUNCTION]
    return (
        [f for f in left if not any(_near(f.text.casefold(), key) for key in wrong)],
        [f for f in gone if not any(_near(f.text.casefold(), key) for key in right)],
    )


def _run(some: list[Fact], of: list[Fact]) -> int:
    """The longest stretch of consecutive content words among ``some``."""

    places = {fact.at for fact in some}
    longest = now = 0
    for fact in of:
        now = now + 1 if fact.at in places else 0
        longest = max(longest, now)
    return longest


def _span(reading: Reading, some: list[Fact], of: list[Fact]) -> str:
    """The first stretch of them, with the small words between."""

    places = [fact.at for fact in some]
    order = [fact.at for fact in of]
    end = start = places[0]
    for one, two in pairwise(order[order.index(start) :]):
        if two not in places:
            break
        end = two if one == end else end
    return " ".join(token.text for token in reading.tokens[start : end + 1] if token.kind != "mark")


def _swapped(both: _Comparison) -> Verdict | None:
    """Two facts of a kind in each other's place ("from 64 to 32")."""

    # A name that starts a sentence in one of the two is known by the other.
    names = {fact.key for reading in (both.said, both.edit) for fact in reading.names}
    for facts in (
        [[(min(n.readings, key=len), n.text) for n in r.numbers if n.sure]
         for r in (both.said, both.edit)],
        [[(fact.key, fact.text) for fact in r.dates] for r in (both.said, both.edit)],
        [[(key, r.tokens[at].text) for at, key in r.words if key in names]
         for r in (both.said, both.edit)],
    ):  # fmt: skip
        counts = [Counter(key for key, _ in side) for side in facts]
        shared = {key for key in counts[0] if counts[0][key] == 1 and counts[1].get(key) == 1}
        before, after = ([f for f in side if f[0] in shared] for side in facts)
        for one, two in zip(before, after, strict=True):
            if one[0] != two[0]:
                return Verdict(
                    False, "order of facts", f"It swapped {_quote(one[1])} and {_quote(two[1])}"
                )
    return None


def _half_corrected(both: _Comparison, contract: Contract) -> Verdict | None:
    """The cue gone and both halves left ("on Tuesday Wednesday")."""

    if contract.translate or not contract.own_words:
        return None
    cues = [cue for cue in both.cues if cue.kind == "strong"]
    if not cues:
        return None
    said = both.said
    kinds = (
        [(n.at, min(n.readings, key=len)) for n in said.numbers if n.sure],
        [(fact.at, fact.key) for fact in said.dates],
        [(fact.at, fact.key) for fact in said.names],
    )
    times = [Counter(key for _, key in facts) for facts in kinds]
    left = {min(n.readings, key=len) for n in both.edit.numbers}
    left |= {fact.key for fact in (*both.edit.dates, *both.edit.names)}
    for cue in cues:
        for facts, count in zip(kinds, times, strict=True):
            old = [key for _, key in _from_to(facts, cue.at - 5, cue.at)]
            new = [key for _, key in _from_to(facts, cue.end, cue.end + 4)]
            if not (old and new) or old[-1] == new[0]:
                continue
            words = [token.key for token in said.tokens[cue.at : cue.end] if token.kind == "word"]
            if any(word in both.edit.keys for word in words):
                continue
            if old[-1] in left and new[0] in left and count[old[-1]] == 1:
                return Verdict(False, "correction", HALF_CORRECTED)
    return None


def _length(both: _Comparison, contract: Contract) -> Verdict | None:
    said = max(1, sum(token.kind != "mark" for token in both.said.tokens))
    edit = sum(token.kind != "mark" for token in both.edit.tokens)
    if contract.translate:
        said, edit = max(1, len(both.said.text)), len(both.edit.text)
        return Verdict(False, "length", TOO_MUCH) if edit > 3.5 * said + 40 else None
    room = 4 if contract.own_words else 14
    if edit > contract.longest * said + room:
        return Verdict(False, "length", TOO_MUCH)
    if edit < contract.shortest * said - 3 and not both.cues:
        return Verdict(False, "length", TOO_LITTLE)
    return None


_STEPS = (
    _talking,
    _structure,
    _language,
    _question,
    _order,
    _codes,
    _numbers,
    _dates,
    _names,
    _negation,
    _half_corrected,
    _meaning,
    _words,
    _length,
)
