"""Ask about your meetings: retrieval, the prompt, citations, and the service command."""

from __future__ import annotations

import json
import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from test_service import service

from talkies import ask, outbound
from talkies.daemon import TalkiesService
from talkies.passages import Line, Passage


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
        self.gates: list[object] = []
        self.on_start = None  # while a CLI starts, before the prompt goes to it

    def complete(self, system: str, prompt: str, *, timeout: float, gate=None) -> str:
        if self.on_start:
            self.on_start()
        self.gates.append(gate)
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


# The request


SAID = [
    {"start": 0.0, "end": 4.0, "text": "When does the new site go live, then?", "speaker": "you"},
    {
        "start": 65.0,
        "end": 71.0,
        "text": "The launch is on the third of March, if the audit is done by then.",
        "speaker": "them",
        "voice": "them-1",
    },
    {
        "start": 3723.0,
        "end": 3729.0,
        "text": "And the launch budget is nine thousand, which nobody has signed off yet.",
        "speaker": "you",
    },
]
VOICES = {"them-1": {"name": "Priya"}}


def _request(*passages: Passage) -> ask.Request:
    rows = {
        p.meeting_id: {
            "id": p.meeting_id,
            "created_at": f"2026-11-{p.meeting_id:02d}T10:00:00+00:00",
            "app_name": "Zoom",
            "metadata_json": json.dumps({"title": f"Weekly {p.meeting_id}"}),
        }
        for p in passages
    }
    request = ask.Request("When do we launch?", rows)
    for passage in passages:
        assert request.add(passage, limit=100_000)
    return request


def _lines(*texts: str, start: float | None = 0.0) -> tuple[Line, ...]:
    return tuple(
        Line(text, "said", start + 60 * i, start + 60 * i + 5, "Priya")
        if start is not None
        else Line(text, "text")
        for i, text in enumerate(texts)
    )


def test_lines_are_numbered_in_the_order_they_were_said_oldest_meeting_first() -> None:
    later = Passage(9, 4, _lines("Launch is on the tenth.", "Sorry, the eleventh."))
    earlier = Passage(2, 0, _lines("Launch is on the third."))
    request = _request(later, earlier)
    assert list(request.meetings().items()) == [("M1", 2), ("M2", 9)]
    assert [(ref, meeting) for ref, (meeting, _) in request.lines().items()] == [
        ("L1", 2),
        ("L2", 9),
        ("L3", 9),
    ]
    prompt = request.prompt()
    assert '<meeting ref="M1" name="Weekly 2, Zoom call on Monday 2 November 2026' in prompt
    assert "L1 [00:00] Priya: Launch is on the third." in prompt
    assert "L3 [01:00] Priya: Sorry, the eleventh." in prompt


def test_passages_that_overlap_are_sent_once_and_a_gap_is_shown() -> None:
    said = _lines("one thing", "another thing", "a third thing", "a fourth", "a fifth")
    request = _request(Passage(1, 0, said[:2]), Passage(1, 1, said[1:3]), Passage(1, 4, said[4:]))
    prompt = request.prompt()
    assert prompt.count("another thing") == 1 and "a fourth" not in prompt
    assert prompt.count("<excerpt>") == prompt.count("</excerpt>") == 2
    assert "a third thing\n</excerpt>\n<excerpt>\nL4" in prompt


def test_a_passage_that_does_not_fit_leaves_the_request_as_it_was() -> None:
    request = _request(Passage(1, 0, _lines("Launch is on the third.")))
    before = request.prompt()
    for other in (Passage(1, 1, _lines("x" * 300)), Passage(2, 0, _lines("x" * 300))):
        request.rows[2] = request.rows[1]
        assert not request.add(other, limit=len(before) + 100)
        assert request.prompt() == before


def test_a_title_cannot_close_the_tag_it_is_in() -> None:
    request = _request(Passage(1, 0, _lines("Hello there.")))
    request.rows[1]["metadata_json"] = json.dumps({"title": 'The "big"\n one'})
    assert "name=\"The 'big' one, Zoom call on" in request.prompt()


