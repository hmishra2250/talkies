"""Who the unnamed voices on a call may be: from what is said, and who was invited.

People say who they are ("Hi, this is Meera") and name the person they turn to ("Rahul, can
you walk us through it?", "over to you, Priya"). The person named is then usually the next to
speak, and never the one speaking. Those cues, the meeting's invitation and remembered voices
become suggestions for the call's unnamed voices, each with a short reason; the user accepts
one with a click (the Speakers card). Nothing here names a voice by itself.

Only names that could be someone's are looked for: the people invited, the people known by
voice, and, with no invitation to go by, a capitalised word in a self-introduction. A name
said about someone ("Priya is out today") is not a cue: only an introduction or an address is.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

from .diarize import LEARN_SECONDS, similarity

# How much each cue counts for the voice it points at. Not measured (no set of meetings with
# names said in them yet): chosen so that one self-introduction is enough to offer a name, one
# question or hand-off by name is just enough, and a thanks or a greeting only when said twice
# or to someone invited. A voice that addresses a name counts against that name for itself.
INTRODUCED = 3.0
ASKED = 1.5  # asked a question by name, and spoke next
HANDED = 1.5  # handed over to by name ("over to you, Priya"), and spoke next
THANKED = 1.0  # greeted by name and spoke next, or thanked by name having just spoken
SOUNDS_LIKE = 2.0  # a remembered voice's suggestion (diarize.recognise, 0.55-0.7)
INVITED = 0.5  # a name both invited and cued ranks above one only cued
OFFER = 1.5  # a voice is offered a name with at least this much for it, and no tie
NEXT_SECONDS = 10.0  # an address names whoever speaks next, if they start within this
# The invitees left are listed for a voice heard at least as long as a voice is learned from
# (diarize.LEARN_SECONDS): shorter voices are often a mix of people.
LIST_SECONDS = LEARN_SECONDS

WHY = {
    "introduced": "introduced themselves",
    "asked": "was asked a question by name",
    "handed": "was handed over to by name",
    "thanked": "was thanked by name",
    "greeted": "was greeted by name",
    "sounds": "sounds like them from earlier meetings",
}
WEIGHT = {
    "introduced": INTRODUCED,
    "asked": ASKED,
    "handed": HANDED,
    "thanked": THANKED,
    "greeted": THANKED,
    "sounds": SOUNDS_LIKE,
}
ELIMINATED = "the one person invited who isn’t named yet"

# Capitalised words that start introductions without being anyone's name: only for the case
# of no invitation, when any capitalised word after "this is" could otherwise be taken.
NOT_NAMES = frozenset(
    str.split(
        """
        i me my we us you he she they it this that there here everyone everybody all anyone anybody
        someone somebody nobody no yes yeah okay ok so just sorry not well right good great thanks
        thank hello hi hey team guys folks speaking actually really fine sure the a monday tuesday
        wednesday thursday friday saturday sunday january february march april may june july august
        september october november december zoom teams meet google slack
        """
    )
)

WORD = r"[^\W\d_](?:[^\W\d_]|['’-](?=[^\W\d_]))*"
_WORD = re.compile(WORD)
# Leading words that come before an introduction or an address: "Hi everyone, this is ...".
LEAD = re.compile(
    r"(?:(?:hi|hello|hey|hiya|yeah|yes|yep|okay|ok|so|um|uh|well|right|and|sorry|morning|"
    r"good (?:morning|afternoon|evening)|everyone|everybody|all|folks|guys|team|there)"
    r"\b[\s,!.]*)*",
    re.IGNORECASE,
)
# Only the words joining a line to the last: "And thanks, Dev." (greetings kept, unlike LEAD).
JOINING = re.compile(r"(?:(?:and|so|okay|ok|well|right|yeah|yes|um|uh)\b[\s,]*)*", re.I)
INTRO = re.compile(r"(this is|my name is|my name['’]s|i am|i['’]m|it['’]s|it is)\s+", re.I)
ENDED = re.compile(r"\s*(?:[,.!?]|$)")
HERE = re.compile(r"\s+(?:here|speaking)\s*(?:[,.!?]|$)", re.I)
REQUEST = re.compile(r"(?:can|could|would|will|do|did|are|have|what do)\s+you\b", re.I)
HANDOFF = re.compile(r"\b(?:go ahead|over to you|your turn|take it away|floor is yours)\b", re.I)
YOU = re.compile(r"\byou(?:r|rs|['’]re|['’]ve|['’]d|['’]ll)?\b", re.I)
GREETING = re.compile(r"(?:hi|hello|hey|good morning|morning|welcome)\b", re.I)
THANKS = re.compile(r"(?:thanks|thank you|cheers)\b", re.I)
SAID_TO = re.compile(r",\s+(" + WORD + r"(?:\s+" + WORD + r")?)\s*[.!?]*$")
HANDED_OVER = re.compile(
    r"\b(?:hand(?:ing)?|pass(?:ing)?|turn(?:ing)?)\s+(?:it\s+|things\s+)?over\s+to\s+", re.I
)
OVER_TO = re.compile(r"over\s+to\s+(?:you,?\s+)?", re.I)
INTRODUCING = re.compile(r"\b(?:introduce|meet|welcome)", re.I)


@dataclass(frozen=True)
class Cue:
    """A name said in the meeting, as evidence for (or ``against``) one voice being them."""

    voice: str
    name: str
    kind: str  # a key of WHY
    at: float  # when it was said, in seconds
    against: bool = False


class Names:
    """The names a word in the transcript may stand for: the full name or the first name of
    someone invited, known by voice, or already in the meeting (``others``)."""

    def __init__(self, invited: list[str], known: list[str], others: list[str]) -> None:
        self.meeting = {name.casefold() for name in [*invited, *others] if name}
        self.index: dict[str, dict[str, str]] = {}
        for name in [*invited, *known, *others]:
            if not name:
                continue
            for alias in {name, name.split()[0]}:
                self.index.setdefault(alias.casefold(), {}).setdefault(name.casefold(), name)

    def resolve(self, words: list[str]) -> str | None:
        """The one person ``words`` ("Meera", "Meera Iyer") name, or None: nobody, or two
        people it could be (two Rahuls, say, unless only one of them is in the meeting)."""

        for alias in dict.fromkeys([" ".join(words), words[0]]):
            found = self.index.get(alias.casefold())
            if not found:
                continue
            if len(found) == 1:
                return next(iter(found.values()))
            here = [name for key, name in found.items() if key in self.meeting]
            return here[0] if len(here) == 1 else None
        return None


def clean(name: Any) -> str:
    return " ".join(str(name or "").split())[:60]


def speaker(segment: dict[str, Any], told_apart: bool) -> str:
    """Whose line it is: a voice ("them-2", "room-1"), "you", "them" when the call was never
    told apart, or "" when not known (a line on the call not given a voice yet)."""

    if segment.get("voice"):
        return str(segment["voice"])
    side = segment.get("speaker")
    if side == "you":
        return "you"
    return "them" if side == "them" and not told_apart else ""


def sentences(text: str) -> list[str]:
    return [part for part in re.split(r"(?<=[.!?])\s+", " ".join(text.split())) if part]


def take_name(text: str) -> tuple[list[str], str]:
    """The capitalised words (one or two) ``text`` starts with, and what follows them. None
    when the name is someone's possessive ("Meera's"), which says nothing about who speaks."""

    words: list[str] = []
    position = 0
    while len(words) < 2:
        start = position
        if words:
            gap = re.match(r"\s+", text[position:])
            if not gap:
                break
            start += gap.end()
        match = _WORD.match(text, start)
        if not match or not match.group(0)[0].isupper():
            break
        if match.group(0).casefold().endswith(("'s", "’s")):
            return [], text
        words.append(match.group(0))
        position = match.end()
    return words, text[position:]


