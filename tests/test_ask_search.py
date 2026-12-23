"""Finding the lines that answer: transcripts as lines and passages, which meetings are read,
and the order passages come in."""

from __future__ import annotations

import sys
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from talkies import ask, retrieval
from talkies.passages import (
    MAX_LINE_CHARS,
    PASSAGE_CHARS,
    Line,
    Passage,
    meeting_lines,
    passages,
    split_text,
)
from talkies.store import TranscriptStore


@pytest.fixture
def store(tmp_path: Path) -> TranscriptStore:
    return TranscriptStore(tmp_path / "history.sqlite3")


def _save(store: TranscriptStore, text: str, *, days_ago: int = 0, **metadata: object) -> int:
    return store.save(
        mode="meeting",
        text=text,
        raw_text=text,
        audio_path=None,
        note_path=None,
        metadata=metadata,
        app_name="Zoom",
        created_at=datetime.now().astimezone() - timedelta(days=days_ago),
    )


def _found(store: TranscriptStore, question: str, **how: object) -> list[int]:
    return [passage.meeting_id for passage in ask.search(store, question, **how).ranked]


# Lines and passages


def _said(start: float, end: float, text: str, who: str = "them") -> dict[str, object]:
    return {"start": start, "end": end, "text": text, "speaker": who}


def test_a_line_joins_what_one_person_says_in_a_row_until_a_sentence_is_done() -> None:
    row = {"text": "whatever"}
    segments = [
        _said(0, 1, "So, um,"),
        _said(1, 5, "the release goes live on Monday, if the checks are green."),
        _said(5, 7, "Which I doubt."),
        _said(7, 8, "Really?", "you"),
        _said(20, 21, "Yes."),
        _said(40, 41, "Next."),  # after a long pause
    ]
    lines = meeting_lines(row, {"segments": segments})
    assert [(line.start, line.end, line.speaker, line.text) for line in lines] == [
        (0, 5, "Them", "So, um, the release goes live on Monday, if the checks are green."),
        (5, 7, "Them", "Which I doubt."),
        (7, 8, "You", "Really?"),
        (20, 21, "Them", "Yes."),
        (40, 41, "Them", "Next."),
    ]
    assert {line.kind for line in lines} == {"said"}


def test_a_meeting_without_usable_times_is_read_as_text() -> None:
    row = {"text": "First thing. \n\nSecond thing."}
    broken = [{"text": "First thing."}, {"start": "x", "end": 2, "text": "Second"}]
    for metadata in ({}, {"segments": []}, {"segments": "?"}, {"segments": broken}):
        lines = meeting_lines(row, metadata)
        assert [(line.text, line.kind, line.start) for line in lines] == [
            ("First thing.", "text", None),
            ("Second thing.", "text", None),
        ]
    timed = {"segments": [_said(0, 2, "First thing, as heard.")]}
    assert meeting_lines(row, timed)[0].kind == "said"
    assert meeting_lines({**row, "edited_at": "2026-11-02"}, timed)[0].kind == "text"


def test_long_text_is_cut_between_sentences_and_nothing_is_lost() -> None:
    long = " ".join(f"Sentence {i} is here." for i in range(300))
    pieces = split_text(long)
    assert all(len(piece) <= MAX_LINE_CHARS and piece.endswith(".") for piece in pieces)
    assert " ".join(pieces) == long
    unbroken = "word " * 400
    assert " ".join(split_text(unbroken)) == unbroken.strip()
    assert all(len(piece) <= MAX_LINE_CHARS for piece in split_text("x" * 5000))


def test_passages_overlap_and_cover_every_line() -> None:
    lines = [Line(f"line number {i} " + "x" * 80, "text") for i in range(40)]
    cut = passages(7, lines)
    assert all(len(passage.text) <= PASSAGE_CHARS + 100 for passage in cut)
    covered = [line for passage in cut for line in passage.lines]
    assert set(covered) == set(lines) and len(covered) > len(lines)
    for one, after in zip(cut, cut[1:], strict=False):
        assert one.first < after.first < one.first + len(one.lines)
        assert after.lines[0] is lines[after.first]
    assert passages(7, []) == []