# Citations


def _two_meetings() -> ask.Request:
    return _request(
        Passage(1, 0, _lines("Launch is on the third.", "The budget is nine thousand.")),
        Passage(2, 0, _lines("Launch moved to the tenth.", start=763.0)),
    )


def test_citations_are_checked_against_the_lines_sent() -> None:
    checked = ask.cite("It moved to the tenth [L3], from the third [L1, L9].", _two_meetings())
    assert checked.text == "It moved to the tenth [L3], from the third [L1]."
    assert checked.cited == ["L3", "L1"] and checked.invented == ["L9"]


def test_every_way_a_model_writes_a_citation_is_read() -> None:
    request = _two_meetings()
    for written, cited in (
        ("[L1, L2]", ["L1", "L2"]),
        ("[L1; L3]", ["L1", "L3"]),
        ("[L1] [L2]", ["L1", "L2"]),
        ("[L1-L3]", ["L1", "L2", "L3"]),
        ("[L1-3]", ["L1", "L2", "L3"]),
        ("[l2]", ["L2"]),
        ("[L1 and L3]", ["L1", "L3"]),
        ("(L2)", ["L2"]),
        ("【L2】", ["L2"]),
        ("[12:43]", ["L3"]),  # by its time, which only one line has
        ("[M2]", ["M2"]),  # a meeting, not a line in it
    ):
        checked = ask.cite(f"The launch moved again {written}.", request)
        assert checked.cited == cited, written
        assert checked.invented == [], written
        assert checked.text.endswith("".join(f"[{ref}] " for ref in cited).strip() + "."), written


def test_a_reference_it_was_not_given_is_taken_out_and_the_point_marked() -> None:
    reply = (
        "Two things were agreed:\n"
        "- The launch is on the tenth [L3].\n"
        "- Priya signs the contract on Friday [L40] [M7].\n"
        "- The lines don't say who pays for it."
    )
    checked = ask.cite(reply, _two_meetings())
    assert checked.text.splitlines() == [
        "Two things were agreed:",
        "- The launch is on the tenth [L3].",
        "- Priya signs the contract on Friday. [no source]",
        "- The lines don't say who pays for it.",
    ]
    assert checked.cited == ["L3"] and checked.invented == ["L40", "M7"]


def test_ordinary_brackets_and_times_are_left_alone() -> None:
    reply = "They used [placeholder] and array[3] at [09:15], in Q3 (L shaped) [L1]."
    checked = ask.cite(reply, _two_meetings())
    assert checked.text == reply and checked.cited == ["L1"] and checked.invented == []


def test_an_answer_with_no_citation_at_all_is_not_marked_line_by_line() -> None:
    # The window says it of the whole answer instead.
    checked = ask.cite("The launch is on the tenth, I believe.", _two_meetings())
    assert checked.text == "The launch is on the tenth, I believe."
    assert checked.cited == [] and checked.invented == []


# The service


def test_an_answer_cites_lines_and_the_prompt_holds_only_the_chosen_excerpts(
    tmp_path: Path, monkeypatch
) -> None:
    provider = FakeProvider("Launch moved from 3 March [L1] to 17 March [L3].")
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
    assert answer["cited"] == ["M1", "M2"] and answer["supported"] is True
    assert [(c["ref"], c["meeting"], c["id"], c["quote"]) for c in answer["citations"]] == [
        ("L1", "M1", first, "We agreed the launch date is 3 March."),
        ("L3", "M2", second, "The launch date slips to 17 March because of the audit."),
    ]
    assert answer["consent"] == (
        "Excerpts from the matching meetings, with their titles and dates, are sent to "
        "Anthropic (Claude) when you ask."
    )
    [(system, prompt)] = provider.calls
    assert "only what the lines say" in system
    assert "Question: When is the launch date?" in prompt
    assert '<meeting ref="M1" name="Zoom call on' in prompt
    assert "3 March" in prompt and "17 March because of the audit" in prompt
    assert "- Launch on 17 March" in prompt  # the meeting's written notes
    assert prompt.index('ref="M1"') < prompt.index('ref="M2"')  # oldest first
    assert "Hiring plan" not in prompt and "Secret" not in prompt
    assert unrelated not in {s["id"] for s in answer["sources"]}
    assert secret not in {s["id"] for s in answer["sources"]}


