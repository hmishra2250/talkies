"""How well Ask finds the answer, on invented meetings (testset.py): run from the repository with
``PYTHONPATH=src python scripts/ask_eval/run.py``.

``--model <folder>`` adds the search by meaning (meaning.py): the folder that holds its files.

The questions of ``dev`` and ``heldout`` are asked of all the meetings of both together, those of
``blind`` of the meetings of all three, with small talk mixed in so that a meeting is more than
one passage. For every way of searching it reports:

- recall@5: how often a line that answers is in the first five passages;
- MRR: one over the place of the first passage that holds one, averaged (1 is always first);
- line: how often the very first line offered as evidence is one that answers;
- for questions no meeting answers, how often nothing was found, and how often what was found
  was flagged as only loosely related (and, for the rest, how often it was so flagged wrongly).

``dev.txt`` is what the search was built against. ``heldout.txt`` was written first, by an
author who had not seen the search, and is for scoring at the end: tuning on it would make its
numbers mean as little as the other half's. ``blind.txt`` came later, from another author who had
seen neither the search nor the other two, and was scored once, to choose between two models.
"""

from __future__ import annotations

import argparse
import random
import sys
import tempfile
import time
from collections import defaultdict
from pathlib import Path

import testset

from talkies import ask, meaning
from talkies.passages import Passage
from talkies.store import TranscriptStore

HERE = Path(__file__).parent
LINES = 60  # a meeting's length once the small talk is in
PAUSE = 15  # seconds between two lines that small talk can fill


def small_talk(meeting: testset.Meeting) -> list[tuple[int, str, str]]:
    """The meeting's lines with talk that answers nothing between them, always the same."""

    text = (HERE / "small_talk.txt").read_text(encoding="utf-8")
    pools = [block.strip().splitlines() for block in text.split("\n\n")]
    words = " ".join(said for _, _, said in meeting.lines)
    hindi = sum("\u0900" <= ch <= "\u097f" for ch in words) > len(words) // 5
    roman = not hindi and any(f" {word} " in words for word in ("hai", "nahi", "kya"))
    pool = pools[1] if hindi else pools[2] if roman else pools[0]
    chance = random.Random(meeting.key)
    speakers = list(dict.fromkeys(who for _, who, _ in meeting.lines))
    extra = chance.sample(pool, min(len(pool), max(0, LINES - len(meeting.lines))))
    # Between subjects, not between a question and its reply: only where there is a pause.
    ends = [second for second, _, _ in meeting.lines[1:]] + [meeting.lines[-1][0] + 240]
    free = [
        second
        for (start, _, _), end in zip(meeting.lines, ends, strict=True)
        if end - start > PAUSE
        for second in range(start + 6, end - 3)
    ]
    chosen = chance.sample(free, min(len(free), len(extra)))
    return sorted(
        meeting.lines
        + [(at, chance.choice(speakers), said) for at, said in zip(chosen, extra, strict=False)]
    )


def save(store: TranscriptStore, meeting: testset.Meeting, *, edited: bool) -> int:
    """The meeting as Talkies would have saved it; ``edited``: as one whose text was corrected."""

    names = [who for who in dict.fromkeys(w for _, w, _ in meeting.lines) if who != "You"]
    voices = {
        f"them-{number}": {"name": name}
        for number, name in enumerate(names, start=1)
        if name != "Them"
    }
    keys = {value["name"]: key for key, value in voices.items()}
    lines = small_talk(meeting)
    segments = [
        {
            "start": float(second),
            "end": float(second) + 4,
            "text": said,
            "speaker": "you" if who == "You" else "them",
            **({"voice": keys[who]} if who in keys else {}),
        }
        for second, who, said in lines
    ]
    text = " ".join(said for _, _, said in lines)
    metadata = {"segments": segments, "voices": voices}
    if meeting.title:
        metadata["title"] = meeting.title
    saved = store.save(
        mode="meeting",
        text=text,
        raw_text=text,
        audio_path=None,
        note_path=None,
        metadata=metadata,
        app_name=meeting.app,
        created_at=meeting.when.astimezone(),
    )
    if edited:
        store.update_text(saved, text)
    return saved


