"""A meeting's title must reach the list, rather than staying inside its notes."""

from types import SimpleNamespace

import pytest
from test_meeting_analysis import _meta, _start, _wait
from test_note_integrity import _local_writer, _note, _plain_meeting, _wait_for_write_up
from test_service import service

from talkies import notefile
from talkies.meeting_time import dated_title, meeting_start
from talkies.store import meeting_title
from talkies.writeup import meeting_name

NOTES = "## Summary\nThe team postponed the Atlas launch until Monday."
TITLE = "Atlas launch schedule"
WRITE_UP = f"# {TITLE}\n\n{NOTES}"


def test_backlog_and_post_call_title_reach_the_list_and_markdown(tmp_path, monkeypatch):
    s = service(tmp_path, monkeypatch)
    _local_writer(monkeypatch, WRITE_UP)
    first = _plain_meeting(s)
    _start(s)
    one = _wait(s)
    assert one["done"] == 1 and one["completed_id"] == first
    second = _plain_meeting(s)
    s._auto_analyze_meeting(second)
    two = _wait(s)
    assert two["done"] == 1 and two["completed_id"] == second
    assert two["revision"] > one["revision"]
    for key in (first, second):
        row = s.store.get(key)
        assert meeting_title(row) == TITLE
        assert not notefile.summary_is_stale(row)
        heading = dated_title(TITLE, meeting_start(row, _meta(s, key)))
        assert _note(s, key).startswith(f"# {heading}\n")
        assert _meta(s, key)["summary"] == WRITE_UP


@pytest.mark.parametrize("heading", ["# Meeting Notes", "# Summary", "", "## Summary"])
def test_local_model_can_recover_a_missing_or_generic_title(tmp_path, monkeypatch, heading):
    s = service(tmp_path, monkeypatch)
    key = _plain_meeting(s)
    _local_writer(monkeypatch)
    calls = []
    original = (heading + "\n\n" + NOTES).strip()

    def chat(model, system, prompt, **kwargs):
        calls.append(prompt)
        return original if len(calls) == 1 else TITLE

    monkeypatch.setattr("talkies.llm.local.chat", chat)
    s.write_up_meeting(transcript_id=key)
    _wait_for_write_up(s)
    assert _meta(s, key)["summary"] == original
    assert _meta(s, key)["title"] == TITLE
    assert len(calls) == 2 and "Atlas" in calls[1]


@pytest.mark.parametrize(
    "answer", [TimeoutError(), "Meeting Notes", "Bad\nResponse", "# hi [link](x)"]
)
def test_title_failure_never_loses_a_write_up(tmp_path, monkeypatch, answer):
    s = service(tmp_path, monkeypatch)
    key = _plain_meeting(s)
    _local_writer(monkeypatch)
    original = "# Meeting Notes\n\n" + NOTES
    replies = iter([original, answer])

    def chat(*args, **kwargs):
        result = next(replies)
        if isinstance(result, Exception):
            raise result
        return result

    monkeypatch.setattr("talkies.llm.local.chat", chat)
    _start(s)
    assert _wait(s)["done"] == 1
    assert _meta(s, key)["summary"] == original and not _meta(s, key).get("title")


@pytest.mark.parametrize(
    "meta, expected",
    [
        ({"calendar": {"title": "Event"}}, "Event"),
        ({"title": "Hand named"}, "Hand named"),
        ({"file": {"name": "call.wav"}, "title": "call"}, TITLE),
        ({"file": {"name": "call.wav"}, "title": "Mine"}, "Mine"),
        (
            {"file": {"name": "phone.wav", "phone": True}, "title": "Phone recording"},
            TITLE,
        ),
        ({"file": {"name": "a.wav", "titled": "So I think"}, "title": "So I think"}, TITLE),
        ({"file": {"name": "a.wav", "titled": "So I think"}, "title": "Mine"}, "Mine"),
        (
            {"file": {"name": "phone.wav", "phone": True}, "title": "Customer visit"},
            "Customer visit",
        ),
    ],
)
def test_import_defaults_and_explicit_names(tmp_path, monkeypatch, meta, expected):
    s = service(tmp_path, monkeypatch)
    key = _plain_meeting(s)
    s.store.update_metadata(key, meta)
    _local_writer(monkeypatch, WRITE_UP)
    _start(s)
    assert _wait(s)["done"] == 1
    assert meeting_title(s.store.get(key)) == expected


def test_rename_at_commit_wins_but_notes_still_save(tmp_path, monkeypatch):
    s = service(tmp_path, monkeypatch)
    key = _plain_meeting(s)
    _local_writer(monkeypatch, WRITE_UP)
    save = s.store.update_metadata

    def race(number, changes, **kwargs):
        save(number, {"title": "My title"})
        return save(number, changes, **kwargs)

    monkeypatch.setattr(s.store, "update_metadata", race)
    _start(s)
    assert _wait(s)["done"] == 1
    assert _meta(s, key)["title"] == "My title"
    assert _meta(s, key)["summary"] == WRITE_UP
    assert _note(s, key).startswith("# Meeting transcript · ")


def test_changed_transcript_is_never_named_from_old_text(tmp_path, monkeypatch):
    s = service(tmp_path, monkeypatch)
    key = _plain_meeting(s)
    _local_writer(monkeypatch)

    def chat(*a, **kw):
        s.store.update_metadata(key, {"notes": "A new correction"})
        return WRITE_UP

    monkeypatch.setattr("talkies.llm.local.chat", chat)
    s.write_up_meeting(transcript_id=key)
    _wait_for_write_up(s)
    assert notefile.summary_is_stale(s.store.get(key))
    assert not _meta(s, key).get("title")


def test_cloud_and_unsafe_heading_never_trigger_a_title_request():
    from talkies.writeup import meeting_name

    class Cloud:
        cloud = True
        calls = 0

        def complete(self, *a, **kw):
            self.calls += 1
            return "Unexpected title"

    provider = Cloud()
    for name in (
        "Meeting Notes",
        "Meeting",
        "Title",
        "Notes:",
        "www.example.com",
        "<svg>",
        "[oops]",
        "X" * 121,
        "Q\u202eP",
        "https://example.net",
        "A\x00B",
    ):
        assert not meeting_name(f"# {name}\n\n{NOTES}", provider)
    assert meeting_name(WRITE_UP, provider) == TITLE
    assert not meeting_name("# Atlas launch schedule", provider)
    assert provider.calls == 0


@pytest.mark.parametrize(
    "heading",
    [
        "Meeting Notes",
        "Team Meeting",
        "Meeting Summary and Action Items",
        "Meeting Transcript Summary",
        "No meeting content provided",
        "Unclear recording",
        "**Summary**",
        "Zusammenfassung",
        "Compte rendu de la réunion",
        "会议纪要",
    ],
)
def test_a_heading_that_names_no_subject_is_not_a_title(heading):
    summary = f"# {heading}\n\n{NOTES}"
    asked = SimpleNamespace(cloud=False, complete=lambda *_a, **_k: TITLE)
    assert meeting_name(summary, asked) == TITLE
    assert meeting_name(summary, SimpleNamespace(cloud=True)) == ""


@pytest.mark.parametrize(
    ("heading", "title"),
    [
        ("**Budget review**", "Budget review"),
        ("__Budget review__", "Budget review"),
        ("Team pricing summary", "Team pricing summary"),
        ("Q3 recap", "Q3 recap"),
        ("**Budget** review", ""),
    ],
)
def test_a_heading_with_a_subject_is_kept_without_its_bold_marks(heading, title):
    assert meeting_name(f"# {heading}\n\n{NOTES}", SimpleNamespace(cloud=True)) == title
