"""Notes to give to a person: a meeting's write-up, or a voice note's, as somebody else reads it.

The window shows it first, just as it will look (web/js/share.js). It is then copied, put in a new
message in the user's own mail program, or made a PDF (share_pdf.py). Talkies sends none of them.

- The write-up alone goes in. What the user noted for themselves, and the transcript, only when
  ticked there.
- "You" is the user's name, as whoever gets it would take it for themselves. What can't be said
  another way for sure is left as it is, and marked.
- What is wrong with a line is said to the user, never in what is given: that no source was found
  for it (proof.py), or that it still says "you". Any line can be left out.
- For this one time, a line can say it another way, and a few words of the user's own go on top.
  The notes stay as they are, and nothing of it is kept, but for a Send that failed: until it is
  tried again.
- Neither the model's name nor the times it cites go in, nor Markdown's own signs.

``window_home`` lists the commands.
"""

from __future__ import annotations

import hashlib
import html
import json
import os
import re
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Any
from urllib.parse import quote

from . import brief, corrections, exports, macos_pasteboard, meeting_time, outbound, proof
from .config import save_setting
from .live import speaker_label
from .platform import IS_MACOS
from .store import is_private, meeting_title

PARTS = ("notes", "mine", "transcript")
NAME_CHARS = 60
TOP_CHARS = 2_000  # the user's own words on top
LINE_CHARS = 4_000  # and a line in other words, of at most so many
LINES = 500
# A message is opened by a link that holds all of it. Mail takes any length, but where a browser
# does the user's mail, its server refuses an address much over 8,000 characters.
MAILTO_CHARS = 7_500
NEW_TURN_SECONDS = 8.0
NEW_TURN_CHARS = 500

NO_SOURCE = "No source found"
SAYS_YOU = "Still says “you”"


# What is given -----------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Part:
    """A line, or a sentence of one: ``id`` is how the window names it, to leave it out."""

    id: str
    text: str  # with Markdown's marks for bold, italics, code and links, and no others
    marks: tuple[str, ...] = ()
    own: bool = False  # in the user's own words, this time


@dataclass(frozen=True, slots=True)
class Block:
    kind: str  # title, facts, head, text, item (of a list), step (numbered), said, row (of a table)
    parts: tuple[Part, ...]
    depth: int = 0
    who: str = ""  # said


@dataclass(frozen=True, slots=True)
class Run:
    text: str
    bold: bool = False
    italic: bool = False
    code: bool = False
    link: str = ""


@dataclass(slots=True)
class Paper:
    title: str
    subject: str
    facts: str
    blocks: list[Block] = field(default_factory=list)
    top: str = ""  # what the user says to whoever gets it, above all of it

    def said_as(self, words: dict[str, str]) -> Paper:
        """With these lines in the user's own words, by their ids. A heading, and a table's row,
        whose cells are one line, stay as they are."""

        def put(part: Part) -> Part:
            new = " ".join(words.get(part.id, "").split())
            if not new or new == _shown_words(part.text):
                return part
            return Part(part.id, corrections.bold_again(_plain(new), part.text), own=True)

        blocks = [
            block
            if block.kind in {"head", "row"}
            else replace(block, parts=tuple(put(part) for part in block.parts))
            for block in self.blocks
        ]
        return replace(self, blocks=blocks)

    def without(self, out: Iterable[str]) -> Paper:
        """What is given: without the lines left out, and the headings nothing is left under."""

        gone = set(out)
        kept: list[Block] = []
        for block in self.blocks:
            parts = tuple(part for part in block.parts if part.id not in gone)
            if parts:
                kept.append(replace(block, parts=parts))
        blocks = [
            block
            for number, block in enumerate(kept)
            if block.kind != "head" or _has_something(block, kept[number + 1 :])
        ]
        return replace(self, blocks=blocks)


def _has_something(head: Block, after: list[Block]) -> bool:
    for block in after:
        if block.kind != "head":
            return True
        if block.depth <= head.depth:
            return False
    return False


