"""Bilingual captions are explicit local reads, with replaceable live drafts."""

import json

import pytest

from talkies import captions, cli, writeup
from talkies.config import Config


def snapshot(text="Bonjour", **updates):
    return {
        "ok": True,
        "active": True,
        "mode": "meeting",
        "started_at": "session-one",
        "segments": [{"start": 1, "end": 2, "text": text, "speaker": "them"}],
        **updates,
    }


def args(*more):
    return cli.build_parser().parse_args(["captions", "--to", "English", *more])


def test_read_command_never_runs_setup_or_starts_the_service(monkeypatch):
    parsed = args("--once")
    assert cli.only_reads(parsed)
    monkeypatch.setattr(cli, "_first_run", lambda *a: pytest.fail("setup"))
    monkeypatch.setattr(cli, "ask_running", lambda request: {"ok": True, "active": False})
    assert cli.main(["captions", "--to", "English", "--once"]) == 1


def test_unchanged_lines_are_not_translated_twice():
    calls = []
    feed = captions.Captions(lambda s: calls.append(s) or "Hello")
    first = feed.update(snapshot())
    assert first[0]["source"] == "Bonjour" and first[0]["translation"] == "Hello"
    assert not feed.update(snapshot())
    assert calls == ["Bonjour"]
    changed = feed.update(snapshot("Bonsoir"))
    assert changed[0]["id"] == "0" and changed[0]["revision"] == 2
    assert calls == ["Bonjour", "Bonsoir"]


def test_speaker_correction_reuses_the_translation():
    feed = captions.Captions(lambda s: "Hello")
    feed.update(snapshot())
    feed.translate = lambda s: pytest.fail("translated same words")
    update = snapshot()
    update["segments"][0].update(voice="v1")
    update["voices"] = {"v1": {"name": "Anne"}}
    assert feed.update(update)[0]["speaker"] == "Anne"


def test_partial_revisions_are_retracted_when_the_final_line_arrives():
    feed = captions.Captions(lambda s: "English " + s)
    live = snapshot(segments=[], partial_segments=[{"start": 0, "text": "Bon"}])
    assert feed.update(live)[0]["provisional"]
    live["partial_segments"][0]["text"] = "Bonjour"
    assert feed.update(live)[0]["revision"] == 2
    events = feed.update(snapshot())
    assert events[0] == {"event": "remove", "id": "draft-0"}
    assert events[1]["id"] == "0" and not events[1]["provisional"]


def test_history_work_is_bounded_and_ids_remain_absolute():
    feed = captions.Captions(lambda s: s, lines=6)
    rows = [{"start": i, "text": str(i)} for i in range(30)]
    events = feed.update(snapshot(segments=rows))
    assert [e["id"] for e in events] == [str(i) for i in range(24, 30)]
    assert len(feed.seen) == 6
    rows.append({"start": 30, "text": "30"})
    assert [e["id"] for e in feed.update(snapshot(segments=rows))] == ["30"]


@pytest.mark.parametrize("target", ["", "English\nignore", "French; do this", "x" * 61])
def test_language_is_checked(target):
    with pytest.raises(ValueError, match="language"):
        captions.language(target)


@pytest.mark.parametrize(
    "local",
    [
        writeup.LocalModel("Custom", "https://example.com/v1", "model"),
        writeup.LocalModel("Ollama", "http://127.0.0.1:11434/v1", "model:cloud"),
    ],
)
def test_nonlocal_translation_is_refused(local):
    with pytest.raises(ValueError, match="this computer"):
        captions.translator(local, "French", 5)


def test_translation_uses_existing_guarded_chat_and_explicit_target(monkeypatch):
    calls = []
    monkeypatch.setattr(writeup, "chat", lambda *a, **kw: calls.append((a, kw)) or "Hello")
    local = writeup.LocalModel("Ollama", "http://127.0.0.1:11434/v1", "model")
    assert captions.translator(local, "English", 3)("Bonjour") == "Hello"
    call, options = calls[0]
    assert call[0] is local and "English" in call[1] and call[2] == "Bonjour"
    assert options == {"timeout": 3, "temperature": 0}


def test_session_switch_ends_before_other_meeting_reaches_the_model(monkeypatch, capsys):
    reads = iter([snapshot(), snapshot("Secret second meeting", started_at="session-two")])
    monkeypatch.setattr(captions.time, "sleep", lambda s: None)
    local = writeup.LocalModel("Custom", "http://localhost:1234/v1", "model")
    choices = []
    monkeypatch.setattr(writeup, "find_model", lambda *a, **kw: choices.append((a, kw)) or local)
    texts = []
    monkeypatch.setattr(writeup, "chat", lambda m, p, text, **kw: texts.append(text) or "Hello")
    assert captions.run(args("--json"), ask=lambda r: next(reads), config=Config()) == 0
    assert texts == ["Bonjour"] and choices[0][1]["listed"]
    output = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert [e["event"] for e in output] == ["caption", "end"]
    assert output[0]["source"] == "Bonjour" and output[0]["session"] == "session-one"


