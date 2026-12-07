"""Ask about your meetings: retrieval, the prompt, citations, and the service command."""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path

from test_service import service

from talkies import ask
from talkies.daemon import TalkiesService


class FakeProvider:
    """The model that writes up notes, answering at once and keeping what it was sent."""

    def __init__(self, reply: str = "It moved to March [M1, M2].", *, cloud: bool = True) -> None:
        self.reply = reply
        self.cloud = cloud
        self.id = "claude-cli" if cloud else "local"
        self.name = "Claude" if cloud else "llama3.2"
        self.company = "Anthropic" if cloud else ""
        self.window_chars = 150_000 if cloud else 24_000
        self.calls: list[tuple[str, str]] = []
        self.on_start = None  # while a CLI starts, before the prompt goes to it

    def complete(self, system: str, prompt: str, *, timeout: float, gate=None) -> str:
        if self.on_start:
            self.on_start()
        release = gate(lambda: None) if gate else None
        try:
            self.calls.append((system, prompt))
        finally:
            if release:
                release()
        return self.reply

    def describe(self) -> dict[str, object]:
        return {"provider": self.id, "model": self.name, "cloud": self.cloud}


def _meeting(instance: TalkiesService, text: str, *, days_ago: int = 0, **metadata: object) -> int:
    return instance.store.save(
        mode="meeting",
        text=text,
        raw_text=text,
        audio_path=None,
        note_path=None,
        metadata=metadata,
        app_name="Zoom",
        created_at=datetime.now().astimezone() - timedelta(days=days_ago),
    )


def _asking(tmp_path: Path, monkeypatch, provider: FakeProvider | None) -> TalkiesService:
    instance = service(tmp_path, monkeypatch)
    monkeypatch.setattr(TalkiesService, "_notes_provider", lambda self: provider)
    return instance


# Retrieval


def test_the_question_is_searched_by_its_distinctive_words() -> None:
    terms = ask.question_terms("What did we decide about the launch date, and Priya's Q3 plan?")
    assert terms == ["decid", "launch", "date", "priya", "q3", "plan"]
    assert ask.question_terms("What did we talk about in the meeting?") == []


def test_a_transcript_is_cut_into_passages_between_lines() -> None:
    lines = [f"[00:{i:02d}] You: line number {i} " + "x" * 80 for i in range(40)]
    chunks = ask.chunk_text("\n".join(lines))
    assert len(chunks) > 1 and all(len(chunk) <= ask.CHUNK_CHARS for chunk in chunks)
    # Every line is whole, in one passage, in order.
    assert "\n".join(chunks).splitlines() == lines
    # A transcript with no line breaks is cut between sentences.
    long = " ".join(f"Sentence {i} is here." for i in range(300))
    pieces = ask.chunk_text(long)
    assert all(len(piece) <= ask.CHUNK_CHARS and piece.endswith(".") for piece in pieces)


def test_a_rare_word_outranks_a_common_one() -> None:
    passages = [
        ask.Passage(1, "the launch party and the launch video", 0),
        ask.Passage(2, "launch is set, the date is March 3", 0),
        ask.Passage(3, "launch prep; launch checklist", 0),
        ask.Passage(4, "lunch orders", 0),
    ]
    ranked = ask.rank_passages(passages, ["launch", "date"])
    # "date" is in one passage, "launch" in three: the one with the date comes first.
    assert [p.meeting_id for p in ranked][0] == 2
    assert 4 not in [p.meeting_id for p in ranked]  # holds neither word


def test_the_best_passages_that_fit_are_chosen_with_their_meetings_notes() -> None:
    passages = [
        ask.Passage(1, "a" * 900, 0),
        ask.Passage(2, "b" * 900, 0),
        ask.Passage(3, "c" * 50, 0),
    ]
    for score, passage in zip((3.0, 2.0, 1.0), passages, strict=True):
        passage.score = score
    notes = {1: ask.Passage(1, "notes of one", -1), 3: ask.Passage(3, "n" * 500, -1)}
    chosen = ask.choose(passages, notes, budget=1000)
    # The second passage doesn't fit beside the first; the third and the first's notes do.
    assert [(p.meeting_id, p.position) for p in chosen] == [(1, 0), (3, 0), (1, -1)]