_BULLET = re.compile(r"^(\s*)(?:[-*+•]|(\d+)[.)])\s+(?:\[([ xX]?)\]\s*)?(.*)$")
_BOLD_LINE = re.compile(r"^(\*\*|__)((?:(?!\1).)+)\1\s*:?$")
_TABLE_RULE = re.compile(r"^\s*\|?\s*:?-+:?\s*(\|\s*:?-+:?\s*)*\|?\s*$")
# "[12:30]", "[12:30, 14:02]", "(at 1:02:03)": where a model found it, which says nothing to
# somebody without the recording.
_CITED = re.compile(
    r"\s*[\[(](?:at )?\d{1,2}:\d{2}(?::\d{2})?(?:\s*[-–,;]\s*\d{1,2}:\d{2}(?::\d{2})?)*[\])]"
)


def paper(
    row: dict[str, Any],
    *,
    parts: Iterable[str] = ("notes",),
    me: str = "",
    lines: list[dict[str, Any]] | None = None,
    half_days: bool = False,
    zone: str = "",
) -> Paper:
    """What is given of ``row`` of History. ``lines``: its timed lines as they are shown;
    ``half_days``: "3:02 PM", as the user's own clock has it; ``zone``: the time zone chosen for
    meetings, else this computer's. A meeting's is named with its time."""

    metadata = json.loads(str(row.get("metadata_json") or "{}"))
    title = meeting_title(row)
    began = meeting_time.started(row, metadata, zone) if row.get("mode") == "meeting" else None
    when = began or datetime.fromisoformat(str(row["created_at"])).astimezone()
    day = f"{when.day} {when:%B}"
    chosen = [part for part in PARTS if part in set(parts)]
    made = Paper(title, f"{title}, {day}", _facts(when, metadata, me, half_days, bool(began)))
    if "notes" in chosen:
        made.blocks += _write_up(row, str(metadata.get("summary") or ""), me)
    mine = str(metadata.get("notes") or "").strip()
    if "mine" in chosen and mine:
        whose = f"{me}’s notes" if me else "Notes taken by hand"
        made.blocks.append(Block("head", (Part("mine", whose),)))
        made.blocks += _markdown(mine, "m", {}, "")
    if "transcript" in chosen:
        made.blocks.append(Block("head", (Part("words", "Transcript"),)))
        made.blocks += _said(row, lines or [], metadata.get("voices") or {}, me)
    return made


def _facts(when: datetime, metadata: dict[str, Any], me: str, half_days: bool, named: bool) -> str:
    """ "Wednesday 23 December 2026, 15:00 CET · Sam, Priya Raman and Leo Brandt": who spoke, not
    who was only invited."""

    voices = metadata.get("voices")
    names = [
        name
        for voice in (voices.values() if isinstance(voices, dict) else [])
        if isinstance(voice, dict) and (name := " ".join(str(voice.get("name") or "").split()))
    ]
    spoke = any(line.get("speaker") == "you" for line in metadata.get("segments") or [])
    names = list(dict.fromkeys([me, *names] if me and names and spoke else names))
    who = " and ".join([", ".join(names[:-1]), names[-1]] if len(names) > 1 else names)
    clock = f"{when.hour % 12 or 12}:{when:%M %p}" if half_days else f"{when:%H:%M}"
    stamp = f"{when:%A} {when.day} {when:%B %Y}, {clock}{f' {when.tzname()}' if named else ''}"
    return f"{stamp} · {who}" if who else stamp


def _write_up(row: dict[str, Any], summary: str, me: str) -> list[Block]:
    found: dict[int, list[proof.Written]] = {}
    for one in proof.of_meeting(row):
        found.setdefault(one.line, []).append(one)
    return _markdown(summary, "w", found, me, others=True)