def by_meaning(store: TranscriptStore, folder: Path) -> meaning.Meaning:
    """The index of every meeting's lines, built as Talkies builds it."""

    # This checkout's worker, which an isolated Python (-I) would look for where Talkies is
    # installed.
    meaning.python_command = lambda module, *args: [sys.executable, "-m", module, *args]
    meaning.PAUSE = 0  # nobody is waiting for a cool laptop
    index = meaning.Meaning(
        store,
        wanted=lambda: True,
        busy=lambda: False,
        worker=meaning.Worker(folder=lambda: folder),
        here=lambda: True,
    )
    began = time.perf_counter()
    index.tick()
    index.wait()
    took = time.perf_counter() - began
    left = len(store.without_vectors(meaning.MODEL))
    print(f"Lines read for their meaning in {took:.0f} s; {left} meetings left out\n")
    return index


def answers(passage: Passage, wanted: list[tuple[int, str]]) -> bool:
    text = passage.text.replace("\n", " ")  # a corrected transcript has its own lines
    return any(passage.meeting_id == meeting and said in text for meeting, said in wanted)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--set", choices=("dev", "heldout", "blind"), default="dev")
    parser.add_argument("--misses", action="store_true", help="show the questions not answered")
    parser.add_argument("--model", type=Path, help="folder of the embedding model, for hybrid")
    options = parser.parse_args()
    names = ("dev", "heldout", "blind") if options.set == "blind" else ("dev", "heldout")
    sets = {name: testset.load(HERE / f"{name}.txt") for name in names}
    with tempfile.TemporaryDirectory() as folder:
        store = TranscriptStore(Path(folder) / "history.sqlite3")
        ids: dict[str, int] = {}
        said_at: dict[tuple[str, int], str] = {}
        for meetings, _ in sets.values():
            for number, meeting in enumerate(meetings):
                ids[meeting.key] = save(store, meeting, edited=number % 6 == 5)
                said_at |= {(meeting.key, second): said for second, _, said in meeting.lines}
        ways: dict[str, dict] = {"lexical": {"expand": False}, "expanded": {"expand": True}}
        if options.model:
            index = by_meaning(store, options.model)
            ways["by meaning, no other words"] = {"expand": False, "meaning": index.near}
            ways["hybrid"] = {"meaning": index.near}
        questions = sets[options.set][1]
        print(f"{options.set}: {len(questions)} questions over {len(ids)} meetings\n")
        head = f"{'':10}{'':10}{'n':>4}{'recall@5':>10}{'MRR':>7}{'line':>7}"
        for name, how in ways.items():
            report(name, store, questions, ids, said_at, how, head, options.misses)
        if options.model:
            index.close()


def report(name, store, questions, ids, said_at, how, head, misses) -> None:  # noqa: ANN001
    scores: dict[str, list[tuple[float, float, float]]] = defaultdict(list)
    nothing = loose = none = wrongly = 0
    began = time.perf_counter()
    for question in questions:
        found = ask.search(store, question.text, **how)
        if question.kind == "none":
            none += 1
            nothing += not found.ranked
            loose += found.loose
            continue
        wanted = [(ids[key], said_at[key, second]) for key, second in question.answers]
        places = [i for i, p in enumerate(found.ranked, start=1) if answers(p, wanted)]
        first = places[0] if places else 0
        line = False
        if found.ranked:
            best = found.ranked[0]
            quote = best.lines[best.best_line()].text
            line = any(
                best.meeting_id == meeting and (said in quote or quote in said)
                for meeting, said in wanted
            )
        wrongly += found.loose or not found.ranked
        scores[question.kind].append((float(0 < first <= 5), 1 / first if first else 0.0, line))
        if misses and not 0 < first <= 5:
            print(f"  {name} missed ({first or 'not found'}): {question.kind} | {question.text}")
    took = (time.perf_counter() - began) / len(questions)
    print(f"{name}\n{head}")
    everything = [score for kind in scores.values() for score in kind]
    for kind, rows in [*scores.items(), ("all", everything)]:
        means = [sum(column) / len(rows) for column in zip(*rows, strict=True)]
        print(f"{'':10}{kind:10}{len(rows):>4}{means[0]:>10.2f}{means[1]:>7.2f}{means[2]:>7.2f}")
    print(
        f"{'':10}no answer: nothing found for {nothing} of {none}, loosely related for {loose};"
        f" wrongly so for {wrongly} of {len(everything)}. {took * 1000:.0f} ms a question.\n"
    )


if __name__ == "__main__":
    main()