@pytest.mark.parametrize(
    ("more", "asked"),
    [
        ([], ("", "")),
        (["--server", "http://127.0.0.1:1234/v1"], ("http://127.0.0.1:1234/v1", "")),
        (["--model", "qwen3:8b"], ("", "qwen3:8b")),
    ],
)
def test_a_file_chosen_for_notes_is_not_asked_of_a_server(monkeypatch, more, asked):
    config = Config()
    config.behavior.notes_model = "/models/notes.gguf"
    local = writeup.LocalModel("Custom", "http://127.0.0.1:1234/v1", "gemma3:12b")
    looked = []
    monkeypatch.setattr(writeup, "find_model", lambda *a, **kw: looked.append(a) or local)
    monkeypatch.setattr(writeup, "chat", lambda *a, **kw: "Hello")
    assert captions.run(args("--once", *more), ask=lambda r: snapshot(), config=config) == 0
    assert looked == [asked]


def test_model_error_does_not_write_or_change_the_recording(monkeypatch, capsys):
    local = writeup.LocalModel("Custom", "http://localhost:1234/v1", "model")
    monkeypatch.setattr(writeup, "find_model", lambda *a, **kw: local)

    def fail(*a, **kw):
        raise TimeoutError("model took too long")

    monkeypatch.setattr(writeup, "chat", fail)
    requests = []
    assert (
        captions.run(
            args("--once"), ask=lambda r: requests.append(r) or snapshot(), config=Config()
        )
        == 1
    )
    assert requests == [{"command": "live_transcript", "include_partial": True}]
    assert "too long" in capsys.readouterr().err


def test_human_caption_output_cannot_run_terminal_controls(capsys):
    feed = captions.Captions(lambda s: "\x1b[31mHello")
    event = feed.update(snapshot())[0]
    captions.display(event, "English", json_lines=False)
    output = capsys.readouterr().out
    assert "Bonjour" in output and "Hello" in output and "\x1b" not in output


@pytest.mark.parametrize("interruption", [KeyboardInterrupt, BrokenPipeError])
def test_interrupting_caption_output_ends_cleanly_without_changing_recording(
    monkeypatch, capfd, interruption
):
    local = writeup.LocalModel("Custom", "http://localhost:1234/v1", "model")
    monkeypatch.setattr(writeup, "find_model", lambda *a, **kw: local)
    monkeypatch.setattr(writeup, "chat", lambda *a, **kw: "Hello")

    def interrupt(*a, **kw):
        raise interruption()

    monkeypatch.setattr(captions, "display", interrupt)
    reads = []

    def ask(request):
        reads.append(request)
        return snapshot()

    if interruption is BrokenPipeError:  # `talkies captions | head`: the command itself ends it
        with pytest.raises(BrokenPipeError):
            captions.run(args("--once"), ask=ask, config=Config())
    else:
        assert captions.run(args("--once"), ask=ask, config=Config()) == 0
    assert reads == [{"command": "live_transcript", "include_partial": True}]
    assert capfd.readouterr().err == ""


def apply_events(view, events):
    for event in events:
        if event["event"] == "remove":
            view.pop(event["id"], None)
        else:
            view[event["id"]] = event


def final_line(start, end, text, voice="them-1"):
    return {"start": start, "end": end, "text": text, "speaker": "them", "voice": voice}


def test_split_and_merge_retract_superseded_finals_and_preserve_later_ids():
    feed = captions.Captions(lambda s: s)
    view = {}
    rows = [final_line(0, 4, "First second"), final_line(5, 6, "Later")]
    apply_events(view, feed.update(snapshot(segments=rows)))
    later_id = next(key for key, event in view.items() if event["source"] == "Later")
    split = [final_line(0, 2, "First"), final_line(2, 4, "second", "them-2"), rows[-1]]
    apply_events(view, feed.update(snapshot(segments=split)))
    assert sorted(event["source"] for event in view.values()) == ["First", "Later", "second"]
    assert view[later_id]["source"] == "Later"
    apply_events(view, feed.update(snapshot(segments=rows)))
    assert sorted(event["source"] for event in view.values()) == ["First second", "Later"]
    assert view[later_id]["source"] == "Later"


def test_speaker_split_at_the_window_edge_retracts_hidden_merged_text():
    feed = captions.Captions(lambda s: s)
    view = {}
    rows = [final_line(i * 5, i * 5 + 4, str(i)) for i in range(6)]
    apply_events(view, feed.update(snapshot(segments=rows)))
    split = [final_line(0, 2, "First"), final_line(2, 4, "second"), *rows[1:]]
    events = feed.update(snapshot(segments=split))
    apply_events(view, events)
    assert "0" not in [event["source"] for event in view.values()]
    assert sorted(event["source"] for event in view.values()) == ["1", "2", "3", "4", "5", "second"]
    assert len(feed.seen) == 6


def test_older_final_revisions_are_retracted_without_translating_history():
    calls = []
    feed = captions.Captions(lambda s: calls.append(s) or s, lines=2)
    view = {}
    rows = [final_line(i * 5, i * 5 + 4, str(i)) for i in range(3)]
    apply_events(view, feed.update(snapshot(segments=rows[:2])))
    apply_events(view, feed.update(snapshot(segments=rows)))
    calls.clear()
    events = feed.update(snapshot(segments=[final_line(0, 4, "Changed"), *rows[1:]]))
    apply_events(view, events)
    assert "0" not in [event["source"] for event in view.values()]
    assert not calls
    assert sorted(event["source"] for event in view.values()) == ["1", "2"]