def _markdown(
    text: str, key: str, found: dict[int, list[proof.Written]], me: str, *, others: bool = False
) -> list[Block]:
    """Markdown as blocks. ``others``: a model wrote it about the user, so "You" is ``me``;
    ``found``: its lines with what each rests on."""

    blocks: list[Block] = []
    lines = text.split("\n")
    header = False

    def part(name: str, words: str, *, sourced: bool = True) -> Part:
        words = _CITED.sub("", words).strip()
        marks = () if sourced else (NO_SOURCE,)
        if others:
            words, still = as_others_read(words, me)
            marks += (SAYS_YOU,) if still else ()
            marks += tuple(f"“{label}” has no name" for label in _nameless(words))
        return Part(name, words, marks)

    for number, raw in enumerate(lines):
        line = raw.rstrip()
        name = f"{key}{number}"
        if not line.strip() or re.fullmatch(r"\s*([-*_])(?:\s*\1){2,}\s*", line):
            header = False
            continue
        known = found.get(number, [])
        sourced = not known or any(one.proof.places or one.yours for one in known)
        if line.lstrip().startswith("|"):
            if _TABLE_RULE.match(line):
                continue
            follows = lines[number + 1] if number + 1 < len(lines) else ""
            header = bool(_TABLE_RULE.match(follows))
            cells = [cell.strip() for cell in re.split(r"(?<!\\)\|", line.strip().strip("|"))]
            # What is to be known of a row is said once.
            row = [part(name, cell, sourced=sourced or at > 0) for at, cell in enumerate(cells)]
            blocks.append(Block("row", tuple(row), depth=0 if header else 1))
            continue
        if heading := re.match(r"^(#{1,6})\s+(.*)$", line.strip()):
            words = heading[2].strip().strip("*_").strip()
            blocks.append(Block("head", (part(name, words),), depth=len(heading[1])))
            continue
        if (bold := _BOLD_LINE.match(line.strip())) and not known:
            blocks.append(Block("head", (part(name, bold[2].rstrip(":")),), depth=7))
            continue
        if bullet := _BULLET.match(line):
            words = bullet[4]
            one = part(name, words, sourced=sourced)
            if (bullet[3] or "").lower() == "x":
                one = replace(one, text=f"{one.text} (done)")
            depth = len(bullet[1].expandtabs(4)) // 2
            blocks.append(Block("step" if bullet[2] else "item", (one,), depth=min(depth, 3)))
            continue
        whole = "".join(one.raw for one in known).strip() == line.strip()
        if whole and len(known) > 1:
            some = [
                part(f"{name}.{at}", one.raw, sourced=bool(one.proof.places or one.yours))
                for at, one in enumerate(known)
            ]
        else:
            some = [part(name, line.strip(), sourced=sourced)]
        if some := [one for one in some if one.text]:  # one may have been a time alone
            blocks.append(Block("text", tuple(some)))
    return _levelled(blocks)


def _levelled(blocks: list[Block]) -> list[Block]:
    """A list that begins further in than it need begins at the edge."""

    out: list[Block] = []
    least = 0
    for number, block in enumerate(blocks):
        if block.kind not in {"item", "step"}:
            out.append(block)
            continue
        if not out or out[-1].kind not in {"item", "step"}:
            least = min(later.depth for later in _while_list(blocks[number:]))
        out.append(replace(block, depth=block.depth - least))
    return out


def _while_list(blocks: list[Block]) -> Iterator[Block]:
    for block in blocks:
        if block.kind not in {"item", "step"}:
            return
        yield block


def _said(
    row: dict[str, Any], lines: list[dict[str, Any]], voices: dict[str, Any], me: str
) -> list[Block]:
    """The transcript, a paragraph a turn, without its times."""

    if not lines:
        text = str(row.get("text") or "")
        paragraphs = [one.strip() for one in re.split(r"\n\s*\n", text) if one.strip()]
        return [Block("text", (Part(f"t{n}", _plain(one)),)) for n, one in enumerate(paragraphs)]
    turns: list[list[Any]] = []  # who, the words, the end
    for line in lines:
        who = speaker_label(line, voices)
        who = me if who == "You" and me else who
        words = " ".join(str(line.get("text") or "").split())
        if not words:
            continue
        start = float(line.get("start") or 0)
        last = turns[-1] if turns else None
        goes_on = last and last[0] == who and start - last[2] <= NEW_TURN_SECONDS
        if last and goes_on and len(last[1]) < NEW_TURN_CHARS:
            last[1] += f" {words}"
            last[2] = float(line.get("end") or start)
        else:
            turns.append([who, words, float(line.get("end") or start)])
    alone = len({who for who, _words, _end in turns}) < 2
    return [
        Block("said", (Part(f"t{n}", _plain(words)),), who="" if alone else who)
        for n, (who, words, _end) in enumerate(turns)
    ]


def _plain(text: str) -> str:
    """Words that were said, or typed as they are: an asterisk in them is one."""

    return re.sub(r"([\\*_`\[])", r"\\\1", text)


# "You" --------------------------------------------------------------------------------------------