def _strip_lead(sentence: str) -> str:
    lead = LEAD.match(sentence)
    return sentence[lead.end() :] if lead else sentence


def introduction(sentence: str) -> tuple[list[str], bool] | None:
    """The name a speaker gives as their own in ``sentence``, and whether it may be any
    capitalised word (not after "I'm": "I'm British" is no name)."""

    said = _strip_lead(sentence)
    opening = INTRO.match(said)
    if opening:
        words, rest = take_name(said[opening.end() :])
        how = opening.group(1).casefold().replace("’", "'")
        if not words or (how in {"it's", "it is"} and not (ENDED.match(rest) or HERE.match(rest))):
            return None
        return words, how not in {"i am", "i'm"}
    words, rest = take_name(said)
    if words and HERE.match(rest):  # "Meera here." "Rahul speaking."
        return words, True
    return None


def addresses(sentence: str) -> Iterator[tuple[list[str], str]]:
    """The names a speaker may be turning to in ``sentence``, and how ("asked", "handed",
    "thanked", "greeted"): "Rahul, can you ...", "... over to you, Priya.", "Thanks, Priya.".
    Several readings can come out ("What do you think, Priya?" starts with a capital too):
    the first that is someone's name counts."""

    said = _strip_lead(sentence)
    words, rest = take_name(said)
    after = rest.lstrip(", ")
    listing = take_name(after)
    if words and not (listing[0] and re.match(r"\s*(?:,|and\b)", listing[1])):
        # Not "Meera, Rahul and I met": a list of people, not someone addressed.
        if rest.startswith(","):
            if HANDOFF.match(after):
                yield words, "handed"
            elif YOU.search(after) or sentence.rstrip().endswith("?"):
                yield words, "asked"
        elif REQUEST.match(after) or rest.strip() == "?":
            yield words, "asked"
    plain = sentence[JOINING.match(sentence).end() :]  # type: ignore[union-attr]
    for pattern, kind in ((THANKS, "thanked"), (GREETING, "greeted")):
        opening = pattern.match(plain)
        if opening:
            words, rest = take_name(plain[opening.end() :].lstrip(", "))
            if words and ENDED.match(rest):
                yield words, kind
    tails = []
    if handed := HANDED_OVER.search(sentence):
        tails.append(sentence[handed.end() :])
    if over := OVER_TO.match(said):
        tails.append(said[over.end() :])
    for tail in tails:
        words, rest = take_name(tail)
        if words and ENDED.match(rest):
            yield words, "handed"
    end = SAID_TO.search(sentence)
    words = take_name(end.group(1))[0] if end else []
    if end and words:
        if THANKS.match(plain):
            yield words, "thanked"
        elif GREETING.match(plain):
            yield words, "greeted"
        elif HANDOFF.search(sentence):
            yield words, "handed"
        elif sentence.rstrip().endswith("?") or YOU.search(sentence[: end.start()]):
            yield words, "asked"


