"""Invented rambles (fixtures/rambles), said aloud on paper: every word gets a time.

The texts were written for these tests: "==" stands where the speaker goes on to another thing, and
"…" where they look for words in the middle of one. How long each pause lasts is drawn, seeded, from
spreads that overlap on purpose: a third of the changes of subject have hardly a pause, and people
who look for a word are often silent for longer than that. A share of the full stops is moved, as a
speech model does where somebody hesitates. So the pauses are a guess about people, not measured.
"""

from __future__ import annotations

import itertools
import math
import random
import re
from dataclasses import dataclass
from pathlib import Path

from talkies import blocks, second_thoughts

FOLDER = Path(__file__).parent / "fixtures" / "rambles"
LEAST_SECONDS = 60.0
# (median seconds, spread) of the pause after a word.
WORD, COMMA, SENTENCE, SEARCH, THING = (0.03, 0.6), (0.2, 0.6), (0.55, 0.6), (1.1, 0.5), (1.6, 0.55)


@dataclass(frozen=True)
class Ramble:
    name: str
    text: str
    begins: tuple[int, ...]  # the words another thing begins at, by number
    segments: list[dict]
    changes: tuple[tuple[str, str], ...]
    seconds: float


def _read(name: str) -> list[tuple[str, list[str], tuple[tuple[str, str], ...]]]:
    found = []
    for part in re.split(r"^### ", (FOLDER / name).read_text(encoding="utf-8"), flags=re.M)[1:]:
        title, _, body = part.partition("\n")
        changes: tuple[tuple[str, str], ...] = ()
        if body.startswith("mind:"):
            line, _, body = body.partition("\n")
            pairs = [one.split(">") for one in line.removeprefix("mind:").split(";")]
            changes = tuple((old.strip(), new.strip()) for old, new in pairs)
        found.append((title.strip(), [one.strip() for one in body.split("\n==\n")], changes))
    return found


def _said(name: str, things: list[str], changes: tuple, seed: str) -> Ramble:
    draw = random.Random(seed)
    pace, slow = draw.lognormvariate(0, 0.15), draw.lognormvariate(0, 0.25)

    def pause(kind: tuple[float, float]) -> float:
        return min(6.0, slow * kind[0] * math.exp(draw.gauss(0, kind[1])))

    words: list[str] = []
    times: list[tuple[float, float]] = []
    begins, clock = [], 0.4
    capital = False
    for number, thing in enumerate(things):
        if number:
            begins.append(len(words))
        said = thing.split()
        for index, word in enumerate(said):
            if capital:
                word, capital = word[:1].upper() + word[1:], False
            last = index == len(said) - 1
            kind = WORD
            if last:
                kind = THING if number < len(things) - 1 else SENTENCE
            elif word.endswith("…"):
                kind = SEARCH
                if draw.random() < 0.3:  # heard as the end of a sentence
                    word, capital = word.rstrip("…") + ".", True
                else:
                    word = word.rstrip("…") + draw.choice(["", ",", "..."])
            elif re.search(r"[.?!:]\"?$", word):
                kind = SENTENCE
                if word.endswith(".") and draw.random() < 0.06:  # run on
                    word = word[:-1] + ","
            elif word.endswith(","):
                kind = COMMA
            took = (0.12 + 0.055 * len(word)) * pace
            times.append((clock, clock + took))
            words.append(word)
            clock += took + pause(kind)
    # In lines of up to some twelve seconds, as the pieces come from the model.
    segments, first = [], 0
    for index in range(len(words)):
        if index == len(words) - 1 or times[index][1] - times[first][0] > 12:
            segments.append(
                {
                    "start": round(times[first][0], 2),
                    "end": round(times[index][1], 2),
                    "text": " ".join(words[first : index + 1]),
                    "words": [round(start, 2) for start, _ in times[first : index + 1]],
                }
            )
            first = index + 1
    return Ramble(name, " ".join(words), tuple(begins), segments, changes, clock)