_LABEL = re.compile(r"^(\W*)([^:.!?]{1,60}?)(\W*:)")
_IS = {
    "are": "is", "have": "has", "were": "was", "do": "does", "aren't": "isn't",
    "haven't": "hasn't", "weren't": "wasn't", "don't": "doesn't", "'re": " is", "'ve": " has",
    "'ll": " will", "'d": " would", "go": "goes",
}  # fmt: skip
# After "You": as it is for anybody. ("You can", "you may" speak of whoever uses the thing.)
_SAME = {
    "will", "would", "should", "must", "shall", "won't", "wouldn't", "shouldn't", "had",
    "hadn't", "did", "didn't", "was", "and", "said", "told", "asked", "sent", "took", "gave",
    "got", "made", "thought", "felt", "knew", "wrote", "brought", "left", "met", "ran", "saw",
    "went", "came", "kept", "found", "heard", "put", "set", "began", "chose", "drew", "led",
    "read", "spoke", "understood", "also",
}  # fmt: skip
_NOW = {
    "need", "want", "plan", "agree", "send", "write", "ask", "take", "check", "look", "get",
    "work", "own", "prefer", "expect", "hope", "offer", "suggest", "like", "feel", "believe",
    "know", "share", "review", "follow", "schedule", "prepare", "finish", "think", "see",
    "bring", "call", "talk", "book", "draft", "fix", "move", "start", "stop", "keep", "owe",
}  # fmt: skip
_BESIDE = r"(?:also |then |still |already |now |both |only |just )?"
_SUBJECT = re.compile(
    rf"(?:(?<=^)|(?<=[.!?:;,] )|(?<=\*\*))You(['’](?:re|ve|ll|d))?\b(\*\*)? ?({_BESIDE})([\w'’]*)"
)
_OBJECT = re.compile(
    r"\b(asked|told|gave|sent|reminded|promised|thanked|asks|tells|gives|sends|to|with|for|from|by"
    r"|and) you\b(?!['’]| (?:can|could|may|might|are|have|want|need|will|do|don))"
)
_QUOTED = re.compile(r"“[^”]*”|\"[^\"]*\"")
_ANY_YOU = re.compile(r"\b(?:you|your|yours|yourself)\b(?!-)", re.I)
_NO_NAME = re.compile(
    r"^\W*(Them|Speaker \d+|Room \d+|In the room|Mic)\b(?=\W*:|\W+(?:and|will|to)\b)"
)


def as_others_read(text: str, me: str) -> tuple[str, bool]:
    """A line of a write-up with ``me`` for "You", and whether it still says "you" of somebody."""

    quotes: list[str] = []

    def aside(found: re.Match[str]) -> str:
        quotes.append(found[0])
        return f"\x00{len(quotes) - 1}\x00"

    words = _QUOTED.sub(aside, text)
    if me:
        words = _named(words, me)
    still = bool(_ANY_YOU.search(words))
    return re.sub(r"\x00(\d+)\x00", lambda found: quotes[int(found[1])], words), still


def _named(text: str, me: str) -> str:
    if text.strip("*_ ") == "You":  # the owner, in a table
        return text.replace("You", me)
    label = _LABEL.match(text)
    owner = label[2].strip("*_ ") if label else ""
    owned = brief.is_name(owner)
    if label and owned and re.search(r"\bYou\b", owner):
        who = re.sub(r"\bYou\b", lambda _found: me, label[2])
        rest = text[label.end() :]
        return f"{label[1]}{who}{label[3]}{_theirs(rest) if owner == 'You' else rest}"
    done = False

    def subject(found: re.Match[str]) -> str:
        nonlocal done
        short, bold, beside, verb = found[1], found[2] or "", found[3], found[4]
        if short:
            done = True
            return f"{me}{_IS[short.replace('’', chr(39)).lower()]}{bold} {beside}{verb}"
        plain = verb.replace("’", "'").lower()
        if plain in _IS:
            verb = _IS[plain].strip()
        elif plain in _NOW:
            verb = _third(verb)
        elif plain not in _SAME and not plain.endswith("ed"):
            return found[0]
        done = True
        return f"{me}{bold} {beside}{verb}"

    text = _SUBJECT.sub(subject, text)
    if owned:
        return text  # it is somebody else who is told what to do with "your"
    text = re.sub(r"(?<=[\w,] )You\b(?=[.,;!?)]|$| and\b)", lambda _found: me, text)
    text = _OBJECT.sub(lambda found: f"{found[1]} {me}", text)
    return _theirs(text) if done else text


def _theirs(text: str) -> str:
    """ "Sam: send your slides" says "your" of Sam."""

    for one, other in (("your", "their"), ("yours", "theirs"), ("yourself", "themselves")):
        text = re.sub(rf"\b{one}\b", other, text)
    return text


