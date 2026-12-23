"""Saying where a dictation goes: "Type in Slack, I'll be five minutes late".

Off unless the user turned it on. The words go to another app only when the sentence starts
with one of two shapes, has a pause (a comma, colon, dash or full stop) after the app's name,
and that name means exactly one running app:

- "Type in Slack, ..." (or write, paste, put, enter; in, into, to or on)
- "In Terminal, git status", unless what follows reads as a sentence about the app ("In Slack,
  we have a channel for that"), which people dictate all the time

Everything else is an ordinary dictation, typed as it was said: "let's discuss this in Slack",
an app that isn't running, a name two running apps share. This reads words only; bringing the
app forward and checking that it came is the caller's.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Mapping
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Route:
    """``text`` is for the running app ``app``; ``said`` is the name as it was spoken."""

    app: str
    text: str
    said: str


@dataclass(frozen=True, slots=True)
class Ambiguous:
    """The name means more than one running app: the words are typed as spoken, and the pill
    can say why."""

    said: str
    apps: tuple[str, ...]


# What people call an app, and the names it runs under (macOS names and X11 classes, folded).
# A word for a kind of app ("browser") stands for all of them: with two running it is ambiguous.
TERMINALS = (
    "terminal", "iterm2", "iterm", "ghostty", "warp", "kitty", "alacritty", "wezterm", "hyper",
    "gnometerminal", "gnometerminalserver", "konsole", "tilix", "xterm", "terminator",
    "orggnomeconsole",
)  # fmt: skip
BROWSERS = (
    "safari", "googlechrome", "chrome", "chromium", "firefox", "arc", "bravebrowser",
    "microsoftedge", "edge", "vivaldi", "opera", "zenbrowser", "zen", "orion", "dia", "librewolf",
)  # fmt: skip
ALIASES: dict[str, tuple[str, ...]] = {
    "terminal": TERMINALS,
    "browser": BROWSERS,
    "webbrowser": BROWSERS,
    "vscode": ("code", "visualstudiocode", "vscodium"),
    "code": ("code", "visualstudiocode", "vscodium"),
    "visualstudiocode": ("code", "visualstudiocode"),
    "iterm": ("iterm2", "iterm"),
    "imessage": ("messages",),
    "mail": ("mail", "applemail"),
    "email": ("mail", "microsoftoutlook", "outlook", "thunderbird", "spark", "superhuman",
              "mimestream"),
    "notes": ("notes", "applenotes"),
    "teams": ("microsoftteams", "teams", "msteams"),
    "telegram": ("telegram", "telegramdesktop"),
    "whatsapp": ("whatsapp", "whatsappforlinux"),
    "claude": ("claude",),
}  # fmt: skip
# "Chrome" is Google Chrome and "Word" Microsoft Word.
_MAKERS = ("google", "microsoft", "apple", "adobe", "mozilla", "jetbrains", "brave")

_OPENER = r"(?:(?:ok(?:ay)?|hey|please|so|now)[\s,]+){0,2}"
_VERB = r"(?:type|write|paste|put|enter)(?:\s+(?:this|that|it))?\s+(?:in|into|to|on|onto)"
_ARTICLE = r"(?:(?:the|my)\s+)?"
_NAME = r"(?P<name>[^\s,;:.!?\u2013\u2014](?:[^,;:!?\n\u2013\u2014]{0,39}?[^\s,;:!?\u2013\u2014])?)"
_PAUSE = r"\s*(?:[,;:]|\.(?=\s)|\s-|[\u2013\u2014])\s+"
_SAID = re.compile(
    rf"^\s*{_OPENER}(?:(?P<verb>{_VERB})|in)\s+{_ARTICLE}{_NAME}{_PAUSE}(?P<text>\S.*)$",
    re.IGNORECASE | re.DOTALL,
)
# After "In Slack, " these begin a sentence about the app, not a message for it.
_ABOUT = re.compile(
    r"(?:i|we|you|he|she|they|it|there|this|that|these|those|the|a|an|our|my|your|their|his|her"
    r"|its|people|everyone|everybody|nobody|someone|users?|some|most|many|all|each|every|no|if"
    r"|when|while|where|what|which|who|how|why|both|and|or|but|then|also|as|for|by|with|at|on"
    r"|under|click|go|open|press|select|choose)(?:['’]\w+)?\b",
    re.IGNORECASE,
)
# After "Type in Slack, " these carry on the sentence: "..., then press Enter", "or Teams".
_GOES_ON = re.compile(r"(?:and|or|then|but|which|where|not)\b", re.IGNORECASE)


def _fold(name: str) -> str:
    """A name as it is compared: letters and digits only, no case, no accents."""

    plain = unicodedata.normalize("NFKD", name.casefold())
    return "".join(character for character in plain if character.isalnum())


def _called(app: str) -> set[str]:
    """The folded names an app goes by: its own, and without its maker."""

    folded = _fold(app)
    names = {folded}
    for maker in _MAKERS:
        if folded.startswith(maker) and len(folded) - len(maker) >= 3:
            names.add(folded[len(maker) :])
    return names


def resolve(
    said: str, running: Iterable[str], aliases: Mapping[str, str] | None = None
) -> str | tuple[str, ...] | None:
    """The one running app ``said`` names, several when it could be any of them, or None.

    ``aliases``: the user's own names ("work chat" for Slack), which win. Only whole names
    count: nothing is guessed from a beginning or a near miss.
    """

    word = _fold(said)
    if not word:
        return None
    apps = [app for app in dict.fromkeys(running) if _fold(app) and _fold(app) != "talkies"]
    for name, app in (aliases or {}).items():
        if _fold(name) == word:
            found = [each for each in apps if _fold(app) in _called(each)]
            return found[0] if len(found) == 1 else tuple(found) or None
    wanted = set(ALIASES.get(word, ()))
    found = [app for app in apps if word in _called(app) or _fold(app) in wanted]
    if len(found) > 1:
        return tuple(found)
    return found[0] if found else None


def asks(heard: str) -> bool:
    """Whether ``heard`` begins as a request for an app does: worth listing the ones running."""

    return _SAID.match(heard) is not None


def names_an_app(heard: str) -> bool:
    """Whether ``heard`` plainly says where to type ("Type in ..."), found or not. "In general,
    ..." doesn't."""

    match = _SAID.match(heard)
    return match is not None and bool(match["verb"])


