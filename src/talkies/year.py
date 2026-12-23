"""A year of talking, for the page and picture that show it (year.js).

Counted on this computer from History, and only counted: no text is read beyond its number of
words. What an app is called and which day was the longest are the user's own business, so the
page leaves them off the picture until they are asked for.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Sequence
from datetime import date, timedelta
from typing import Any

FIRST_DAYS_OF_JANUARY = 10  # until then "your year" is the one that has just ended
FEW_DAYS = 30  # used on fewer than these, it is no year yet: "Your first weeks"


def shown(today: date) -> int:
    """The year to look back on: this one, or in early January the one before."""

    early = today.month == 1 and today.day <= FIRST_DAYS_OF_JANUARY
    return today.year - 1 if early else today.year


def of(
    entries: Iterable[dict[str, Any]],
    meetings: Sequence[tuple[date, float]],
    which: int,
    *,
    today: date,
    typing_wpm: int,
) -> dict[str, Any]:
    """``entries``: everything dictated (store.spoken). ``meetings``: each one's day and seconds."""

    everything = list(entries)
    years = sorted({entry["day"].year for entry in everything} | {day.year for day, _ in meetings})
    said = [entry for entry in everything if entry["day"].year == which]
    met = [seconds for day, seconds in meetings if day.year == which]
    words: Counter[date] = Counter()
    apps: Counter[str] = Counter()
    hours: Counter[int] = Counter()
    for entry in said:
        words[entry["day"]] += entry["words"]
        hours[entry["stamp"].hour] += entry["words"]
        if entry["mode"] == "dictation":
            apps[entry["app"]] += entry["words"]
    dictated = [entry for entry in said if entry["mode"] == "dictation"]
    timed = [entry for entry in dictated if entry["seconds"]]
    seconds = sum(float(entry["seconds"]) for entry in timed)
    saved = sum(max(0.0, e["words"] / typing_wpm - float(e["seconds"]) / 60) for e in timed)
    longest = max(dictated, key=lambda entry: entry["words"], default=None)
    busiest = max(words, key=lambda day: (words[day], day), default=None)
    first = min(words, default=None)
    last = min(today, date(which, 12, 31))
    span = (last - first).days + 1 if first else 0
    return {
        "year": which,
        "years": years,
        "over": today.year > which,
        "words": sum(words.values()),
        "dictations": len(dictated),
        "notes": len(said) - len(dictated),
        "days_used": len(words),
        "few": len(words) < FEW_DAYS,
        "first": first.isoformat() if first else "",
        "last": last.isoformat(),
        # Words of every day from the first to the last, the silent ones too: the wave.
        "daily": [words[first + timedelta(days=n)] for n in range(span)] if first else [],
        "wpm": round(sum(e["words"] for e in timed) * 60 / seconds) if seconds else 0,
        "typing_wpm": typing_wpm,
        "saved_minutes": round(saved, 1),
        "app": apps.most_common(1)[0][0] if apps else "",
        "app_words": apps.most_common(1)[0][1] if apps else 0,
        "hour": max(hours, key=lambda hour: (hours[hour], -hour)) if hours else None,
        "busiest": {"day": busiest.isoformat(), "words": words[busiest]} if busiest else None,
        "longest": {"day": longest["day"].isoformat(), "words": longest["words"]}
        if longest
        else None,
        "meetings": len(met),
        "meeting_minutes": round(sum(met) / 60),
    }