def _third(verb: str) -> str:
    if verb.endswith(("s", "x", "z", "ch", "sh", "o")):
        return f"{verb}es"
    return f"{verb[:-1]}ies" if re.search(r"[^aeiou]y$", verb) else f"{verb}s"


def _nameless(text: str) -> list[str]:
    found = _NO_NAME.match(text)
    return [found[1]] if found else []


# As HTML and as text ------------------------------------------------------------------------------

_INLINE = re.compile(
    r"\\(?P<as_is>[\\*_`\[])"
    r"|\*\*(?P<bold>.+?)\*\*(?!\*)|(?<!\w)__(?P<bold2>.+?)__(?!\w)"
    r"|\*(?=\S)(?P<it>[^*]+?)(?<=\S)\*|(?<![\w_])_(?=\S)(?P<it2>[^_]+?)(?<=\S)_(?![\w_])"
    r"|`(?P<code>[^`]+)`"
    r"|\[(?P<name>[^\]]+)\]\((?P<link>https?://[^\s)]+)\)"
)


_AS_IT_IS = Run("")


def runs(text: str, look: Run = _AS_IT_IS) -> list[Run]:
    out: list[Run] = []
    at = 0
    for found in _INLINE.finditer(text):
        if found.start() > at:
            out.append(replace(look, text=text[at : found.start()]))
        at = found.end()
        if found["as_is"]:
            out.append(replace(look, text=found["as_is"]))
        elif bold := found["bold"] or found["bold2"]:
            out += runs(bold, replace(look, bold=True))
        elif italic := found["it"] or found["it2"]:
            out += runs(italic, replace(look, italic=True))
        elif found["code"]:
            out.append(replace(look, text=found["code"], code=True))
        else:
            out += runs(found["name"], replace(look, link=found["link"]))
    if at < len(text):
        out.append(replace(look, text=text[at:]))
    return out


def _inline(text: str, *, shown: bool = False) -> str:
    """``shown``: in the window, where a link is only looked at."""

    out = ""
    for run in runs(text):
        words = html.escape(run.text, quote=False)
        for on, tag in ((run.code, "code"), (run.italic, "i"), (run.bold, "b")):
            words = f"<{tag}>{words}</{tag}>" if on else words
        if run.link:
            where = html.escape(run.link)
            words = f"<u>{words}</u>" if shown else f'<a href="{where}">{words}</a>'
        out += words
    return out


def _words(text: str) -> str:
    return "".join(
        f"{run.text} ({run.link})" if run.link and run.link != run.text else run.text
        for run in runs(text)
    )


def _shown_words(text: str) -> str:
    """The words alone, as they are put in a field to be changed."""

    return "".join(run.text for run in runs(text))


def as_html(made: Paper) -> str:
    """For the clipboard: headings and lists, in the font of wherever it is pasted."""

    out = ['<meta charset="utf-8">']
    if made.top:
        out.append(f"<p>{html.escape(made.top, quote=False).replace(chr(10), '<br>')}</p>")
    out.append(f"<h2>{html.escape(made.title, quote=False)}</h2>")
    out.append(f"<p>{html.escape(made.facts, quote=False)}</p>")
    lists: list[str] = []
    before = ""

    def close(depth: int) -> None:
        while len(lists) > depth:
            out.append(f"</li></{lists.pop()}>")

    for block in made.blocks:
        words = " ".join(_inline(part.text) for part in block.parts)
        if before == "row" and block.kind != "row":
            out.append("</table>")
        if block.kind in {"item", "step"}:
            tag = "ul" if block.kind == "item" else "ol"
            depth = min(block.depth, len(lists)) + 1
            close(depth)
            if len(lists) == depth and lists[-1] != tag:
                close(depth - 1)
            if len(lists) == depth:
                out.append("</li>")
            else:
                out.append(f"<{tag}>")
                lists.append(tag)
            out.append(f"<li>{words}")
        else:
            close(0)
            if block.kind == "head":
                out.append(f"<h3>{words}</h3>")
            elif block.kind == "row":
                if before != "row":
                    out.append(
                        '<table border="1" cellpadding="6" style="border-collapse:collapse">'
                    )
                cell = "td" if block.depth else "th"
                cells = "".join(f"<{cell}>{_inline(p.text)}</{cell}>" for p in block.parts)
                out.append(f"<tr>{cells}</tr>")
            else:
                who = f"<b>{html.escape(block.who, quote=False)}:</b> " if block.who else ""
                out.append(f"<p>{who}{words}</p>")
        before = block.kind
    close(0)
    if before == "row":
        out.append("</table>")
    return "".join(out)


