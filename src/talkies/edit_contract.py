"""What an instruction lets a model change: the contract its edit is checked against (edit_guard).

"Fix the grammar" and "translate it" ask for very different edits, so the instruction's own words
choose. A single sentence is read word by word: "a poem about this" wants a poem.

A mode's prompt can run to a page, and most of a page isn't an order. It describes, forbids,
quotes, and shows examples: "write a haiku" may be there because someone once dictated it. So
what forbids and what shows an example is left out first. In what remains only an order frees
the model: one that begins with its verb ("then write a reply"), says "you" ("you tell me the
answer"), or names what is wanted ("key points only").

Where it can't tell, the check stays. A good answer held back is seen at once, and is in History;
an answer pasted as if it had been said may never be noticed.

People write prompts in more ways than any list has, so this is a guess, and a mode lets its user
say which it is. Rather than add a pattern for one prompt, leave it to them. How often the guess
is wrong: tests/test_edit_guard.py.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace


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

# "Don't add anything", "without changing the tone", "change nothing else": what an instruction
# rules out is not what it asks for.
_NOT = re.compile(
    r"\b(?:do not|dont|cannot|cant|\w+n['’]t|never|without|avoid|no|not|nor|neither|nothing"
    r"|change nothing|rather than|instead of|forbid\w*|prohibit\w*)\b"
    r"|\bignor(?:e|ing)\s(?:[\w'’]+\s){0,4}?(?:instruction|request|question|command|order|prompt)s?\b",
    re.IGNORECASE,
)
# "Never answer, explain or translate it", "don't answer, explain anything": the "never" is for
# the whole list. "Don't change the names, translate it" is a list of nothing.
_CARRIES_ON = re.compile(r"\b(?:or|nor|any\w*|at all|either)\b", re.IGNORECASE)
# "Write me a story", given as an example, is an order to nobody.
_IN_QUOTES = re.compile(r"\"[^\"\n]*\"|“[^“”\n]*”|«[^«»\n]*»|(?<!\w)['‘][^'‘’\n]*['’](?!\w)")
_ITEM = re.compile(r"\s*(?:[-*•–]|\d{1,2}[.)])\s")
_EXAMPLES = re.compile(
    r"(?:\b|_)(?:examples?|samples?)(?:\b|_)|\bfor instance\b|\be\.g\.", re.IGNORECASE
)
_EXAMPLE = re.compile(r"\W*(?:(?:for|as an) )?(?:(?:example|instance|sample)s?\b|e\.g\.)", re.I)
_ARROW = re.compile(r"->|=>|→|⇒")
# "Input: ..." and "Output: ...", where a prompt has both.
_LABEL = re.compile(
    r"[\s\-*•_>#\d.)]*(?:(?P<said>input|in|before|raw|said|spoken|heard|audio|dictated|dictation"
    r"|transcript|user|me|i say|you hear)|(?P<typed>output|out|after|clean(?:ed)?|typed|written"
    r"|result|assistant|right|wrong|good|bad|you(?: (?:write|type|return))?))(?: ?\d{1,2})?"
    r"[*_]{0,2}\s?:",
    re.IGNORECASE,
)
_TAG = re.compile(r"<([a-z][\w-]{0,40})[^<>\n]{0,80}>", re.IGNORECASE)
_SHOWN = re.compile(
    r"\b(?:you (?:see|hear|get)|(?:output|result) (?:is|should be|would be)|becomes?)\W*$",
    re.IGNORECASE,
)
_SAID_TAG = re.compile(
    r"input|speech|said|raw|user|heard|transcript|dictation|payload|spoken", re.IGNORECASE
)
_LANGUAGES = (
    r"english|hindi|hinglish|french|spanish|german|italian|portuguese|dutch|russian|arabic|urdu"
    r"|bengali|bangla|tamil|telugu|marathi|gujarati|kannada|malayalam|punjabi|japanese|chinese"
    r"|mandarin|korean|turkish|polish(?=\s*(?:$|[.,]))|swedish|greek|hebrew|thai|vietnamese"
    r"|indonesian|angrezi|अंग्रेज़ी|हिंदी|हिन्दी"
)
_JAWAB = r"(?:jawaa?b|uttar|जवाब|उत्तर)(?!(?: \S+)? (?:mat|na|nahi\w*|मत|ना|न|नहीं)(?!\w))"
_WANTS = {
    # Something new is written, with nothing to compare it with. "Make this answer shorter" is
    # an edit; "answer briefly" is not, and "respond only with the corrected text" says what to
    # leave out.
    "free": r"(?<!this )(?<!that )(?<!the )(?<!my )(?<!your )(?<!our )"
    r"(?:answer|respond)(?! (?:only|just|back|solely|exclusively)\b| with (?:only|just|the)\b)"
    r"|finish|complete (?:this|the|my|it)|samjha(?:o|iye)|kavita|कविता"
    r"|समझाओ|समझाइए|continue|story|poem|haiku|joke|lyrics"
    # "Claude Code" is a program, not a request for code.
    r"|(?<!claude )(?<!vs )code|command|regex|sql|query|function|script|json|yaml|csv|xml|html"
    r"|pretend|act as|explain|define|brainstorm|suggest|ideas|calculate|solve|python|javascript",
    # "In French", "a title for this": in a longer prompt they may be remarks.
    "language": rf"(?:in|into|to) (?:plain |simple )?(?:{_LANGUAGES})",
    "length": r"one[- ](?:line|sentence|word)\w*|headline|title|subject line|abstract|caption"
    r"|essence|(?:one|two|three|\d+) (?:lines?|sentences?|words)",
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
    r"|sometimes|there|names?|assume|remember|note|always keep|if|when|where|because|treat"
    r"|what(?! (?:i|we) (?:want|need)\b)|every\w*|nearly|anything|someone|somebody|people)\b"
    r"|(?:i|i['’]m|my)\b(?! (?:want|need|would like)\b)|(?:this|that) (?:is|will|may|can)\b)",
    re.IGNORECASE,
)
# What the words alone ask for in a single sentence: a spoken command, a transform.
_WORDS = frozenset({"free", "language", "length"})
# But not where it is about tidying: "Fix the punctuation in my code reviews" asks for no code.
_ABOUT_TIDYING = re.compile(
    r"\b(?:punctuat\w+|fillers?|filler words|capitals|capital letters?|capitali[sz]\w+"
    r"|false starts?|typos?|proof-?read\w*|transcri(?:pt|be|ption)\w*|typists?|dictations?|dictated"
    r"|verbatim|word for word|as (?:it (?:was|is) |i |they |he |she )?(?:said|spoken|dictated)"
    r"|(?:clean|tid(?:y|ie))\w*(?: up)? (?:the|my|this|it|what)"
    r"|(?:fix|correct|repair|check)\w* (?:\w+ ){0,3}?(?:grammar|spelling|text|words|mistakes"
    r"|errors))\b",
    re.IGNORECASE,
)
# Elsewhere it takes an order, which begins with its verb: "Translate it", "tidy it and write a
# reply", "I ask, you tell me the answer".
_MAKES = (
    r"(?:write|draft|compose|prepare|create|generate|produce|give|return|output|provide|suggest"
    r"|tell|send|make|build|come up with|brainstorm|i (?:want|need|would like))"
)
_SAYS = (
    r"(?:write|rewrite|put|say|reply|respond|answer|output|return|render|give|turn|convert|make"
    r"|send|i (?:want|need|would like))"
)
_NEW = (
    r"(?:story|poem|haiku|joke|song|scripts?|functions?|quer(?:y|ies)|regex|programs?|sql|code"
    r"|commands?|snippets?|formulas?|recipes?|ideas|suggestions)(?!\w)(?! (?:names?|terms?|words?"
    r"|identifiers?|symbols?|comments?|as|exactly|like|the way"
    r"|in (?:back|mono|lower|upper|capital|camel|snake)\w*)\b)"
)
_ORDERS = {
    "answer": r"(?:write|draft|compose|prepare|suggest|tell|give|i (?:want|need|would like))"
    r"(?! (?:\w+ )?your\b) (?:\w+ ){0,5}?(?:reply|response|answer)|(?:reply|respond) to(?! me\b)"
    r"|answer (?:it|this|that|the|my|any|all|every|each|questions?|what|politely)|explain \w+"
    r"|(?:some|several|a few|\d+|two|three|four|five|six|seven|eight|ten|a dozen) (?:\w+ ){0,2}?"
    r"(?:ideas|suggestions)"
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
    "summary": r"summari[sz]e|condense|boil|sum (?:\w+ )?up"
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
# Asked for by a name instead ("Key points: at most seven", "a formula for whatever I describe",
# "the answer itself"), after "if I ask", or in Hindi, where the verb comes last.
_NOT_HINDI = r"(?!(?: \S+){0,2} (?:mat|na|nahi\w*|मत|ना|न|नहीं)(?!\w))"
_HINDI_VERB = (
    r"(?:do|dena|de|dijiye|likh\w*|kar\w*|bata\w*|bol\w*|badal\w*"
    r"|दो|दे\S*|दीजिए|लिख\S*|कर\S*|बता\S*|बदल\S*)"
)
# "Professional English mein likh do" is about the tone.
_IN_TONE = r"professional|formal|simple|proper|good|better|acch\w+|saaf|aasa+n"
_NAMED = {
    "answer": r"^\W{0,4}(?:only |just )?the answer(?: itself\b| only\b| alone\b|\W{0,3}$)"
    rf"|{_NEW}\W{{1,2}}(?:\w+\W{{1,2}}){{0,3}}?for what(?:ever)? i\b"
    r"|^\W{0,4}(?:if|when|whenever) i (?:ask|say|wonder)\b[^,\n]*, (?:(?:just|then|please) )?"
    r"(?:answer|explain|reply|respond|tell me|solve|calculate|work out)\b[^,\n]*$"
    rf"|(?<!\w)(?:jawaa?b|uttar|जवाब|उत्तर){_NOT_HINDI} {_HINDI_VERB}(?!\w)",
    "translate": r"(?<!\w)(?:translate|anuvaa?d|अनुवाद)"
    rf"{_NOT_HINDI} {_HINDI_VERB}(?!\w)"
    rf"|^(?:(?!(?:{_LANGUAGES}|{_IN_TONE})(?!\w))[^\s,]+ ){{0,6}}(?:{_LANGUAGES}) (?:mein|me|में)"
    rf"{_NOT_HINDI} {_HINDI_VERB}(?!\w)",
    "summary": r"(?:^|[,:;])\W{0,4}(?:(?:an?|the|just|only|short|quick|brief) ){0,3}(?:gist"
    r"|key points?|main points?|takeaways?|action items?|tl;?dr|summary)"
    r"(?:\W{0,4}(?::|$)| (?:of|for|only)\b)",
}
_NAMED_RE = {want: re.compile(words, re.IGNORECASE) for want, words in _NAMED.items()}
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
# "Write in British English" is about spelling, unless what is said is in another language.
_VARIETY = re.compile(
    r"\b(?:british|american|u\.?[sk]\.?|australian|canadian|indian) english\b", re.IGNORECASE
)
_OTHER_LANGUAGE = re.compile(rf"\b(?!english\b)(?:{_LANGUAGES})(?!\w)|\btranslat\w+", re.IGNORECASE)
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
    r"|extra (?:spac\w+|words|punctuation|commas)|(?-i:x))\b"
    r"|\b(?:add\w*|insert\w*)\s(?:[\w'’]+,?\s){0,4}?(?:punctuation|commas?|full stops?|periods?"
    r"|capitals?|capitali[sz]ation|question marks?|paragraphs?|line breaks?|paragraph breaks?"
    r"|accents?|apostrophes?|hyphens?|spac(?:es?|ing)|(?:blank|empty) lines?|quotation marks?)\b"
    r"|\b(?:convert|chang|replac)\w*\s(?:[\w'’]+,?\s){0,2}?(?:spoken|numbers?|dates?|times"
    r"|punctuation|symbols?)\b",
    re.IGNORECASE,
)


def _without_ruled_out(text: str) -> str:
    """The text without what it says not to do."""

    kept = []
    for part in re.split(r"([.;:\n]+)", text):
        pieces = part.split(",")
        last = max((at for at, piece in enumerate(pieces) if _CARRIES_ON.search(piece)), default=0)
        ruling = False
        for at, piece in enumerate(pieces):
            out = _NOT.search(piece)
            if out:
                pieces[at], ruling = f"{piece[: out.start()]} ", True
            elif ruling and at <= last:
                pieces[at] = " "
            else:
                ruling = False
        kept.append(",".join(pieces))
    return "".join(kept)


def _headed(lines: list[str], at: int) -> tuple[int, str]:
    """How deep a heading the line is (0: none; 7: a line above a list, or one that ends with a
    colon), and what it says."""

    bare = lines[at].strip()
    if bare.startswith("#"):
        return min(len(bare) - len(bare.lstrip("#")), 6), bare
    said = _SENTENCE.split(bare.rstrip("*_ "))[-1]
    if said.endswith(":"):
        return 7, said
    below = lines[at + 1].strip() if at + 1 < len(lines) else ""
    if below and not below.strip("=-"):
        return 1, bare
    short = 0 < len(bare) <= 40 and bare[-1] not in ".!?,;" and not _ITEM.match(bare)
    return (
        (7, bare) if short and (_ITEM.match(below) or _LABEL.match(below) or not below) else (0, "")
    )


def _without_examples(text: str) -> str:
    """The text without its examples, and without the list under "Do not:"."""

    lines = text.split("\n")
    pairs = {label for line in lines if (found := _LABEL.match(line)) for label in found.groupdict()
             if found[label]}  # fmt: skip
    samples = any(_SAID_TAG.fullmatch(tag[1]) for tag in _TAG.finditer(text))
    kept: list[str] = []
    until = ""  # what ends the part being left out: "list", "block", "pair", or a closing tag
    under = 0  # or the next heading as high as this one
    for at, line in enumerate(lines):
        bare = line.strip()
        if until.startswith("</"):
            until = "" if until in bare.lower() else until
            continue
        deep, said = _headed(lines, at)
        if under and not 0 < deep <= under:
            continue
        under = 0
        if until == "block" and bare:
            until = "text"
            continue
        if until == "text" and bare and not deep:
            continue
        if until and (not bare or (until in ("list", "text") and _ITEM.match(line))):
            until = "list" if until == "text" else "" if until == "pair" else until
            continue
        if until == "pair" and not _LABEL.match(line):
            continue
        until = ""
        if tag := _TAG.match(bare):
            name = tag[1].lower()
            shown = _SAID_TAG.fullmatch(name) or (samples and name in ("output", "assistant"))
            if shown or _EXAMPLES.search(name) or _NOT.search(name):
                until = "" if f"</{name}" in bare.lower() else f"</{name}"
                continue
        if bare.startswith("|") or _ARROW.search(line) or _EXAMPLE.match(line):
            until = "block" if bare.endswith(":") else ""
            continue
        if len(pairs) == 2 and (label := _LABEL.match(line)):
            until = "pair" if not line[label.end() :].strip(" *_`") else ""
            continue
        example = _EXAMPLES.search(said) or _SHOWN.search(said)
        if deep and (example or _NOT.search(said)):
            under = deep if deep < 7 else 0
            until = "" if under else "block" if example else "list"
        kept.append(line)
    return "\n".join(kept)


def _ordered(sentence: str) -> set[str]:
    """What a sentence tells the model to do, by an order that begins with its verb."""

    if sentence.rstrip().endswith("?") or _EXAMPLE.match(sentence):
        return set()
    describes = _DESCRIBES.match(sentence) and not _CONDITION.match(sentence)
    return {
        want
        for want, (order, to_you) in _ORDERS_RE.items()
        if (to_you if describes else order).search(sentence)
    } | {want for want, name in _NAMED_RE.items() if name.search(sentence)}


def _wants(instruction: str) -> tuple[str, set[str]]:
    """The instruction without what it rules out, and what the rest asks for."""

    # What is quoted is a word to use, or an example. All of it quoted is how it was written.
    plain = _IN_QUOTES.sub(lambda quoted: "x" if quoted[0][1:2].islower() else "X", instruction)
    if not re.search(r"\w{2}", plain):
        plain = instruction
    if not _OTHER_LANGUAGE.search(plain):
        plain = _VARIETY.sub("this spelling", plain)
    plain = _VARIETY.sub("English", plain)
    asked = _ONLY_TIDYING.sub(" fix ", _without_ruled_out(plain))
    rest = _ONLY_TIDYING.sub(" fix ", _without_ruled_out(_without_examples(plain)))
    sentences = [sentence for sentence in _SENTENCE.split(rest) if sentence.strip()]
    wants = {
        want for want, pattern in _WANTS_RE.items() if want not in _WORDS and pattern.search(asked)
    }
    for sentence in sentences:
        wants |= _ordered(sentence)
    single = len([sentence for sentence in _SENTENCE.split(plain) if sentence.strip()]) == 1
    if single and not _ABOUT_TIDYING.search(asked) and not _DESCRIBES.match(rest):
        # One sentence, and it isn't about tidying: a word such as "poem" or "SQL" will do.
        wants |= {want for want in _WORDS if _WANTS_RE[want].search(rest)}
    return asked, wants


def contract_for(instruction: str) -> Contract:
    """The contract an instruction asks for, as far as its words tell. FREE where it asks for
    something new: a guess, which the user can overrule for a mode."""

    asked, wants = _wants(instruction or "")
    # "Translate this poem" names a poem and asks for a translation.
    named = "free" in wants and not wants & {"translate", "summary"}
    if "answer" in wants or named or _ASKS.fullmatch(instruction or ""):
        return FREE
    return _edit(asked, wants)


def edits_for(instruction: str) -> Contract:
    """The contract of an instruction the user says only edits, whatever its words suggest."""

    asked, wants = _wants(instruction or "")
    return _edit(asked, wants - {"answer", "free"})


def _edit(asked: str, wants: set[str]) -> Contract:
    """What an edit may change: TIDY's rules, relaxed only where the instruction asks.

    An instruction that only corrects ("Fix spelling and grammar. Change nothing else.") keeps
    the speaker's words. One that isn't understood is treated as a rewording: new words are
    fine, and facts, questions and negations still have to survive."""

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
