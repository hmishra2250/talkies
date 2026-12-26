"""One meeting, one story: History, its Markdown note and what Send-to would send agree.

Every change to an existing note (a correction in History, Transcribe again, a write-up, a
speaker's name) goes through one serialized section update, and sections the user wrote in the
note survive all of them.
"""

from __future__ import annotations

import json
import re
import threading
import time
from datetime import datetime
from pathlib import Path

import pytest
from test_service import _live_meeting, service

from talkies import destinations, notefile
from talkies.dashboard import _DashboardContext
from talkies.live import format_segments
from talkies.store import replace_note_transcript, write_note

FOLLOW_UP = "## Follow-up\n\n- Call the vendor back on Friday\n"


def _plain_meeting(instance, text: str = "Them: Transfer $15 to the vendor today.") -> int:
    note = write_note("meeting", text, None, datetime.now())
    return instance.store.save(
        mode="meeting", text=text, audio_path=None, note_path=note, metadata={}
    )


def _note(instance, transcript_id: int) -> str:
    return Path(str(instance.store.get(transcript_id)["note_path"])).read_text(encoding="utf-8")


def _wait_for_write_up(instance) -> None:
    for _ in range(250):
        if not instance.status()["writing_up"]:
            return
        time.sleep(0.02)
    raise AssertionError("the write-up never finished")


def _local_writer(monkeypatch, reply="- Transfer approved", gate: threading.Event | None = None):
    from talkies.writeup import LocalModel

    local = LocalModel("Ollama", "http://127.0.0.1:11434/v1", "llama3.2")
    monkeypatch.setattr("talkies.daemon.find_model", lambda url, model: local)

    def chat(model, system, text, **_kwargs):
        if gate is not None:
            assert gate.wait(5)
        return reply

    monkeypatch.setattr("talkies.llm.local.chat", chat)


# 1a: a correction in History reaches the Markdown note ---------------------------------------


