from __future__ import annotations

import re

SPOKEN_COMMANDS = (
    (re.compile(r"\bnew paragraph\b[,.]?", re.IGNORECASE), "\n\n"),
    (re.compile(r"\bnew line\b[,.]?", re.IGNORECASE), "\n"),
)

# Hesitation sounds Whisper sometimes writes out. Case-sensitive on purpose: "ER" (the emergency
# room) stays, and hyphenated words such as "uh-huh" and "uh-oh" are answers, not fillers.
# "mm" is left alone because it is also millimetres.
_FILLER = re.compile(
    r"(?P<before>,[ \t]*)?"
    r"(?<![\w'’-])(?:[Uu]+[Mm]+|[Uu]+[Hh]+|[Uu]hm+|[Ee]rm+|[Ee]r|[Hh]m{2,}|HMM+)(?![\w'’-])"
    r"(?P<after>[ \t]*(?:,|\.\.\.|…|-{1,2}|—))?"
)
_SENTENCE_START = re.compile(r"(?:^|[.!?][\"')\]]?\s+|\n\s*)$")
_CAPITAL = "\x00"


def remove_fillers(text: str) -> str:
    """Drop um, uh, er and hmm with the commas around them; a sentence they began is
    capitalised again ("Um, so we can" -> "So we can")."""

    def drop(match: re.Match[str]) -> str:
        return _CAPITAL if _SENTENCE_START.search(text[: match.start()]) else " "

    value = _FILLER.sub(drop, text)
    value = re.sub(_CAPITAL + r"[\s,]*(\w)?", lambda m: (m.group(1) or "").upper(), value).replace(
        _CAPITAL, ""
    )
    value = re.sub(r"[ \t]{2,}", " ", value)
    value = re.sub(r"[ \t]+([,.!?;:])", r"\1", value)
    value = re.sub(r",([.!?])", r"\1", value)
    value = re.sub(r"(^|\n)[ \t]+", r"\1", value)
    return value.strip()


# Whisper was trained on subtitled video, and on silence or noise it sometimes "hears" the
# credits. Nobody dictates these, so they are dropped wherever they appear as a whole segment.
_NEVER_SPOKEN = re.compile(
    r"(?:thanks?(?: you)?(?: so much| very much)? for watching(?: and listening)?"
    r"|(?:please |don'?t forget to )?(?:like (?:and|&) )?subscribe(?: to (?:my|the|our) channel)?"
    r"|(?:subtitles?|captions?|transcription|translation)s? (?:by|created by|provided by|from) .*"
    r"|.*\bamara\.org\b.*"
    r"|(?:i'?ll )?see you (?:in the next video|next video)"
    r"|blank audio|silence|no speech|inaudible)",
)
# Short words Whisper also produces from silence; dropped only when it doubted there was speech.
_QUIET_PHRASES = frozenset(
    {"you", "thank you", "thank you very much", "thanks", "bye", "bye bye", "so", "okay", "oh"}
)
# A sound written as a tag: [Music], (laughs), *sigh*, ♪♪.
_SOUND_TAG = re.compile(r"^\s*(?:[\[(*][^\])*]{0,40}[\])*]\s*)+$|^[\s♪♫]+$")


def is_hallucination(text: str, *, no_speech_prob: float = 0.0, avg_logprob: float = 0.0) -> bool:
    """True for a segment Whisper made up rather than heard."""

    if _SOUND_TAG.match(text):
        return True
    words = re.sub(r"[^\w\s'.&]", " ", text.lower()).replace("_", " ")
    words = re.sub(r"\s+", " ", words).strip(" .")
    if not re.search(r"\w", words):
        return True  # only punctuation
    if _NEVER_SPOKEN.fullmatch(words):
        return True
    doubtful = no_speech_prob >= 0.4 or avg_logprob < -1.0
    if doubtful and words in _QUIET_PHRASES:
        return True
    # Whisper's own test for a segment with no speech in it.
    return no_speech_prob > 0.6 and avg_logprob < -1.0


def collapse_repeats(texts: list[str], *, limit: int = 2) -> list[int]:
    """Indexes to keep when Whisper loops: a line repeated more than ``limit`` times in a row
    is kept once; shorter runs ("No. No.") stay as they are."""

    keep: list[int] = []
    start = 0
    for end in range(1, len(texts) + 1):
        if end < len(texts) and texts[end].strip().lower() == texts[start].strip().lower():
            continue
        run = range(start, end)
        keep.extend(run if len(run) <= limit else [start])
        start = end
    return keep


def normalize_text(
    text: str,
    *,
    replacements: dict[str, str] | None = None,
    spoken_commands: bool = True,
    fillers: bool = False,
) -> str:
    value = re.sub(r"[ \t]+", " ", text).strip()
    if fillers:
        value = remove_fillers(value)
    if spoken_commands:
        for pattern, replacement in SPOKEN_COMMANDS:
            value = pattern.sub(replacement, value)
    for source, target in (replacements or {}).items():
        value = re.sub(
            rf"\b{re.escape(source)}\b",
            lambda _, replacement=target: replacement,
            value,
            flags=re.IGNORECASE,
        )
    value = re.sub(r" *\n *", "\n", value)
    value = re.sub(r"\n{3,}", "\n\n", value)
    return value.strip()