@pytest.mark.parametrize(
    "metadata",
    [
        {"title": "Weekly \ud83d"},
        {"segments": SAID, "voices": {"them-1": {"name": "Priya \ud83d"}}},
        {"notes": "- the launch date \ud83d"},
    ],
    ids=["title", "name", "notes"],
)
def test_half_an_emoji_in_a_meeting_stops_no_question(tmp_path, monkeypatch, metadata) -> None:
    provider = FakeProvider("On 3 March [L1].")
    instance = _asking(tmp_path, monkeypatch, provider)
    item = _meeting(instance, "The launch is on the third of March.", **metadata)
    [(_, _, original)] = instance.store.askable_texts(originals=True)
    assert original == "The launch is on the third of March."
    for question in ("When is the launch?", "When is the launch \ud83d?"):
        answer = instance.handle({"command": "ask_meetings", "question": question})
        assert answer["ok"] and [source["id"] for source in answer["sources"]] == [item]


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
    searched = ask.search

    def search_then_private(*args, **options):
        found = searched(*args, **options)
        instance.store.update_metadata(meeting, {"private": True})
        return found

    monkeypatch.setattr(ask, "search", search_then_private)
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


@pytest.mark.parametrize("cloud", [True, False])
def test_redaction_as_the_model_starts_prevents_stale_sends_and_answers(
    tmp_path: Path, monkeypatch, cloud: bool
) -> None:
    from test_redaction import apply, preview

    provider = FakeProvider(cloud=cloud)
    instance = _asking(tmp_path, monkeypatch, provider)
    meeting = _meeting(instance, "The launch date is 3 March.")
    shown = preview(instance, meeting, "3 March")
    provider.on_start = lambda: apply(instance, meeting, shown, "3 March")
    refused = instance.handle({"command": "ask_meetings", "question": "launch date"})
    assert refused["ok"] is False and refused["error"] == ask.CHANGED
    if cloud:
        assert not provider.calls
    provider.on_start = None
    assert instance.ask_meetings("launch date")["ok"]
    assert "3 March" not in provider.calls[-1][1]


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
    provider.window_chars = ask.REPLY_ROOM + 4_200
    instance = _asking(tmp_path, monkeypatch, provider)
    lines = [f"Line {i}: the budget is fine, we said, at some length here." for i in range(400)]
    lines[350] = "Line 350: the launch date is 3 March, the budget too."
    _meeting(instance, "\n".join(lines))
    answer = instance.handle({"command": "ask_meetings", "question": "launch budget"})
    [(_, prompt)] = provider.calls
    assert "launch date is 3 March" in prompt
    assert len(ask.SYSTEM_PROMPT) + len(prompt) <= 4_200  # the answer has the rest
    assert answer["consent"] == "" and answer["cited"] == []
    assert answer["sources"][0]["cited"] is False


def test_a_citation_is_the_line_with_who_said_it_and_when(tmp_path: Path, monkeypatch) -> None:
    provider = FakeProvider("On the third of March [L2]. The budget is nine thousand [L3].")
    instance = _asking(tmp_path, monkeypatch, provider)
    text = " ".join(segment["text"] for segment in SAID)
    meeting = _meeting(instance, text, segments=SAID, voices=VOICES, title="Site weekly")
    answer = instance.handle({"command": "ask_meetings", "question": "When is the launch?"})
    prompt = provider.calls[0][1]
    assert "L1 [00:00] You: When does the new site go live, then?" in prompt
    assert "L2 [01:05] Priya: The launch is on the third of March" in prompt
    assert answer["citations"] == [
        {
            "ref": "L2",
            "meeting": "M1",
            "id": meeting,
            "kind": "said",
            "start": 65.0,
            "end": 71.0,
            "time": "01:05",
            "speaker": "Priya",
            "quote": SAID[1]["text"],
        },
        {
            "ref": "L3",
            "meeting": "M1",
            "id": meeting,
            "kind": "said",
            "start": 3723.0,
            "end": 3729.0,
            "time": "1:02:03",
            "speaker": "You",
            "quote": SAID[2]["text"],
        },
    ]
    [source] = answer["sources"]
    assert source["title"] == "Site weekly" and source["audio"] is False
    assert SAID[1]["text"] in [line["quote"] for line in source["lines"]]