def test_a_history_correction_reaches_the_markdown_note(tmp_path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    meeting = _plain_meeting(instance)
    context = _DashboardContext.from_target(instance)
    item = context.update_text(meeting, "Them: Transfer $50 to the vendor today.")
    assert item["text"] == "Them: Transfer $50 to the vendor today."
    note = _note(instance, meeting)
    assert "Transfer $50" in note and "Transfer $15" not in note


# 1b: Transcribe again keeps a section the user added -----------------------------------------


def test_transcribing_again_keeps_a_section_the_user_added(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr("talkies.daemon.publish", lambda _state: None)
    instance = _live_meeting(tmp_path, monkeypatch)
    finished = instance.handle({"command": "stop"})
    path = Path(finished["note_path"])
    path.write_text(path.read_text(encoding="utf-8") + "\n" + FOLLOW_UP, encoding="utf-8")
    retried = instance.handle(
        {"command": "retry_transcript", "transcript_id": finished["transcript_id"]}
    )
    assert retried["ok"]
    note = path.read_text(encoding="utf-8")
    assert FOLLOW_UP in note
    assert note.count("## Transcript") == 1


# 1c: a write-up never brings back a speaker's old label -------------------------------------


def _voiced_meeting(instance) -> int:
    segments = [
        {"start": 0, "end": 2, "text": "Shall we approve it?", "speaker": "you"},
        {"start": 2, "end": 4, "text": "Yes, approve it.", "speaker": "them"},
    ]
    note = write_note("meeting", format_segments(segments, None), None, datetime.now())
    return instance.store.save(
        mode="meeting",
        text="Shall we approve it? Yes, approve it.",
        audio_path=None,
        note_path=note,
        metadata={"segments": segments},
    )


def test_a_write_up_never_writes_back_an_older_speaker_label(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr("talkies.daemon.publish", lambda _state: None)
    instance = service(tmp_path, monkeypatch)
    meeting = _voiced_meeting(instance)
    note = Path(str(instance.store.get(meeting)["note_path"]))
    _local_writer(monkeypatch)
    renamed: dict[str, object] = {}
    real_read = Path.read_text

    def rename() -> None:
        renamed["response"] = instance.handle(
            {"command": "name_voice", "transcript_id": meeting, "voice": "them", "name": "Priya"}
        )

    def read_text(self, *args, **kwargs):
        text = real_read(self, *args, **kwargs)
        # The write-up has read the note: the user names the speaker now, before it writes.
        if (
            self == note
            and threading.current_thread().name == "talkies-write-up"
            and "thread" not in renamed
        ):
            renamed["thread"] = threading.Thread(target=rename)
            renamed["thread"].start()
            renamed["thread"].join(1.0)
        return text

    monkeypatch.setattr(Path, "read_text", read_text)
    assert instance.handle({"command": "write_up", "transcript_id": meeting})["ok"]
    _wait_for_write_up(instance)
    renamed["thread"].join(5)
    assert renamed["response"]["ok"]
    final = real_read(note, encoding="utf-8")
    assert f"## Summary\n\n{notefile.STALE_LINE}\n\n- Transfer approved" in final
    assert "Priya: Yes, approve it." in final and "Them: Yes" not in final


# A summary made from text since corrected says so ------------------------------------------


def test_a_summary_written_before_a_correction_is_marked(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr("talkies.daemon.publish", lambda _state: None)
    instance = service(tmp_path, monkeypatch)
    meeting = _plain_meeting(instance)
    _local_writer(monkeypatch)
    assert instance.handle({"command": "write_up", "transcript_id": meeting})["ok"]
    _wait_for_write_up(instance)
    context = _DashboardContext.from_target(instance)
    assert context.get(meeting)["summary_stale"] is False
    assert "before the transcript was corrected" not in _note(instance, meeting)

    item = context.update_text(meeting, "Them: Transfer $50 to the vendor today.")
    assert item["summary_stale"] is True
    note = _note(instance, meeting)
    assert "Summary written before the transcript was corrected" in note
    assert note.index("## Summary") < note.index("before the transcript") < note.index("## Tr")

    # Written up again: from the corrected text, so no longer marked.
    assert instance.handle({"command": "write_up", "transcript_id": meeting})["ok"]
    _wait_for_write_up(instance)
    assert context.get(meeting)["summary_stale"] is False
    assert "before the transcript was corrected" not in _note(instance, meeting)


def test_writing_up_again_keeps_the_ticks_of_what_it_lists_again(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr("talkies.daemon.publish", lambda _state: None)
    instance = service(tmp_path, monkeypatch)
    meeting = _plain_meeting(instance)

    def write_up(reply: str) -> None:
        _local_writer(monkeypatch, reply)
        assert instance.handle({"command": "write_up", "transcript_id": meeting})["ok"]
        _wait_for_write_up(instance)

    write_up("**Action items**\n- [ ] Ana: pay the vendor\n- [ ] Cy: call the venue\n")
    tick = {"command": "tick_action", "meeting_id": meeting, "text": "Ana: pay the vendor"}
    assert instance.handle(tick)["ok"]
    write_up("## Next steps\n- [ ] Cy: call the venue\n- [ ] **Ana:** Pay the  vendor.\n")
    summary = json.loads(instance.store.get(meeting)["metadata_json"])["summary"]
    assert summary == "## Next steps\n- [ ] Cy: call the venue\n- [x] **Ana:** Pay the  vendor.\n"
    assert "- [x] **Ana:** Pay the  vendor." in _note(instance, meeting)


def test_a_correction_made_while_writing_up_marks_the_summary(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr("talkies.daemon.publish", lambda _state: None)
    instance = service(tmp_path, monkeypatch)
    meeting = _plain_meeting(instance)
    gate = threading.Event()
    _local_writer(monkeypatch, gate=gate)
    assert instance.handle({"command": "write_up", "transcript_id": meeting})["ok"]
    context = _DashboardContext.from_target(instance)
    context.update_text(meeting, "Them: Transfer $50 to the vendor today.")
    gate.set()
    _wait_for_write_up(instance)
    assert context.get(meeting)["summary_stale"] is True
    assert "Summary written before the transcript was corrected" in _note(instance, meeting)


# A failed write leaves the note readable and says so ---------------------------------------


def test_a_note_that_cant_be_written_is_left_whole_and_the_user_is_told(
    tmp_path, monkeypatch
) -> None:
    instance = service(tmp_path, monkeypatch)
    meeting = _plain_meeting(instance)
    before = _note(instance, meeting)

    def refuse(self, target):
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(Path, "replace", refuse)
    context = _DashboardContext.from_target(instance)
    item = context.update_text(meeting, "Them: Transfer $50 to the vendor today.")
    assert item["text"] == "Them: Transfer $50 to the vendor today."  # History has it
    assert "Markdown" in item["note_error"] and "Permission denied" in item["note_error"]
    assert _note(instance, meeting) == before  # the old note, whole
    assert not list(Path(str(instance.store.get(meeting)["note_path"])).parent.glob("*.partial"))


# The pre-registered acceptance test ------------------------------------------------------


def test_correct_add_retry_write_up_rename_then_all_copies_agree(tmp_path, monkeypatch) -> None:
    """Correct a transcript, add a personal section, retry transcription, complete a write-up
    and change a speaker label: the local Markdown, History and the Send-to preview agree, and
    the personal section survives."""

    monkeypatch.setattr("talkies.daemon.publish", lambda _state: None)
    # Each side recorded apart, so a new transcription keeps who said what.
    instance = _live_meeting(tmp_path, monkeypatch, apart=True)
    finished = instance.handle({"command": "stop"})
    meeting = int(finished["transcript_id"])
    path = Path(finished["note_path"])
    context = _DashboardContext.from_target(instance)

    # 1. Correct the transcript in History.
    corrected = context.get(meeting)["text"] + " Transfer $50."
    assert context.update_text(meeting, corrected)["text"] == corrected
    assert "Transfer $50." in path.read_text(encoding="utf-8")
    # 2. Add a personal section in an editor.
    path.write_text(path.read_text(encoding="utf-8") + "\n" + FOLLOW_UP, encoding="utf-8")
    # 3. Transcribe again: asked first, as it replaces the correction.
    again = {"command": "retry_transcript", "transcript_id": meeting}
    assert not instance.handle(again)["ok"]
    assert context.get(meeting)["text"] == corrected
    assert instance.handle({**again, "replace_corrected": True})["ok"]
    # 4. Write it up.
    _local_writer(monkeypatch)
    assert instance.handle({"command": "write_up", "transcript_id": meeting})["ok"]
    _wait_for_write_up(instance)
    # 5. Name the other speaker.
    named = instance.handle(
        {"command": "name_voice", "transcript_id": meeting, "voice": "them", "name": "Priya"}
    )
    assert named["ok"]

    history = context.get(meeting)
    metadata = history["metadata"]
    shown = format_segments(metadata["segments"], metadata.get("voices"))
    assert "Priya:" in shown and "Them:" not in shown
    hook = destinations.save({"kind": "webhook", "name": "n8n", "url": "https://n8n.example/h/1"})
    preview = instance.handle(
        {
            "command": "send_preview",
            "transcript_id": meeting,
            "destination": hook.id,
            "parts": ["notes", "transcript"],
        }
    )
    sent = json.loads(preview["preview"]["body"])
    note = path.read_text(encoding="utf-8")
    transcript = note.split("## Transcript\n\n", 1)[1].split("\n## ", 1)[0].rstrip("\n")
    summary = note.split("## Summary\n\n", 1)[1].split("\n## ", 1)[0].strip()

    assert transcript == shown == sent["transcript"]
    assert metadata["summary"] == "- Transfer approved"
    assert summary == sent["notes"] == f"{notefile.STALE_LINE}\n\n- Transfer approved"
    assert FOLLOW_UP in note
    assert note.count("## Transcript") == note.count("## Summary") == 1
    assert history["summary_stale"] is True


def test_a_correction_that_looks_like_a_heading_stays_in_the_transcript(
    tmp_path, monkeypatch
) -> None:
    instance = service(tmp_path, monkeypatch)
    meeting = _plain_meeting(instance)
    path = Path(str(instance.store.get(meeting)["note_path"]))
    path.write_text(path.read_text(encoding="utf-8") + "\n" + FOLLOW_UP, encoding="utf-8")
    context = _DashboardContext.from_target(instance)
    context.update_text(meeting, "## Budget\nTransfer $50.")
    context.update_text(meeting, "## Budget\nTransfer $60.")
    note = path.read_text(encoding="utf-8")
    assert "## Transcript\n\n\\## Budget\nTransfer $60.\n\n" + FOLLOW_UP in note
    assert "$50" not in note and note.count(FOLLOW_UP) == 1


def test_a_rename_that_cant_reach_the_note_says_so(tmp_path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    meeting = _voiced_meeting(instance)

    def refuse(self, target):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(Path, "replace", refuse)
    named = instance.handle(
        {"command": "name_voice", "transcript_id": meeting, "voice": "them", "name": "Priya"}
    )
    assert named["ok"] and "No space left on device" in named["note_error"]
    assert "Them: Yes, approve it." in _note(instance, meeting)


def test_only_the_real_transcript_heading_is_replaced() -> None:
    from talkies.notefile import with_transcript

    note = (
        "# Meeting\n\n## My notes\n\n### Transcript\n\nmy own paragraph\n\n"
        "```\n## Transcript\n\nan example\n```\n\n## Transcript\n\nold line\n\n" + FOLLOW_UP
    )
    changed = with_transcript(note, "new line")
    assert "### Transcript\n\nmy own paragraph" in changed and "an example" in changed
    assert "old line" not in changed and changed.endswith("new line\n\n" + FOLLOW_UP)
    # An empty transcript right before the user's section keeps that section.
    empty = with_transcript("# M\n\n## Transcript\n\n" + FOLLOW_UP, "new")
    assert empty == "# M\n\n## Transcript\n\nnew\n\n" + FOLLOW_UP


def test_typed_notes_that_look_like_a_heading_stay_in_my_notes(tmp_path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    note = write_note("meeting", "Them: hi", None, datetime.now(), notes="## Transcript\nmine")
    meeting = instance.store.save(
        mode="meeting", text="Them: hello", audio_path=None, note_path=note, metadata={}
    )
    _DashboardContext.from_target(instance).update_text(meeting, "Them: hello")
    text = note.read_text(encoding="utf-8")
    assert "\\## Transcript\nmine" in text and text.endswith("## Transcript\n\nThem: hello\n")


def test_two_notes_in_the_same_second_get_their_own_files(tmp_path, monkeypatch) -> None:
    service(tmp_path, monkeypatch)
    when = datetime.now()
    first = write_note("meeting", "Them: first", None, when)
    second = write_note("meeting", "Them: second", None, when)
    assert first != second and second.name.endswith("-meeting-2.md")
    assert "first" in first.read_text() and "second" in second.read_text()


def test_a_write_up_from_before_tracking_is_marked_after_a_new_transcription(
    tmp_path, monkeypatch
) -> None:
    monkeypatch.setattr("talkies.daemon.publish", lambda _state: None)
    instance = _live_meeting(tmp_path, monkeypatch)
    finished = instance.handle({"command": "stop"})
    meeting = int(finished["transcript_id"])
    # Written up by an older Talkies: no fingerprint of what it was made from.
    instance.store.update_metadata(meeting, {"summary": "- old", "summary_model": "m"})
    instance.store.update_text(meeting, "Something else was said.", by_user=False)
    instance.handle({"command": "retry_transcript", "transcript_id": meeting})
    assert _DashboardContext.from_target(instance).get(meeting)["summary_stale"] is True


SEEN = "![](https://example.com/seen.png)"


def test_an_invitation_puts_no_picture_or_link_in_the_note(tmp_path, monkeypatch) -> None:
    """The editor would fetch it as the note is opened, and so tell the sender when that was."""

    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    invited = [
        {"name": f"Mallory {SEEN}"},
        {"name": "<img src=https://example.com/seen.png>"},
        {"name": "Ines <ines@example.com>"},
    ]
    title = f"[Team] Budget {SEEN} [Join](https://example.com/in) \\](https://example.com/in)"
    calendar = {"title": title, "attendees": invited}
    said = f"[00:00] Mallory {SEEN}: a < b"
    path = write_note("meeting", said, None, datetime.now(), notes="Mine", calendar=calendar)
    replace_note_transcript(path, f"{said}, and c")
    top, _, transcript = path.read_text().partition("## Transcript")
    assert top.startswith(
        r"# [Team] Budget !\[\](https://example.com/seen.png) [Join\](https://example.com/in) \]("
    )
    assert r"- Invited: Mallory !\[\](https" in top and ", &lt;img src=" in top
    assert transcript.endswith(
        "[00:00] Mallory !\\[\\](https://example.com/seen.png): a < b, and c\n"
    )
    assert not re.search(r"(?<!\\)\]\(|!\[|<img", path.read_text())


@pytest.mark.parametrize(
    ("written", "kept"),
    [
        (f"- Ship it{SEEN} now", "- Ship it now"),
        ('![the plan](https://example.com/a.png?d=said "x")', "the plan"),
        ("![a [b] c](https://example.com/a.png)", "!\\[a [b] c](https://example.com/a.png)"),
        ("!![](x)[plan](https://example.com/a.png)", "!\\[plan](https://example.com/a.png)"),
        (
            "![plan][1]\n\n[1]: https://example.com/a.png",
            "![plan][1]\n\n\\[1]: https://example.com/a.png",
        ),
        ('<img src="https://example.com/a.png">', '&lt;img src="https://example.com/a.png">'),
        (
            "<p style='background:url(//example.com/a)'>",
            "&lt;p style='background:url(//example.com/a)'>",
        ),
        # In a block of HTML a backslash is no escape, and a tag may begin within another.
        ("<div>\n<img <b src=//example.com/a>", "<div>\n&lt;img &lt;b src=//example.com/a>"),
        ("> <img\n> src=//example.com/a>", "> &lt;img\n> src=//example.com/a>"),
        ("[the plan](https://example.com/plan)", "[the plan](https://example.com/plan)"),
        ("a <br> b, 1 < 2, `x[0]!`", "a <br> b, 1 < 2, `x[0]!`"),
    ],
)
def test_a_write_up_has_links_but_no_pictures(written: str, kept: str) -> None:
    assert notefile.with_summary("# Call\n", written) == f"# Call\n\n## Summary\n\n{kept}\n\n"


@pytest.mark.parametrize(
    "code",
    [
        "if (![1, 2].includes(x)) return;",
        "let v = vec![0; 4]; let first = items![0];",
        "#![no_std]",
        "class Box<T extends Item = Base> {}",
        "Map<string, List<number>>, a <- b, `<T = string>`",
    ],
)
def test_code_in_a_write_up_or_an_assistants_note_is_as_it_was_written(code: str) -> None:
    # "![" is a "not" before a list, and without it the code says the opposite.
    for written in (code, f"Use `{code}` there.", f"```\n{code}\n```"):
        assert notefile.without_pictures(written) == written
