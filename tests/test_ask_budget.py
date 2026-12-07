"""Ask's request fits the model's window whole: the instructions, every meeting's header and tags,
the question twice, and room for the answer."""

from __future__ import annotations

from pathlib import Path

import pytest
from test_ask import FakeProvider, _asking, _meeting

from talkies import ask

REPLY_ROOM = ask.REPLY_ROOM


def _sent(provider: FakeProvider) -> int:
    """The request as the longest-joining provider sends it (Codex: one text, a blank line
    between the instructions and the prompt)."""

    [(system, prompt)] = provider.calls
    return len(f"{system}\n\n{prompt}")


def test_many_short_matches_fit_a_small_window(tmp_path: Path, monkeypatch) -> None:
    provider = FakeProvider("The rollout went fine [M1].", cloud=False)
    assert provider.window_chars == 24_000
    instance = _asking(tmp_path, monkeypatch, provider)
    for number in range(100):
        said = f"Quick sync {number}: the rollout is on track, said the team, with the usual "
        _meeting(instance, said + "caveats about the vendor, the budget and the dates. " * 3)
    answer = instance.handle({"command": "ask_meetings", "question": "How did the rollout go?"})
    assert answer["ok"], answer
    assert _sent(provider) <= provider.window_chars - REPLY_ROOM
    # As many as fit, the newest first among equals; at least a good share of them.
    assert 20 <= len(answer["sources"]) < 100


@pytest.mark.parametrize("window", [24_000, 9_000, 150_000])
def test_a_few_long_meetings_fit_and_send_their_best_passage(
    tmp_path: Path, monkeypatch, window: int
) -> None:
    provider = FakeProvider("March [M2].", cloud=window > 24_000)
    provider.window_chars = window
    instance = _asking(tmp_path, monkeypatch, provider)
    for number in range(3):
        lines = [f"Line {i}: the budget is fine, we said, at length here." for i in range(600)]
        if number == 1:
            lines[420] = "Line 420: the launch date is 3 March, the budget too."
        _meeting(instance, "\n".join(lines), days_ago=3 - number)
    answer = instance.handle({"command": "ask_meetings", "question": "launch budget"})
    assert answer["ok"], answer
    sent = _sent(provider)
    assert sent <= window - REPLY_ROOM
    assert "the launch date is 3 March" in provider.calls[0][1]
    # A large window still sends no more than the most Ask ever sends.
    assert sent <= ask.MAX_EXCERPT_CHARS + 6_000


def test_a_long_question_with_a_tiny_window_still_fits(tmp_path: Path, monkeypatch) -> None:
    provider = FakeProvider("Yes [M1].", cloud=False)
    provider.window_chars = 5_000
    instance = _asking(tmp_path, monkeypatch, provider)
    _meeting(instance, "\n".join(f"The rollout of phase {i} is on track." for i in range(200)))
    question = "Is the rollout " + "really, truly " * 30 + "on track?"
    answer = instance.handle({"command": "ask_meetings", "question": question[:500]})
    assert answer["ok"], answer
    assert _sent(provider) <= provider.window_chars - REPLY_ROOM


def test_a_window_too_small_for_any_passage_says_so(tmp_path: Path, monkeypatch) -> None:
    provider = FakeProvider("Yes [M1].", cloud=False)
    provider.window_chars = 2_500
    instance = _asking(tmp_path, monkeypatch, provider)
    _meeting(instance, "The rollout is on track.")
    refused = instance.handle({"command": "ask_meetings", "question": "rollout"})
    assert refused["ok"] is False and "too small" in refused["error"]
    assert provider.calls == []


def test_a_request_that_fits_exactly_is_sent(tmp_path: Path, monkeypatch) -> None:
    # Ten meetings found, one passage ranked: its meeting is M1, and is charged as M1.
    provider = FakeProvider("Yes [M1].", cloud=False)
    instance = _asking(tmp_path, monkeypatch, provider)
    for number in range(9):
        _meeting(instance, f"The prerollout checklist, part {number}.", days_ago=number + 1)
    meeting = _meeting(instance, "The rollout is on track.")
    rows = {meeting: instance.store.get(meeting)}
    passage = ask.Passage(meeting, "The rollout is on track.", 0)
    prompt, _refs = ask.request("rollout", [passage], rows)
    provider.window_chars = len(ask.SYSTEM_PROMPT) + len(prompt) + ask.JOIN_ROOM + REPLY_ROOM
    answer = instance.handle({"command": "ask_meetings", "question": "rollout"})
    assert answer["ok"], answer
    assert [source["id"] for source in answer["sources"]] == [meeting]
    provider.window_chars -= 1
    provider.calls.clear()
    refused = instance.handle({"command": "ask_meetings", "question": "rollout"})
    assert refused["ok"] is False and provider.calls == []