def find_cues(
    segments: list[dict[str, Any]], names: Names, *, told_apart: bool, fallback: bool = False
) -> list[Cue]:
    """Introductions and addresses in a meeting's lines, as cues for the voices they name.

    An introduction is a cue for the voice saying it. A thanks by name is a cue for the voice that
    spoke just before (within NEXT_SECONDS): people thank whoever just finished. Any other address
    is a cue for the next voice to speak, if it starts within NEXT_SECONDS of the line and doesn't
    itself speak of the person named (then it is someone else, answering about them). Every address
    is also a cue against the voice saying it.
    ``fallback``: with no invitation, a capitalised word nobody is known by may be a name in
    an introduction ("this is Meera"), though never in an address.
    """

    ordered = sorted(
        enumerate(segments), key=lambda pair: (float(pair[1].get("start") or 0), pair[0])
    )
    lines = [(speaker(segment, told_apart), segment) for _, segment in ordered]
    cues: list[Cue] = []
    for index, (who, segment) in enumerate(lines):
        if not who:
            continue
        text = str(segment.get("text") or "")
        parts = sentences(text)
        at = float(segment.get("start") or 0)
        for number, sentence in enumerate(parts):
            own = None
            for clause in sentence.split(", "):  # "Hi Meera, this is Rahul."
                found = introduction(clause)
                if not found or (
                    INTRODUCING.search(text) and _strip_lead(clause)[:4].casefold() == "this"
                ):
                    continue  # not one, or "Let me introduce ... This is Rahul": someone else
                words, any_word = found
                own = names.resolve(words)
                # The user's own name (or a name in the room) is only ever kept out, so any
                # capitalised word will do there; on the call only without an invitation.
                if own is None and any_word and (fallback or not on_call(who)):
                    kept = [word for word in words if word.casefold() not in NOT_NAMES]
                    own = " ".join(kept) if kept and kept[0] == words[0] else None
                if own:
                    cues.append(Cue(who, own, "introduced", at))
                    break
            if number < len(parts) - 2:  # an address talked past isn't answered
                continue
            said = next(
                (
                    (words, kind, name)
                    for words, kind in addresses(sentence)
                    if (name := names.resolve(words)) and name != own  # "Meera here, can you"
                ),
                None,
            )
            if said is None:
                continue
            words, kind, name = said
            if kind == "thanked":
                # "Thanks, Priya" is said to whoever just finished, not to the next speaker.
                previous = next(
                    ((other, line) for other, line in reversed(lines[:index]) if other != who), None
                )
                if previous is None:
                    continue
                other, line = previous
                gap = at - float(line.get("end") or line.get("start") or 0)
                if not other or gap > NEXT_SECONDS:
                    continue
                cues.append(Cue(other, name, kind, at))
                cues.append(Cue(who, name, kind, at, against=True))
                continue
            following = next(
                ((other, line) for other, line in lines[index + 1 :] if other != who), None
            )
            if following is None:
                continue
            other, line = following
            gap = float(line.get("start") or 0) - float(segment.get("end") or at)
            reply = str(line.get("text") or "")
            if not other or gap > NEXT_SECONDS or re.search(rf"\b{re.escape(words[0])}\b", reply):
                continue
            cues.append(Cue(other, name, kind, at))
            cues.append(Cue(who, name, kind, at, against=True))
    return cues