def as_text(made: Paper, *, title: bool = True) -> str:
    """For a plain field and a message: no signs of Markdown's."""

    out = [made.top] if made.top else []
    out += [made.title] if title else []
    out.append(made.facts)
    before = ""
    number: dict[int, int] = {}
    for block in made.blocks:
        words = " ".join(_words(part.text) for part in block.parts)
        together = block.kind == before == "row" or (
            block.kind in {"item", "step"} and before in {"item", "step", "head"}
        )
        if block.kind in {"item", "step"}:
            if before != block.kind:
                number = {}
            number = {depth: at for depth, at in number.items() if depth <= block.depth}
            number[block.depth] = number.get(block.depth, 0) + 1
            sign = "•" if block.kind == "item" else f"{number[block.depth]}."
            words = f"{'   ' * block.depth}{sign} {words}"
        elif block.kind == "row":
            words = ", ".join(_words(part.text) for part in block.parts if part.text)
        elif block.who:
            words = f"{block.who}: {words}"
        if together:
            out[-1] += f"\n{words}"
        else:
            out.append(words)
        before = block.kind
    return "\n\n".join(out) + "\n"


def as_markdown(made: Paper) -> str:
    """For the tools of destinations.py, which put it in their own way; they have its title."""

    out: list[str] = [_plain(made.top)] if made.top else []
    before = ""
    for block in made.blocks:
        words = " ".join(part.text for part in block.parts)
        if block.kind == "head":
            words = f"## {words}"
        elif block.kind in {"item", "step"}:
            words = f"{'  ' * block.depth}{'-' if block.kind == 'item' else '1.'} {words}"
        elif block.kind == "row":
            words = f"- {', '.join(part.text for part in block.parts if part.text)}"
        elif block.who:
            words = f"**{block.who}:** {words}"
        lists = {"item", "step", "row"}
        if block.kind in lists and before in lists:
            out[-1] += f"\n{words}"
        else:
            out.append(words)
        before = block.kind
    return re.sub(r"\\([\\*_`\[])", r"\1", "\n\n".join(out))


# The window's commands ----------------------------------------------------------------------------


def account_name() -> str:
    """What this computer's account is called: offered as the user's name, for them to change."""

    try:
        import pwd

        return " ".join(pwd.getpwuid(os.getuid()).pw_gecos.split(",")[0].split())
    except (ImportError, KeyError):
        return ""


def _name(value: Any) -> str:
    name = " ".join(re.sub(r"[\x00-\x1f\x7f<>*_`\\:|]", " ", str(value or "")).split())
    return name[:NAME_CHARS]


def _kept_name(service: Any) -> str:
    return _name(getattr(service.config.behavior, "your_name", ""))


def name_for(service: Any, row: dict[str, Any]) -> str:
    """What "you" reads as until the user says otherwise."""

    return _kept_name(service) or _offered(json.loads(str(row.get("metadata_json") or "{}")))


def _offered(metadata: dict[str, Any]) -> str:
    calendar = metadata.get("calendar")
    known = str(calendar.get("you") or "") if isinstance(calendar, dict) else ""
    name = _name("" if "@" in known else known) or _name(account_name())
    return name.split()[0] if name else ""  # as a write-up calls the others


def _row(service: Any, request: dict[str, Any]) -> dict[str, Any]:
    row = service.store.get(int(request.get("id") or 0))
    if row is None or row.get("mode") not in {"meeting", "note"}:
        raise ValueError("It isn’t in History any more")
    return row


def _basis(row: dict[str, Any]) -> str:
    """Changes when what was shown would no longer be what is given."""

    metadata = json.loads(str(row.get("metadata_json") or "{}"))
    kept = [metadata.get(key) for key in ("title", "summary", "notes", "voices", "calendar")]
    whole = json.dumps([row.get("text"), row.get("edited_at"), kept], sort_keys=True, default=str)
    return hashlib.sha256(whole.encode("utf-8", "replace")).hexdigest()[:16]