# Which meetings


def test_the_release_goes_live_answers_when_will_we_ship(store: TranscriptStore) -> None:
    release = _save(store, "The release goes live on Monday.")
    _save(store, "The parking permits are renewed in June.")
    assert _found(store, "When will we ship?") == [release]
    assert _found(store, "When will we ship?", expand=False) == []


@pytest.mark.parametrize(
    ("question", "said"),
    [
        ("What about C++?", "The renderer is C++ all the way down."),
        ("What about C#?", "The client stays on C#."),
        ("Who owns CI?", "CI is Lena's from now on."),
        ("Which PRs are open?", "The PR for the worker is still open."),
        ("Is it in Go?", "We agreed the worker is in Go."),
        ("Any R scripts left?", "Two of the reports are still R."),
        ("the node.js upgrade", "NodeJS has to be on 22 by December."),
        ("the auth service", "auth-service was down for an hour."),
        ("the github migration", "We move it all to Git Hub in May."),
        ("Q3 numbers", "The third quarter was flat."),
        ("लॉन्च कब है?", "The launch is on the third."),
        ("launch kab hai?", "लॉन्च तीन तारीख को है।"),
        ("भुगतान हुआ?", "The payment went out on Friday."),
    ],
)
def test_short_symbol_and_foreign_terms_find_their_meeting(
    store: TranscriptStore, question: str, said: str
) -> None:
    wanted = _save(store, said)
    # Each has the letters of a term above in another word.
    _save(store, "Critical: the airline sent a circular, the decision is a great surprise.")
    _save(store, "Go ahead, let's go through it. It is on us, who else.")
    assert _found(store, question)[:1] == [wanted]


def test_letters_inside_other_words_are_not_a_term(store: TranscriptStore) -> None:
    _save(store, "The airline maintains its aim. Go ahead, said Priya, we go live on Monday.")
    for question in ("What about AI?", "What about CI?", "Is it in Go?", "the PR"):
        assert ask.search(store, question).searched == 0, question


def test_a_common_word_does_not_flood_out_the_rare_one(store: TranscriptStore) -> None:
    wanted = _save(store, "The budget for the regatta is nine thousand.", days_ago=400)
    for number in range(80):
        _save(store, f"Budget review {number}: the budget, the budget and the budget.")
    found = ask.search(store, "What is the budget for the regatta?")
    assert found.ranked[0].meeting_id == wanted and found.searched == 81
    assert len({p.meeting_id for p in found.ranked}) <= ask.MEETINGS_READ


def test_private_discarded_and_dictated_text_is_never_read(store: TranscriptStore) -> None:
    kept = _save(store, "The regatta is in June.")
    private = _save(store, "The regatta is in July.", private=True)
    gone = _save(store, "The regatta is in May.")
    store.set_status(gone, "cancelled")
    store.save(
        mode="dictation",
        text="The regatta is in April.",
        raw_text="The regatta is in April.",
        audio_path=None,
        note_path=None,
        metadata={},
    )
    assert [meeting_id for meeting_id, _, _ in store.askable_texts()] == [kept]
    assert [row["id"] for row in store.askable([private, kept, gone, 999])] == [kept]
    assert store.askable([]) == []
    assert _found(store, "When is the regatta?") == [kept]


def test_a_title_or_a_name_finds_a_meeting(store: TranscriptStore) -> None:
    titled = _save(store, "We went through the numbers.", title="Regatta planning")
    assert _found(store, "What about the numbers for the regatta?")[0] == titled
    named = _save(
        store,
        "Nine thousand, not more.",
        segments=[{**_said(0, 3, "Nine thousand, not more."), "voice": "them-1"}],
        voices={"them-1": {"name": "Ingrid"}},
    )
    assert _found(store, "What did Ingrid say?")[0] == named


# The order


def _passage(meeting: int, *texts: str) -> Passage:
    return Passage(meeting, 0, tuple(Line(text) for text in texts))