def test_citations_are_mapped_to_the_meetings_given() -> None:
    text, cited = ask.cite("Moved twice [M2, M1]; see also [M9] and [M3;M2].", {"M1": 7, "M2": 9})
    assert text == "Moved twice [M2] [M1]; see also [M9] and [M3] [M2]."
    assert cited == ["M2", "M1"]  # M3 and M9 name no meeting it was given


# The service


def test_an_answer_cites_meetings_and_the_prompt_holds_only_the_chosen_excerpts(
    tmp_path: Path, monkeypatch
) -> None:
    provider = FakeProvider("Launch moved from 3 March [M1] to 17 March [M2].")
    instance = _asking(tmp_path, monkeypatch, provider)
    first = _meeting(instance, "We agreed the launch date is 3 March.", days_ago=9)
    second = _meeting(
        instance,
        "Budget review.\nThe launch date slips to 17 March because of the audit.",
        days_ago=2,
        summary="**Decisions**\n- Launch on 17 March",
    )
    unrelated = _meeting(instance, "Hiring plan for the design team.", days_ago=1)
    secret = _meeting(instance, "Secret: the launch date is the board's call.", private=True)

    answer = instance.handle({"command": "ask_meetings", "question": "When is the launch date?"})
    assert answer["ok"] and answer["answer"] == provider.reply
    assert [(s["ref"], s["id"], s["cited"]) for s in answer["sources"]] == [
        ("M1", first, True),
        ("M2", second, True),
    ]
    assert answer["cited"] == ["M1", "M2"]
    assert answer["consent"] == (
        "Excerpts from the matching meetings are sent to Anthropic (Claude) when you ask."
    )
    [(system, prompt)] = provider.calls
    assert "only what the excerpts say" in system
    assert "Question: When is the launch date?" in prompt
    assert '<meeting ref="M1" name="Zoom call on' in prompt
    assert "3 March" in prompt and "17 March because of the audit" in prompt
    assert "- Launch on 17 March" in prompt  # the meeting's written notes
    assert prompt.index('ref="M1"') < prompt.index('ref="M2"')  # oldest first
    assert "Hiring plan" not in prompt and "Secret" not in prompt
    assert unrelated not in {s["id"] for s in answer["sources"]}
    assert secret not in {s["id"] for s in answer["sources"]}


def test_a_private_meeting_is_never_searched_whoever_answers(tmp_path: Path, monkeypatch) -> None:
    for cloud in (True, False):
        provider = FakeProvider(cloud=cloud)
        instance = _asking(tmp_path / str(cloud), monkeypatch, provider)
        _meeting(instance, "The acquisition price is 40 million.", private=True)
        answer = instance.handle({"command": "ask_meetings", "question": "acquisition price?"})
        assert answer["ok"] and answer["no_match"] and answer["answer"] is None
        assert answer["message"].startswith("No past meeting mentions acquisition or price")
        assert provider.calls == []


def test_a_meeting_made_private_while_searched_is_not_sent(tmp_path: Path, monkeypatch) -> None:
    provider = FakeProvider()
    instance = _asking(tmp_path, monkeypatch, provider)
    meeting = _meeting(instance, "The launch date is 3 March.")
    searched = instance.store.search

    def search_then_private(**options):
        rows = searched(**options)
        instance.store.update_metadata(meeting, {"private": True})
        return rows

    monkeypatch.setattr(instance.store, "search", search_then_private)
    refused = instance.handle({"command": "ask_meetings", "question": "launch date"})
    assert refused["ok"] is False and "ask again" in refused["error"]
    assert provider.calls == []