def test_a_corrected_transcript_is_quoted_without_a_time(tmp_path: Path, monkeypatch) -> None:
    # Its segments still say what was heard, not what the user made of it.
    provider = FakeProvider("On the fourth [L2].")
    instance = _asking(tmp_path, monkeypatch, provider)
    meeting = _meeting(instance, "Launch is on the third.", segments=SAID, voices=VOICES)
    instance.store.update_text(meeting, "Two things today.\nThe launch is on the fourth.")
    answer = instance.handle({"command": "ask_meetings", "question": "When is the launch?"})
    [citation] = answer["citations"]
    assert citation["quote"] == "The launch is on the fourth." and citation["kind"] == "text"
    assert citation["start"] is None and citation["time"] == "" and citation["speaker"] == ""
    assert "third of March" not in provider.calls[0][1]


def test_a_line_from_the_notes_is_said_to_be_one(tmp_path: Path, monkeypatch) -> None:
    provider = FakeProvider("On the tenth [L2].")
    instance = _asking(tmp_path, monkeypatch, provider)
    _meeting(instance, "We went through it all.", summary="The launch is on the tenth.")
    # Only what was said is searched for the meeting; its notes are read once it is found.
    _meeting(instance, "The launch, again.", summary="The launch is on the tenth.")
    answer = instance.handle({"command": "ask_meetings", "question": "When is the launch?"})
    assert answer["citations"][0]["kind"] == "notes"


def test_an_answer_that_cites_nothing_it_was_given_says_so(tmp_path: Path, monkeypatch) -> None:
    provider = FakeProvider("The launch is on 9 May [L77].")
    instance = _asking(tmp_path, monkeypatch, provider)
    _meeting(instance, "The launch date is 3 March.")
    answer = instance.handle({"command": "ask_meetings", "question": "When is the launch?"})
    assert answer["ok"] and answer["answer"] == "The launch is on 9 May."
    assert answer["supported"] is False and answer["invented"] == ["L77"]
    assert answer["citations"] == [] and answer["cited"] == []


def test_a_preview_without_a_model_still_shows_the_lines(tmp_path: Path, monkeypatch) -> None:
    instance = _asking(tmp_path, monkeypatch, None)
    _meeting(instance, "The launch date is 3 March.")
    found = instance.handle({"command": "ask_meetings", "question": "launch date", "preview": True})
    assert found["ok"] and found["model"] is None and found["consent"] == ""
    assert found["missing"].startswith("No local model is running.")
    assert found["sources"][0]["lines"][0]["quote"] == "The launch date is 3 March."


def test_a_question_with_little_in_common_with_what_was_found_is_loose(
    tmp_path: Path, monkeypatch
) -> None:
    instance = _asking(tmp_path, monkeypatch, FakeProvider())
    _meeting(instance, "The parking permits are renewed in June.")
    for question, loose in (
        ("When are the parking permits renewed?", False),
        ("Who booked the swimming pool parking for Saturday's regatta?", True),
    ):
        found = instance.handle({"command": "ask_meetings", "question": question, "preview": True})
        assert found["sources"] and found["loose"] is loose, question