def rambles(*names: str) -> list[Ramble]:
    """The rambles of these files, each of a minute or more: one that is shorter goes on with the
    next. Every fourth is said on with the three after it, for some of four to six minutes."""

    read = [one for name in names for one in _read(name)]
    found = []
    waiting: tuple[str, list[str], tuple] | None = None
    for one in read:
        if waiting is not None:
            one = (f"{waiting[0]} + {one[0]}", [*waiting[1], *one[1]], (*waiting[2], *one[2]))
        said = _said(*one, seed=one[0])
        waiting = one if said.seconds < LEAST_SECONDS else None
        if waiting is None:
            found.append(said)
    for index in range(0, len(read) - 3, 4):
        some = read[index : index + 4]
        found.append(
            _said(
                "long: " + " + ".join(one[0] for one in some),
                [thing for one in some for thing in one[1]],
                tuple(change for one in some for change in one[2]),
                seed=f"long {index}",
            )
        )
    return found


def begins_of(ramble: Ramble, found: list[blocks.Block]) -> list[int]:
    begins, words = [], 0
    for block in found:
        begins.append(words)
        words += len(block.text.split())
    return begins[1:]


@dataclass
class Score:
    """How the blocks compare with where the writer had them."""

    rambles: int = 0
    there: int = 0  # changes of subject
    found: int = 0  # blocks begun
    right: int = 0  # ... at one, give or take two words
    errors: float = 0.0  # Pk, summed

    @property
    def precision(self) -> float:
        return self.right / max(1, self.found)

    @property
    def recall(self) -> float:
        return self.right / max(1, self.there)

    @property
    def f1(self) -> float:
        return 2 * self.right / max(1, self.there + self.found)

    def add(self, truth: tuple[int, ...], begins: list[int], words: int) -> None:
        self.rambles += 1
        self.there += len(truth)
        self.found += len(begins)
        left = list(truth)
        for begin in begins:
            near = next((one for one in left if abs(one - begin) <= 2), None)
            if near is not None:
                left.remove(near)
                self.right += 1
        self.errors += _pk(truth, begins, words)

    def __str__(self) -> str:
        return (
            f"{self.rambles} rambles, {self.there} changes of subject, {self.found} blocks begun: "
            f"precision {self.precision:.2f}, recall {self.recall:.2f}, F1 {self.f1:.2f}, "
            f"Pk {self.errors / max(1, self.rambles):.3f}"
        )


def _pk(truth: tuple[int, ...], begins: list[int], words: int) -> float:
    """The share of pairs of words, half a thing apart, wrongly put in one block or in two."""

    apart = max(2, round(words / (len(truth) + 1) / 2))

    def between(marks: list[int] | tuple[int, ...], one: int) -> bool:
        return any(one < mark <= one + apart for mark in marks)

    pairs = range(0, max(1, words - apart))
    return sum(between(truth, one) != between(begins, one) for one in pairs) / len(pairs)


def pauses_only(ramble: Ramble) -> list[int]:
    """The plain rule, to compare with: every pause over 1.2 s, and every "next thing"."""

    words = blocks._words(ramble.text, ramble.segments)
    return [
        index
        for index, word in enumerate(words)
        if index
        and (
            word.pause >= blocks.LONG_PAUSE
            or re.match(r"(?:next|another) thing\b", ramble.text[word.at :], re.IGNORECASE)
        )
    ]


def measure(*names: str, show: bool = False) -> tuple[Score, Score]:
    ours, plain = Score(), Score()
    for ramble in rambles(*names):
        words = len(ramble.text.split())
        found = blocks.split(ramble.text, ramble.segments)
        begins = begins_of(ramble, found)
        ours.add(ramble.begins, begins, words)
        plain.add(ramble.begins, pauses_only(ramble), words)
        if show:
            print(f"\n## {ramble.name} ({ramble.seconds:.0f} s, {words} words)")
            said = ramble.text.split()
            for begin in begins:
                if not any(abs(begin - one) <= 2 for one in ramble.begins):
                    print("  extra :", " ".join(said[begin : begin + 9]))
            for one in ramble.begins:
                if not any(abs(begin - one) <= 2 for begin in begins):
                    print("  missed:", " ".join(said[one : one + 9]))
    return ours, plain