def _made(service: Any, request: dict[str, Any], row: dict[str, Any], me: str) -> Paper:
    metadata = json.loads(str(row.get("metadata_json") or "{}"))
    parts = request.get("parts")
    lines = service._shown_segments(row, metadata) if "transcript" in (parts or ()) else []
    chosen = [str(one) for one in parts] if isinstance(parts, list) else ["notes"]
    half_days = request.get("half_days") is True
    zone = service.config.behavior.meeting_timezone
    made = paper(row, parts=chosen, me=me, lines=lines, half_days=half_days, zone=zone)
    return replace(made, top=_top(request.get("top"))).said_as(_own_words(request.get("words")))


def _top(value: Any) -> str:
    """The user's words on top, their lines as they were typed."""

    lines = re.split(r"[\r\n]", str(value or "")[:TOP_CHARS])
    return re.sub(r"\n{3,}", "\n\n", "\n".join(" ".join(one.split()) for one in lines)).strip()


def _own_words(value: Any) -> dict[str, str]:
    if not isinstance(value, dict):
        return {}
    return {str(k)[:40]: str(v)[:LINE_CHARS] for k, v in list(value.items())[:LINES]}


def _to(row: dict[str, Any], me: str) -> list[dict[str, str]]:
    """Who the calendar says was there, but the user: nobody where it can't tell which is them."""

    calendar = json.loads(str(row.get("metadata_json") or "{}")).get("calendar")
    if not isinstance(calendar, dict) or not calendar.get("self_known"):
        return []
    you = str(calendar.get("you") or "").casefold()
    return [
        {"name": str(one.get("name") or one["email"]), "email": str(one["email"])}
        for one in calendar.get("attendees") or []
        if isinstance(one, dict)
        and re.fullmatch(r"[^\s@,;?&<>\"]+@[^\s@,;?&<>\"]+", str(one.get("email") or ""))
        and str(one.get("name") or "").casefold() not in {you, me.casefold()}
    ]


def _no_mail(row: dict[str, Any]) -> str:
    """Why it can't be put in a message; "" when it can."""

    if is_private(row):
        return (
            "It is private, so it isn’t put in an email: mail programs keep drafts on their server"
        )
    if outbound.never():
        return f"No email: {outbound.switch()}"
    return ""


def _mailto(made: Paper, to: list[dict[str, str]]) -> tuple[str, bool]:
    """The link that opens a new message with ``made`` in it, and whether it fitted."""

    people = ",".join(quote(one["email"], safe="@") for one in to)
    head = f"mailto:{people}?subject={quote(made.subject, safe='')}"
    body = quote(as_text(made, title=False).replace("\n", "\r\n"), safe="")
    whole = f"{head}&body={body}"
    return (whole, True) if len(whole) <= MAILTO_CHARS else (head, False)


def show(service: Any, request: dict[str, Any]) -> dict[str, Any]:
    """What would be given, as the window draws it, with what the user should know of each line."""

    row = _row(service, request)
    metadata = json.loads(str(row.get("metadata_json") or "{}"))
    kept = _kept_name(service)
    me = _name(request["name"]) if "name" in request else name_for(service, row)
    made = _made(service, request, row, me)
    out = [str(one) for one in request.get("out") or []]
    given = made.without(out)
    says = bool(re.search(r"\b[Yy]ou\b", str(metadata.get("summary") or "")))
    calls = any(line.get("speaker") == "you" for line in metadata.get("segments") or [])
    left = {part.id for block in given.blocks for part in block.parts}
    return {
        "ok": True,
        "basis": _basis(row),
        "title": made.title,
        "facts": made.facts,
        "subject": made.subject,
        "blocks": [
            {
                "kind": block.kind,
                "depth": block.depth,
                "who": block.who,
                "parts": [
                    {
                        "id": part.id,
                        "html": _inline(part.text, shown=True),
                        "words": _shown_words(part.text),
                        "own": part.own,
                        "marks": list(part.marks),
                        "out": part.id not in left,
                    }
                    for part in block.parts
                ],
            }
            for block in made.blocks
        ],
        "has": {
            "notes": bool(str(metadata.get("summary") or "").strip()),
            "mine": bool(str(metadata.get("notes") or "").strip()),
            "transcript": bool(str(row.get("text") or "").strip()),
        },
        "name": {"value": me, "kept": bool(kept), "matters": says or calls},
        "private": is_private(row),
        "mail": {"no": _no_mail(row), "to": _to(row, me), "fits": _mailto(given, [])[1]},
        "pdf": IS_MACOS,
    }