def test_the_record_of_what_left_names_the_meetings_sent_and_no_others(
    tmp_path: Path, monkeypatch
) -> None:
    provider = FakeProvider("On the third [L1].")
    instance = _asking(tmp_path, monkeypatch, provider)
    sent = _meeting(instance, "The launch is on the third of March.")
    _meeting(instance, "We had lunch by the river.")
    _meeting(instance, "The launch is a secret.", private=True)
    assert instance.ask_meetings("When is the launch?", preview=True)["ok"]
    assert provider.gates == []
    assert instance.ask_meetings("When is the launch?")["ok"]
    (gate,) = provider.gates
    trip = outbound.to_company(gate, provider.calls[0][1], who="Anthropic", via="Claude Code")
    assert (trip.kind, trip.why) == (outbound.SENT, "ask")
    assert [number for number, _made in trip.items] == [sent]
    assert trip.words == outbound.words(provider.calls[0][1])
    # A model on this computer: nothing leaves, so there is no gate and nothing to record.
    provider.cloud = False
    assert instance.ask_meetings("When is the launch?")["ok"]
    assert provider.gates[1] is None


def test_a_dictation_is_pasted_and_kept_while_a_question_is_searched(
    tmp_path: Path, monkeypatch
) -> None:
    # A query left open while the meetings are looked in keeps every save waiting, then fails it.
    instance = _asking(tmp_path, monkeypatch, FakeProvider())
    for days in range(45):
        _meeting(instance, "The launch is on Monday. " * 400, days_ago=days)
    looking = instance.store.askable_texts()
    newest = next(looking)[0]
    instance.handle({"command": "start", "mode": "dictation"})
    assert instance.handle({"command": "stop"})["ok"]
    assert instance.injector.value == "hello\nworld"
    assert len(instance.store.search(mode="dictation")) == 1
    assert [newest, *(found[0] for found in looking)] == list(range(1, 46))  # newest first


def test_a_list_of_citations_left_open_does_not_hold_talkies_up() -> None:
    commas = ", ".join(f"L{100 + n}" for n in range(40))
    spaces = " ".join(f"L {100 + n}" for n in range(40))
    replies = [f"It moved [{refs}{end}" for refs in (commas, spaces) for end in ("", ", notes]")]
    # In a process of its own, as a pattern that runs away can't be stopped from inside, and
    # limited in the processor time it may use: a busy computer doesn't change that.
    code = (
        "import resource, sys\n"
        "from talkies import ask\n"
        "resource.setrlimit(resource.RLIMIT_CPU, (15, 15))\n"
        "for reply in sys.argv[1:]:\n"
        "    assert ask._CITATION.sub('', reply) == reply\n"
    )
    subprocess.run([sys.executable, "-c", code, *replies], check=True)


@pytest.mark.parametrize("cloud", [True, False])
def test_a_private_meeting_sqlite_cannot_read_stays_private(
    tmp_path: Path, monkeypatch, cloud: bool
) -> None:
    provider = FakeProvider(cloud=cloud)
    instance = _asking(tmp_path, monkeypatch, provider)
    # NaN is JSON to Python and not to SQLite, which then can't see that it is private.
    _meeting(instance, "The launch is a secret.", private=True, level=float("nan"))
    for preview in (True, False):
        answer = instance.handle(
            {"command": "ask_meetings", "question": "When is the launch?", "preview": preview}
        )
        assert answer["no_match"] and "secret" not in json.dumps(answer)
    assert provider.calls == []


def test_a_meeting_corrected_while_it_was_searched_is_not_sent(tmp_path: Path, monkeypatch) -> None:
    provider = FakeProvider()
    instance = _asking(tmp_path, monkeypatch, provider)
    meeting = _meeting(instance, "The launch is on the third.")
    fit = ask.fit

    def corrected(*given):  # noqa: ANN002, ANN202
        instance.store.update_text(meeting, "The launch is on the fourth.")
        return fit(*given)

    monkeypatch.setattr(ask, "fit", corrected)
    answer = instance.handle({"command": "ask_meetings", "question": "When is the launch?"})
    assert answer["ok"] is False and answer["error"] == ask.CHANGED
    assert provider.calls == []