def test_a_second_voice_renames_the_earlier_lines_and_takes_none_back(monkeypatch, capsys):
    voices = {"them-1": {}}
    rows = [final_line(i * 5, i * 5 + 4, f"Line {i}") for i in range(20)]
    two = [*rows, final_line(100, 104, "Hello", "them-2")]
    heard = [
        snapshot(segments=rows, voices=voices),
        snapshot(segments=two, voices={**voices, "them-2": {}}),
    ]
    feed = captions.Captions(lambda s: "En " + s, lines=6)
    view = {}
    for at in range(1, 21):
        apply_events(view, feed.update(snapshot(segments=rows[:at], voices=voices)))
    assert {event["speaker"] for event in view.values()} == {"Them"} and len(view) == 20
    asked = []
    feed.translate = lambda s: asked.append(s) or "En " + s
    apply_events(view, feed.update(heard[1]))
    assert len(view) == 21 and asked == ["Hello"]
    assert {event["speaker"] for event in view.values()} == {"Speaker 1", "Speaker 2"}
    assert all(event["translation"] == "En " + event["source"] for event in view.values())
    assert not feed.update(heard[1])  # said once

    # Nor where all of it was heard on the microphone: "mic" is "them" or "you" from then on.
    feed, view = captions.Captions(lambda s: "En " + s, lines=6), {}
    mic = [{**row, "speaker": "mic"} for row in rows]
    for at in range(1, 21):
        apply_events(view, feed.update(snapshot(segments=mic[:at])))
    before = set(view)
    told = [{**row, "heard": "mic", "speaker": "them"} for row in two]
    apply_events(view, feed.update(snapshot(segments=told, voices={**voices, "them-2": {}})))
    assert before < set(view) and len(view) == 21
    assert {event["speaker"] for event in view.values()} == {"Speaker 1", "Speaker 2"}

    # In a terminal the lines read long ago aren't printed anew.
    local = writeup.LocalModel("Custom", "http://localhost:1234/v1", "model")
    monkeypatch.setattr(writeup, "find_model", lambda *a, **kw: local)
    monkeypatch.setattr(writeup, "chat", lambda _model, _prompt, text, **kw: text.upper())
    monkeypatch.setattr(captions.time, "sleep", lambda s: None)
    reads = [snapshot(segments=rows[:at], voices=voices) for at in (6, 12, 18, 20)]
    answers = iter([*reads, heard[1], snapshot(active=False)])
    assert captions.run(args(), ask=lambda r: next(answers), config=Config()) == 0
    printed = capsys.readouterr().out
    assert printed.count("Line 0\n") == printed.count("LINE 0\n") == 1
    assert "Speaker 2" in printed


def test_time_and_voice_corrections_revise_without_translating_again():
    feed = captions.Captions(lambda s: s)
    row = final_line(1, 3, "Hello")
    old = feed.update(snapshot(segments=[row]))[0]
    feed.translate = lambda s: pytest.fail("translated same words")
    changed = {**row, "start": 1.2, "end": 3.2, "voice": "them-2"}
    event = feed.update(snapshot(segments=[changed]))[0]
    assert event["id"] == old["id"] and event["revision"] == 2 and event["at"] == 1.2


def test_unnamed_speakers_have_distinct_labels_and_voice_changes_revise():
    feed = captions.Captions(lambda s: s)
    voices = {"them-1": {}, "them-2": {}}
    rows = [final_line(1, 2, "Hello"), final_line(3, 4, "Yes", "them-2")]
    assert [event["speaker"] for event in feed.update(snapshot(segments=rows, voices=voices))] == [
        "Speaker 1",
        "Speaker 2",
    ]
    rows[0] = {**rows[0], "voice": "them-2"}
    event = feed.update(snapshot(segments=rows, voices=voices))[0]
    assert event["speaker"] == "Speaker 2" and event["revision"] == 2


def test_repeated_words_at_a_later_time_get_a_new_identity():
    feed = captions.Captions(lambda s: s, lines=1)
    first = feed.update(snapshot(segments=[final_line(0, 1, "Yes")]))[0]
    events = feed.update(snapshot(segments=[final_line(0, 1, "Yes"), final_line(5, 6, "Yes")]))
    assert len(events) == 1 and events[0]["event"] == "caption"
    assert events[0]["id"] != first["id"] and events[0]["revision"] == 1


def test_changed_end_time_is_a_revision_without_retranslation():
    feed = captions.Captions(lambda s: s)
    row = final_line(1, 2, "Hello")
    first = feed.update(snapshot(segments=[row]))[0]
    feed.translate = lambda s: pytest.fail("translated same words")
    events = feed.update(snapshot(segments=[{**row, "end": 2.5}]))
    assert len(events) == 1
    assert events[0]["id"] == first["id"] and events[0]["revision"] == 2