def _ranked(question: str, *cut: Passage) -> list[Passage]:
    return retrieval.Lexical().rank(retrieval.parse(question), list(cut))


def test_a_passage_with_more_of_the_question_beats_one_that_repeats_a_word() -> None:
    ranked = _ranked(
        "the launch date",
        _passage(1, "the launch party and the launch video, a launch like no other"),
        _passage(2, "launch is set, the date is March 3"),
        _passage(3, "launch prep; launch checklist"),
        _passage(4, "lunch orders"),
    )
    assert ranked[0].meeting_id == 2 and 4 not in [p.meeting_id for p in ranked]
    assert ranked[0].share == 1.0 and ranked[-1].share < 1.0


def test_the_reply_is_the_line_offered_not_the_question_before_it() -> None:
    [passage] = _ranked(
        "How much is the regatta budget?",
        _passage(1, "Hello.", "What's the regatta budget?", "Nine thousand.", "Right, lunch."),
    )
    assert passage.lines[passage.best_line()].text == "Nine thousand."


def test_the_word_asked_beats_another_word_for_it() -> None:
    ranked = _ranked(
        "When do we ship?", _passage(1, "It goes live in May."), _passage(2, "We ship in May.")
    )
    assert [passage.meeting_id for passage in ranked] == [2, 1]


def test_two_orders_are_merged_by_place() -> None:
    a, b, c, d = (_passage(n, f"passage {n}") for n in range(4))
    # High in both beats first in one.
    assert retrieval.fuse([[a, b, c], [b, d]])[0] is b
    assert set(map(id, retrieval.fuse([[a, b], [c]]))) == {id(a), id(b), id(c)}
    assert retrieval.fuse([[], []]) == []


def test_a_ranking_by_meaning_adds_what_words_miss(store: TranscriptStore) -> None:
    boat = _save(store, "We sail at dawn. The regatta is on.")
    other = _save(store, "The wind is better on Sunday.")
    secret = _save(store, "The wind is a secret.", private=True)

    class ByMeaning:
        name = "meaning"

        def rank(self, query, cut):  # noqa: ANN001, ANN202
            return [p for p in cut if "wind" in p.text]

        def meetings(self) -> list[int]:
            return [other, secret]

    asked: list[str] = []
    found = ask.search(
        store, "When is the regatta race?", meaning=lambda q: asked.append(q) or ByMeaning()
    )
    assert {p.meeting_id for p in found.ranked} == {boat, other}  # what is private stays out
    assert found.searched == 3 and asked == ["When is the regatta race?"]
    # And when it can't be told, the words are searched as ever.
    found = ask.search(store, "When is the regatta race?", meaning=lambda _q: None)
    assert [p.meeting_id for p in found.ranked] == [boat]


# The invented test set (scripts/ask_eval)


def test_the_test_set_is_well_formed_and_the_search_still_does_well_on_its_own_half(
    tmp_path: Path, monkeypatch
) -> None:
    folder = Path(__file__).parent.parent / "scripts" / "ask_eval"
    monkeypatch.syspath_prepend(str(folder))
    for name in ("run", "testset"):
        sys.modules.pop(name, None)
    import run
    import testset

    names = ("dev", "heldout", "blind")
    sets = {name: testset.load(folder / f"{name}.txt") for name in names}
    assert sum(len(meetings) for meetings, _ in sets.values()) >= 25
    assert sum(len(questions) for _, questions in sets.values()) >= 60
    store = TranscriptStore(tmp_path / "history.sqlite3")
    meetings, questions = sets["dev"]
    ids = {meeting.key: run.save(store, meeting, edited=False) for meeting in meetings}
    said = {(m.key, second): text for m in meetings for second, _, text in m.lines}
    asked = [question for question in questions if question.answers]
    good = 0
    for question in asked:
        wanted = [(ids[key], said[key, second]) for key, second in question.answers]
        ranked = ask.search(store, question.text).ranked
        good += any(run.answers(passage, wanted) for passage in ranked[:5])
    assert good / len(asked) >= 0.9
