"""Ask about your meetings with a folder chosen: only that folder's lines are searched, sent and
cited."""

from datetime import datetime, timedelta
from pathlib import Path

import numpy as np
import pytest
from test_ask import FakeProvider, _asking, _meeting

from talkies import ask, meaning, own_todos
from talkies.daemon import TalkiesService


def _clients(instance: TalkiesService) -> tuple[int, int, int, int]:
    """A folder for each of two clients, with a meeting where the same was decided otherwise."""

    atlas = int(instance.store.create_folder("Atlas")["id"])
    hiring = int(instance.store.create_folder("Hiring")["id"])
    ours = _meeting(instance, "We decided that single sign-on waits until March.", days_ago=1)
    theirs = _meeting(instance, "We decided that single sign-on ships in Hiring first.")
    _meeting(instance, "Single sign-on, in a meeting that is in no folder.")
    instance.store.move_to_folder([ours], atlas)
    instance.store.move_to_folder([theirs], hiring)
    return atlas, hiring, ours, theirs


def _ask(instance: TalkiesService, question: str, folder: object, **more: object) -> dict:
    return instance.handle(
        {"command": "ask_meetings", "question": question, "folder": folder, **more}
    )


def test_only_the_folder_chosen_is_searched_sent_and_cited(tmp_path: Path, monkeypatch) -> None:
    provider = FakeProvider("It waits until March [L1].")
    instance = _asking(tmp_path, monkeypatch, provider)
    atlas, hiring, ours, theirs = _clients(instance)
    question = "What did we decide about single sign-on?"
    found = _ask(instance, question, atlas, preview=True)
    assert [one["id"] for one in found["sources"]] == [ours] and found["searched"] == 1
    assert found["folder"] == "Atlas"
    answer = _ask(instance, question, atlas)
    assert [one["id"] for one in answer["citations"]] == [ours]
    ((_system, prompt),) = provider.calls
    assert "waits until March" in prompt
    assert "Hiring" not in prompt and "in no folder" not in prompt
    assert [one["id"] for one in _ask(instance, question, hiring)["sources"]] == [theirs]
    # Without one, all of them, as before.
    everywhere = _ask(instance, question, None, preview=True)
    assert len(everywhere["sources"]) == 3 and "folder" not in everywhere


def test_a_folder_without_the_words_says_which_it_looked_in(tmp_path: Path, monkeypatch) -> None:
    provider = FakeProvider()
    instance = _asking(tmp_path, monkeypatch, provider)
    atlas, *_ = _clients(instance)
    _meeting(instance, "The salary is settled.")
    answer = _ask(instance, "What about the salary?", atlas)
    assert answer["no_match"] and provider.calls == []
    assert answer["message"].startswith("No meeting in Atlas mentions salary.")


def test_a_folder_deleted_since_is_not_everything(tmp_path: Path, monkeypatch) -> None:
    provider = FakeProvider()
    instance = _asking(tmp_path, monkeypatch, provider)
    atlas, *_ = _clients(instance)
    instance.store.delete_folder(atlas)
    for folder in (atlas, 99, "Atlas", "x"):
        refused = _ask(instance, "single sign-on", folder)
        assert refused["ok"] is False, folder
    assert provider.calls == []


def test_a_meeting_moved_out_while_searched_is_not_sent(tmp_path: Path, monkeypatch) -> None:
    provider = FakeProvider()
    instance = _asking(tmp_path, monkeypatch, provider)
    atlas, hiring, ours, _theirs = _clients(instance)
    searched = ask.search

    def search_then_move(*args, **options):
        found = searched(*args, **options)
        instance.store.move_to_folder([ours], hiring)
        return found

    monkeypatch.setattr(ask, "search", search_then_move)
    refused = _ask(instance, "single sign-on", atlas)
    assert refused["ok"] is False and "ask again" in refused["error"] and provider.calls == []


def test_your_own_todos_are_the_folders_too(tmp_path: Path, monkeypatch) -> None:
    instance = _asking(tmp_path, monkeypatch, None)
    atlas, hiring, ours, theirs = _clients(instance)
    for meeting, what in ((ours, "Send the audit"), (theirs, "Send the offer")):
        instance.store.update_metadata(meeting, {"summary": f"## Action items\n- [ ] You: {what}"})
    own_todos.add(instance, {"text": "Buy a chair"})
    own_todos.add(instance, {"text": "Call the auditor", "meeting_id": ours})
    answer = _ask(instance, "What do I have to do?", atlas)["answer"]
    assert "Send the audit" in answer and "Call the auditor" in answer
    assert "offer" not in answer and "chair" not in answer


def test_by_meaning_only_the_folder_counts(tmp_path: Path, monkeypatch) -> None:
    asked = []
    instance = _asking(tmp_path, monkeypatch, FakeProvider())
    atlas, _hiring, ours, theirs = _clients(instance)

    def near(question: str, among: object = None) -> meaning.Near:
        asked.append(among)
        return meaning.Near({})

    monkeypatch.setattr(instance.meaning, "near", near)
    _ask(instance, "single sign-on", atlas, preview=True)
    _ask(instance, "single sign-on", None, preview=True)
    assert asked == [[ours], None]


@pytest.mark.parametrize("among", [None, [2]])
def test_the_closest_line_is_the_closest_of_those_asked(tmp_path: Path, monkeypatch, among) -> None:
    index = meaning.Meaning.__new__(meaning.Meaning)
    vectors = {1: [[1.0, 0.0]], 2: [[0.9, 0.1]]}

    class Store:
        def line_vectors(self, _model):
            return [(number, "key", number) for number in vectors]

        def forget_vectors(self, *_):
            return None

    index.store = Store()
    index.wanted = lambda: True
    monkeypatch.setattr(meaning.Meaning, "ready", lambda self, look: True)
    monkeypatch.setattr(meaning.Meaning, "_question", lambda self, question: [1.0, 0.0])
    monkeypatch.setattr(meaning, "_alike", lambda number, asked: np.array(vectors[number]) @ asked)
    near = index.near("anything", among=among)
    assert near.meetings() == ([1, 2] if among is None else [2])
    assert near.best == (1.0 if among is None else 0.9)


def test_an_old_meeting_in_the_folder_is_found_past_many_others(tmp_path, monkeypatch) -> None:
    instance = _asking(tmp_path, monkeypatch, FakeProvider())
    atlas = int(instance.store.create_folder("Atlas")["id"])
    ours = _meeting(instance, "The launch date moved to March.", days_ago=90)
    instance.store.move_to_folder([ours], atlas)
    for day in range(70):
        _meeting(instance, f"The launch date, the launch date, week {day}.", days_ago=day)
    found = _ask(instance, "launch date", atlas, preview=True)
    assert [one["id"] for one in found["sources"]] == [ours]
    assert datetime.now().astimezone() - timedelta(days=80) > datetime.fromisoformat(
        found["sources"][0]["created_at"]
    )
