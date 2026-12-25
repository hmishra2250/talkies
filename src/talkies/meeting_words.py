"""The names of the people on a call, as words to spell right in that meeting.

They come from the calendar event the meeting is matched to (who is invited, and a name in its
title) and from the voices that have a name in it: typed by the user, or known from an earlier
call. Each gives the full name, the first and the last. The service puts them after the user's own
words (``TalkiesService._words_for``), for that meeting alone: nothing here is saved, and the
dictionary stays as the user wrote it.

A wrong word does more harm than a missing one, as it changes what somebody said. So an invitation
known only by its address, a room and a mailing list give none, and nor does a part of a name that
is an English word: with "Mark Long" invited, "mark long passages" is still about passages.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Any

from .name_cues import WORD
from .project_terms import everyday_word, one_of
from .text import _TITLES, _is_english, _plain_name, _squash, common_word, known_word

SHORTEST = 3  # letters in a first or last name taken alone
SHORTEST_FULL = 5  # and in a full name: "An Le" is too near to other words
# With one of these in it, it is a room, a list or a shared calendar, not a person.
_NOBODY = one_of(
    "all board calendar committee conference council crew department dept desk everybody everyone"
    " group groups guild helpdesk info list meeting meetings notifications office projector room"
    " rooms sales squad staff support team teams zoom"
)
# Words of meetings that the word list hasn't, and that a title writes with a capital.
_OF_MEETINGS = one_of(
    "kickoff offboarding offsite onboarding onsite planning podcast retro roadmap scrum standup"
    " teardown timeline walkthrough webinar workstream"
)
_AFTER = one_of("jr sr ii iii iv phd md mba esq")  # "Tavrin Jr", "Ana Tavrin, PhD"
_BESIDE = re.compile(r"\([^)]*\)|\[[^\]]*\]|<[^>]*>")  # "Ana Tavrin (Kestrevo)"
_AND_MORE = re.compile(r"\s+(?:[-–—|/@]|via)\s+.*$", re.IGNORECASE)  # "Ana Tavrin | Kestrevo"


def names_on(calendar: Any, voices: Iterable[Any] = ()) -> list[str]:
    """The names of the people in ``calendar`` (what a meeting keeps of its event,
    calendars.as_meta) and of the ``voices`` with a name, each once, the invited first."""

    calendar = calendar if isinstance(calendar, dict) else {}
    invited = calendar.get("attendees")
    people = [
        person.get("name")
        for person in (invited if isinstance(invited, list) else [])
        if isinstance(person, dict) and not person.get("from_address")
    ]
    if not calendar.get("you_from_address"):
        people.append(calendar.get("you"))
    words = [word for name in [*people, *voices] for word in _of_person(name)]
    return list(dict.fromkeys([*words, *_in_title(calendar.get("title"))]))


def beside(own: Iterable[str], names: Iterable[str]) -> list[str]:
    """``names`` without those the user's ``own`` words spell already, in their own way."""

    taken = {_squash(word) for word in own}
    return [name for name in names if _squash(name) not in taken]


def _of_person(name: Any) -> list[str]:
    """The full name, the first and the last, those of them that are safe to look for."""

    parts = _parts(name)
    if not parts:
        return []
    ends = [parts[0], parts[-1]] if len(parts) > 1 else parts
    found = [part for part in ends if len(part) >= SHORTEST and not _ordinary(part)]
    full = " ".join(parts)
    whole = len(parts) > 1 and len(_squash(full)) >= SHORTEST_FULL
    if whole and not _ordinary(full) and not all(_ordinary(part) for part in parts):
        found.insert(0, full)
    return found


def _parts(name: Any) -> list[str]:
    """A person's name in its parts, first name first; none when it is no person's."""

    value = _AND_MORE.sub("", _BESIDE.sub(" ", " ".join(str(name or "").split())))
    last, comma, first = (part.strip() for part in value.partition(","))
    if comma:
        # "Tavrin, Oksanne" is turned round; "Oksanne Tavrin, PhD" and "..., Kestrevo" are not.
        turned = first and first.casefold().replace(".", "") not in _AFTER
        value = f"{first} {last}" if turned and (" " not in last or last[0].islower()) else last
    parts = value.split()
    if any(re.search(r"[\d@_:]|\w\w\.\w", part) or part.casefold() in _NOBODY for part in parts):
        return []
    # Initials say nothing of how a name is spelled, and "Ana L" would be found in other words.
    parts = [part.strip(".,;'’\"") for part in parts if not re.fullmatch(r"\w\.?|(\w\.)+", part)]
    if parts and parts[0].casefold() in _TITLES:
        del parts[0]
    if parts and parts[-1].casefold() in _AFTER:
        del parts[-1]
    parts = [part for part in parts if part]
    return [_written(part, end=n in (0, len(parts) - 1)) for n, part in enumerate(parts)]


def _written(part: str, *, end: bool) -> str:
    """A name typed all in capitals, or without any, as names are written. ``end``: the first or
    the last, which are no "de" or "van"."""

    if not (part.isupper() and len(part) > 2 or part.islower() and end):
        return part
    value = re.sub(r"[^\W\d_]+", lambda word: word.group().capitalize(), part)
    return re.sub(r"^Mc([a-z])", lambda letter: "Mc" + letter.group(1).upper(), value)


def _ordinary(name: str) -> bool:
    """An English word, one or many ("Banks"), also with its spaces and marks left out."""

    words = {name.casefold(), _squash(name)}
    return any(common_word(word) or word.endswith("s") and common_word(word[:-1]) for word in words)


def _in_title(title: Any) -> list[str]:
    """The names in a meeting's title ("Kestrevo weekly review"): plain capitalised words that
    aren't in the word list, and only where most of the title is English. In another language
    any noun would look like a name; without a word list, any word."""

    words = [re.sub(r"['’]s$", "", word) for word in re.findall(WORD, str(title or ""))]
    if not words or not known_word("the") or not _is_english(words):
        return []
    return [
        word
        for word in words
        if _plain_name(word)
        and word.casefold() not in _OF_MEETINGS
        and not everyday_word(word.casefold())
    ]