def test_a_meeting_made_private_as_the_cli_starts_is_not_sent(tmp_path: Path, monkeypatch) -> None:
    provider = FakeProvider()
    instance = _asking(tmp_path, monkeypatch, provider)
    meeting = _meeting(instance, "The launch date is 3 March.")
    provider.on_start = lambda: instance.handle(
        {"command": "set_private", "transcript_id": meeting}
    )
    refused = instance.handle({"command": "ask_meetings", "question": "launch date"})
    assert refused["ok"] is False and provider.calls == []


def test_no_match_says_so_without_asking_the_model(tmp_path: Path, monkeypatch) -> None:
    provider = FakeProvider()
    instance = _asking(tmp_path, monkeypatch, provider)
    _meeting(instance, "We talked about the roadmap.")
    # "lunch" is in no meeting ("what" and "about" are not searched for).
    answer = instance.handle({"command": "ask_meetings", "question": "What about lunch?"})
    assert answer["no_match"] and answer["sources"] == [] and provider.calls == []
    assert answer["message"] == (
        "No past meeting mentions lunch. Try words someone would have said in it."
    )


def test_preview_names_the_meetings_and_sends_nothing(tmp_path: Path, monkeypatch) -> None:
    provider = FakeProvider()
    instance = _asking(tmp_path, monkeypatch, provider)
    meeting = _meeting(instance, "The launch date is 3 March.")
    found = instance.handle({"command": "ask_meetings", "question": "launch date", "preview": True})
    assert found["ok"] and found["preview"] and found["answer"] is None
    assert [s["id"] for s in found["sources"]] == [meeting] and found["searched"] == 1
    assert found["model"]["model"] == "Claude" and "Anthropic" in found["consent"]
    assert provider.calls == []


def test_without_a_model_it_says_what_to_start(tmp_path: Path, monkeypatch) -> None:
    instance = _asking(tmp_path, monkeypatch, None)
    _meeting(instance, "The launch date is 3 March.")
    refused = instance.handle({"command": "ask_meetings", "question": "launch date"})
    assert refused["ok"] is False
    assert refused["error"].startswith("No local model is running. Start Ollama or LM Studio")
    for question, error in (("  ", "Type a question"), ("what did we say?", "Ask with a word")):
        refused = instance.handle({"command": "ask_meetings", "question": question})
        assert refused["error"].startswith(error)


def test_a_local_model_gets_only_what_fits_its_window(tmp_path: Path, monkeypatch) -> None:
    provider = FakeProvider("Nothing in these meetings says.", cloud=False)
    provider.window_chars = ask.PROMPT_ROOM + 3_200
    instance = _asking(tmp_path, monkeypatch, provider)
    lines = [f"Line {i}: the budget is fine, we said, at some length here." for i in range(400)]
    lines[350] = "Line 350: the launch date is 3 March, the budget too."
    _meeting(instance, "\n".join(lines))
    answer = instance.handle({"command": "ask_meetings", "question": "launch budget"})
    [(_, prompt)] = provider.calls
    assert "launch date is 3 March" in prompt
    excerpts = prompt.split("<excerpt>")[1:]
    assert sum(len(e.split("</excerpt>")[0]) for e in excerpts) <= 3_200
    assert answer["consent"] == "" and answer["cited"] == []
    assert answer["sources"][0]["cited"] is False


def test_the_transcript_is_read_with_who_said_it(tmp_path: Path, monkeypatch) -> None:
    provider = FakeProvider()
    instance = _asking(tmp_path, monkeypatch, provider)
    segments = [
        {"start": 0.0, "end": 4.0, "text": "When do we launch?", "speaker": "you"},
        {"start": 65.0, "end": 70.0, "text": "Launch is the 3rd.", "speaker": "them"},
    ]
    _meeting(instance, "When do we launch? Launch is the 3rd.", segments=segments)
    instance.handle({"command": "ask_meetings", "question": "launch"})
    prompt = provider.calls[0][1]
    assert "[00:00] You: When do we launch?" in prompt
    assert "[01:05] Them: Launch is the 3rd." in prompt
    assert json.loads(instance.store.search(limit=1)[0]["metadata_json"])["segments"]