def _same_person(a: str, b: str) -> bool:
    """Names for one person: alike, or one of them only a first name that the other starts
    with ("Meera" typed for a voice, "Meera Iyer" invited)."""

    a_words, b_words = a.casefold().split(), b.casefold().split()
    if a_words == b_words:
        return True
    return (len(a_words) == 1 or len(b_words) == 1) and a_words[0] == b_words[0]


def suggest(
    segments: list[dict[str, Any]],
    voices: dict[str, dict[str, Any]] | None,
    *,
    calendar: dict[str, Any] | None = None,
    known: dict[str, dict[str, Any]] | None = None,
) -> dict[str, dict[str, Any]]:
    """Names to offer the call's unnamed voices: ``{voice: {"offer": {"name", "why"},
    "names": [...]}}``, either part left out when there is none.

    ``offer`` is the one-click suggestion, made only on evidence: cues in the lines (see
    ``find_cues``) and a remembered voice's suggestion add up, an address by the voice itself
    subtracts, and a name both invited and cued counts a little more. Each person is offered
    to one voice at most, the strongest first; two names alike for one voice offer neither.
    Then, as before, when one unnamed voice and one invited person are left, that pair.
    ``names``: the names to pick from for that voice, the likeliest first: names cued for it,
    then the invited people left (for a voice heard LIST_SECONDS or more), ranked by how much
    the voice sounds like those of them known by voice (``known``, from diarize.profiles).

    Never offered: a name a voice in this meeting already has (but to a voice that sounds the
    same as that one, which the name then joins to it), the user's own (the calendar's
    ``you``, or a name introduced on the user's microphone), or names for people in the room.
    """

    voices = voices or {}
    known = known or {}
    calendar = calendar or {}
    invited: list[str] = []
    for person in calendar.get("attendees") or []:
        name = clean(person.get("name")) if isinstance(person, dict) else ""
        if name and "@" not in name and name not in invited:
            invited.append(name)
    named = [clean(value.get("name")) for value in voices.values() if value.get("name")]
    yours = [name for name in (clean(calendar.get("you")), "You") if name]
    people = {clean(person.get("name")): person for person in known.values() if person.get("name")}
    names = Names(invited, list(people), [*named, *yours])
    told_apart = bool(voices)
    cues = find_cues(segments, names, told_apart=told_apart, fallback=not invited)

    # Not offered to anyone on the call: the user, and people in the room, by their own word.
    yours += [cue.name for cue in cues if cue.kind == "introduced" and not on_call(cue.voice)]

    def excluded(name: str) -> bool:
        return any(_same_person(name, other) for other in [*named, *yours])

    open_voices = [key for key, value in voices.items() if on_call(key) and not value.get("name")]
    if not told_apart and any(segment.get("speaker") == "them" for segment in segments):
        open_voices = ["them"]  # the call never told apart: "Them" is one voice
    scores: dict[tuple[str, str], float] = {}
    reasons: dict[tuple[str, str], dict[str, float]] = {}

    def joins(voice: str, name: str) -> bool:
        # One person heard as two voices (diarize.recognise): the other has the name already.
        twin = ((voices.get(voice) or {}).get("suggestion") or {}).get("joins")
        return bool(twin) and clean((voices.get(twin) or {}).get("name")) == name

    def add(voice: str, name: str, kind: str, against: bool = False) -> None:
        if voice not in open_voices or (excluded(name) and not joins(voice, name)):
            return
        weight = -WEIGHT[kind] if against else WEIGHT[kind]
        scores[voice, name] = scores.get((voice, name), 0.0) + weight
        if not against:
            reasons.setdefault((voice, name), {})
            reasons[voice, name][kind] = reasons[voice, name].get(kind, 0.0) + weight

    for cue in cues:
        add(cue.voice, cue.name, cue.kind, cue.against)
    for key in open_voices:
        offered = (voices.get(key) or {}).get("suggestion") or {}
        if offered.get("name"):
            add(key, clean(offered["name"]), "sounds")
    folded = {name.casefold() for name in invited}
    ranked = {
        pair: score + (INVITED if score > 0 and pair[1].casefold() in folded else 0.0)
        for pair, score in scores.items()
    }

    offers: dict[str, dict[str, str]] = {}
    used: set[str] = set()
    for score, voice, name in sorted(
        ((score, voice, name) for (voice, name), score in ranked.items() if score >= OFFER),
        key=lambda item: (-item[0], item[1], item[2]),
    ):
        if voice in offers or name.casefold() in used:
            continue
        rivals = [
            other
            for (key, other), value in ranked.items()
            if key == voice and other != name and other.casefold() not in used and value > 0
        ]
        if any(ranked[voice, other] >= score for other in rivals) or (
            voice == "them" and rivals  # the whole call as one voice: only one name said
        ):
            continue
        kinds = sorted(reasons[voice, name].items(), key=lambda item: -item[1])
        offers[voice] = {"name": name, "why": " and ".join(WHY[kind] for kind, _ in kinds[:2])}
        used.add(name.casefold())

    left = [name for name in invited if not excluded(name) and name.casefold() not in used]
    waiting = [voice for voice in open_voices if voice not in offers]
    if len(waiting) == 1 and len(left) == 1 and scores.get((waiting[0], left[0]), 0.0) >= 0:
        offers[waiting[0]] = {"name": left[0], "why": ELIMINATED}
        used.add(left[0].casefold())

    out: dict[str, dict[str, Any]] = {}
    for voice in open_voices:
        value = voices.get(voice) or {}
        offer = offers.get(voice)
        mine = {offer["name"].casefold()} if offer else set()
        seconds = value.get("seconds")
        listed = [name for (key, name), score in ranked.items() if key == voice and score > 0]
        if seconds is None or float(seconds) >= LIST_SECONDS or offer:
            listed += [name for name in left if name not in listed]
        if offer and offer["name"] not in listed:
            listed.insert(0, offer["name"])
        listed = [
            name
            for name in listed
            if (name.casefold() not in used or name.casefold() in mine)
            and scores.get((voice, name), 0.0) >= 0
        ]

        def order(
            name: str, voice: str = voice, value: dict[str, Any] = value, mine: set[str] = mine
        ) -> tuple:
            heard = similarity(value.get("embedding"), (people.get(name) or {}).get("embedding"))
            return (
                name.casefold() not in mine,
                -ranked.get((voice, name), 0.0),
                -heard,
                invited.index(name) if name in invited else len(invited),
            )

        listed.sort(key=order)
        entry: dict[str, Any] = {}
        if offer:
            entry["offer"] = offer
        if listed:
            entry["names"] = listed
        if entry:
            out[voice] = entry
    return out


def on_call(voice: str) -> bool:
    """A voice on the call ("them-2"), or the call as one voice ("them")."""

    return voice == "them" or voice.startswith("them-")