def route(
    heard: str, running: Iterable[str], aliases: Mapping[str, str] | None = None
) -> Route | Ambiguous | None:
    """Where ``heard`` (what the speech model wrote, before cleanup) asks to go, and the words
    that go there; None for an ordinary dictation."""

    match = _SAID.match(heard)
    if match is None:
        return None
    said, text = match["name"].strip(), match["text"].strip()
    if not re.search(r"\w", text):
        return None
    if (_GOES_ON if match["verb"] else _ABOUT).match(text):
        return None
    found = resolve(said, running := list(running), aliases)
    if found is None:
        return None
    # "Type in Slack, Teams and Discord": a list of apps, not a message.
    second = re.match(r"[^\s,;:.!?]+(?:\s+[^\s,;:.!?]+)?(?=\s*(?:[,.]|\band\b|\bor\b|$))", text)
    if second and any(
        resolve(part, running) for part in (second.group(), second.group().split()[0])
    ):
        return None
    if isinstance(found, tuple):
        return Ambiguous(said, found)
    return Route(found, text, said)


def is_terminal(app: str) -> bool:
    return _fold(app) in TERMINALS


def as_command(text: str) -> str:
    """Words for a terminal without the full stop the speech model ends a sentence with
    ("git status." is not a command); "cd .." keeps its dots."""

    return re.sub(r"(?<=[^\s.])\.$", "", text.rstrip())


def may_submit(*, asked: bool, routed: bool, allowed: bool) -> bool:
    """Whether a spoken "press enter" presses Return. In a dictation sent to another app it
    doesn't, unless the user turned that on: the message would leave unseen, in an app that
    wasn't in front when it was said."""

    return asked and (allowed or not routed)