def _given(service: Any, request: dict[str, Any]) -> tuple[dict[str, Any], Paper]:
    """The row, and what was shown of it: nothing else is given than what the user saw."""

    row = _row(service, request)
    if request.get("basis") != _basis(row):
        raise ValueError("It has changed since it was shown. Look at it again")
    name = _name(request.get("name"))
    made = _made(service, request, row, name).without(str(one) for one in request.get("out") or [])
    if not made.blocks:
        raise ValueError("Everything in it is left out")
    if name and name != _kept_name(service):
        save_setting("behavior", "your_name", name)
        service.config.behavior.your_name = name
    return row, made


def _copy(service: Any, row: dict[str, Any], made: Paper) -> None:
    rich, text = as_html(made), as_text(made)
    if IS_MACOS:
        # A private one is for this Mac alone, as when its transcript is copied.
        if not macos_pasteboard.copy_rich(rich, text, here_only=is_private(row)):
            raise ValueError("It couldn’t be copied")
        return
    from . import injector

    types = {"text/html": rich.encode(), "text/plain;charset=utf-8": text.encode()}
    if injector._own_clipboard(types) is not True:
        service.injector.inject(text, paste=False)  # no helper with GTK 4: the words alone


def copy(service: Any, request: dict[str, Any]) -> dict[str, Any]:
    row, made = _given(service, request)
    _copy(service, row, made)
    return {"ok": True}


def mail(service: Any, request: dict[str, Any]) -> dict[str, Any]:
    """Open a new message in the user's own mail program. They send it, or don't."""

    row, made = _given(service, request)
    if why := _no_mail(row):
        raise ValueError(why)
    to = _to(row, _name(request.get("name"))) if request.get("to") is True else []
    link, fits = _mailto(made, to)
    if not fits:
        _copy(service, row, made)
    carried = as_text(made, title=False) if fits else ""
    outbound.open_target(
        link,
        outbound.Trip(
            outbound.HANDED,
            "Your mail program",
            "share",
            "notes",
            outbound.words(made.subject, carried),
            items=(outbound.item(row),),
        ),
    )
    return {"ok": True, "fits": fits}


def paper_asked(value: Any) -> dict[str, Any] | None:
    """What a send says of the paper it was shown as: its parts, the lines left out, the name, and
    the user's own words."""

    if not isinstance(value, dict):
        return None
    listed = {
        key: [str(one)[:40] for one in value[key]][:2_000]
        for key in ("parts", "out")
        if isinstance(value.get(key), list)
    }
    own = {"top": _top(value.get("top")), "words": _own_words(value.get("words"))}
    return {**listed, **own, "name": _name(value.get("name"))}


def to_send(service: Any, row: dict[str, Any], paper: dict[str, Any]) -> str:
    """The same, for Slack, Notion or a webhook (TalkiesService.send_to)."""

    return as_markdown(_made(service, paper, row, paper["name"]).without(paper.get("out") or []))


def pdf(service: Any, request: dict[str, Any]) -> dict[str, Any]:
    """As a PDF, for the window to save where the user says."""

    if not IS_MACOS:
        raise ValueError("A PDF can only be made on a Mac for now")
    _row_, made = _given(service, request)
    return as_pdf(made, "Notes")


def as_pdf(made: Paper, unnamed: str) -> dict[str, Any]:
    """The file, as the window saves it: ``unnamed`` is what it is called without a name."""

    if not IS_MACOS:
        raise ValueError("A PDF can only be made on a Mac for now")
    import base64

    from . import share_pdf

    data = share_pdf.draw(made)
    name = f"{exports.safe_name(made.subject) or unnamed}.pdf"
    return {"ok": True, "name": name, "pdf": base64.b64encode(data).decode("ascii")}


READS: dict[str, str] = {}
_ASKED = ("id", "parts", "out", "name", "half_days", "basis", "to", "top", "words")
WRITES = {
    "/api/share": ("share_show", _ASKED),
    "/api/share/copy": ("share_copy", _ASKED),
    "/api/share/mail": ("share_mail", _ASKED),
    "/api/share/pdf": ("share_pdf", _ASKED),
}
COMMANDS = {"share_show": show, "share_copy": copy, "share_mail": mail, "share_pdf": pdf}