@dataclass
class Minds:
    """How the changes of mind found compare with those the writer marked."""

    there: int = 0
    right: int = 0  # exactly the sentences that were taken back, and no other
    part: int = 0  # some of them, and no other
    wrong: int = 0  # leads to a sentence that wasn't taken back

    def __str__(self) -> str:
        missed = self.there - self.right - self.part
        return (
            f"{self.there} changes of mind: {self.right} found whole, {self.part} in part, "
            f"{missed} missed, {self.wrong} wrong"
        )


def _marked(text: str) -> tuple[list[str], list[int]]:
    said, taken, inside = [], [], False
    for one in re.split(r"(?<=[.?!])(?=\s)|(?<=[.?!]»)(?=\s)", " ".join(text.split())):
        inside = inside or "«" in one
        if inside:
            taken.append(len(said))
        inside = inside and "»" not in one
        said.append(re.sub("[«»]", "", one).strip())
    return said, taken


def _runs(numbers: list[int]) -> list[set[int]]:
    runs: list[set[int]] = []
    for one in numbers:
        if runs and one - 1 in runs[-1]:
            runs[-1].add(one)
        else:
            runs.append({one})
    return runs


def minds(name: str, *, show: bool = False) -> Minds:
    """The dictations of a file in which « » stand around each sentence that is taken back later.
    Two of them one after the other belong to one change."""

    score = Minds()
    for title, things, _ in _read(name):
        said, taken = _marked(" ".join(things))
        groups = _runs(taken)
        found = second_thoughts.changes(said)
        score.there += len(groups)
        for change in found:
            if not set(change.old) <= set(taken):
                score.wrong += 1
                if show:
                    print(
                        "  wrong :",
                        title,
                        "|",
                        [said[n] for n in change.old],
                        "<-",
                        [said[n] for n in change.new],
                    )
        for group in groups:
            got = {n for one in found for n in one.old} & group
            score.right += got == group
            score.part += bool(got) and got != group
            if show and got != group:
                print("  missed:", title, "|", [said[n] for n in group - got])
    return score


def minds_as_heard(name: str, *, show: bool = False) -> Minds:
    """The same, with the full stops where a speech model puts them (``_said``), and the sentences
    as they are cut for the card: right is a change that leads to the words taken back."""

    score = Minds()
    for title, things, _ in _read(name):
        said, taken = _marked(" ".join(things))
        ends = [0, *itertools.accumulate(len(one.split()) for one in said)]
        groups = [
            {word for n in run for word in range(ends[n], ends[n + 1])} for run in _runs(taken)
        ]
        heard = _said(title, [" ".join(said)], (), seed=title)
        pieces = [
            one for block in blocks.split(heard.text, heard.segments) for one in block.sentences
        ]
        starts = [0, *itertools.accumulate(len(one.text.split()) for one in pieces)]
        found = [
            {word for n in one.old for word in range(starts[n], starts[n + 1])}
            for one in second_thoughts.changes([one.text for one in pieces])
        ]
        score.there += len(groups)
        score.right += sum(any(group & one for one in found) for group in groups)
        for change in second_thoughts.changes([one.text for one in pieces]):
            words = {word for n in change.old for word in range(starts[n], starts[n + 1])}
            if not any(group & words for group in groups):
                score.wrong += 1
                if show:
                    old, new = ([pieces[n].text for n in part] for part in (change.old, change.new))
                    print("  wrong :" if change.sure else "  unsure:", title, "|", old, "<-", new)
    return score


if __name__ == "__main__":
    import sys

    kept = [name for name in sys.argv[1:] if name != "--show"]
    for score in measure(*kept, show="--show" in sys.argv):
        print(score)
