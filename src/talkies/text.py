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
