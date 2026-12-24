"""Rewrite by app in the service: dictations into an app with an instruction are rewritten by
the local model before they are pasted, and every failure pastes them as spoken."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from test_dashboard import TOKEN, _read_json, _send_json
from test_service import service

from talkies import transforms
from talkies.config import config_dir, load_config
from talkies.dashboard import start_dashboard
from talkies.writeup import LocalModel, command_prompt

SLACK = "Turn this into a short, friendly Slack message"
LOCAL = LocalModel("Ollama", "http://127.0.0.1:11434/v1", "qwen3")


def _model(monkeypatch, answer="hey, the build is green ✅"):
    asked: list[str] = []

    def chat(_local, _system, prompt, **_kwargs):
        asked.append(prompt)
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr("talkies.daemon.find_model", lambda *_a, **_k: LOCAL)
    monkeypatch.setattr("talkies.daemon.chat", chat)
    return asked


def _no_model_wanted(monkeypatch):
    def refuse(*_args, **_kwargs):
        raise AssertionError("no model is asked for an app without an instruction")

    monkeypatch.setattr("talkies.daemon.find_model", refuse)
    monkeypatch.setattr("talkies.daemon.chat", refuse)


def _dictate(instance, monkeypatch, app="Slack", said="The build is green.", cancel=False):
    monkeypatch.setattr("talkies.daemon.window_app_name", lambda _target: app)
    instance.transcriber.transcribe = lambda _path: (said, {"model": "fake"})
    instance.handle({"command": "start", "mode": "dictation"})
    return instance.handle({"command": "cancel" if cancel else "stop"})


def _row(instance, transcript_id):
    row = instance.store.get(transcript_id)
    return row, json.loads(row["metadata_json"])


def test_only_dictations_into_the_app_are_rewritten(tmp_path: Path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    instance.config.transforms = {"slack": SLACK}  # saved in any case
    states: list[dict] = []
    monkeypatch.setattr("talkies.daemon.publish", states.append)
    asked = _model(monkeypatch)

    done = _dictate(instance, monkeypatch)
    assert done["ok"] and done["text"] == "hey, the build is green ✅"
    assert instance.injector.value == "hey, the build is green ✅"
    # The model was given the cleaned dictation (Slack's casual style: no final full stop).
    assert asked == [command_prompt(SLACK, "The build is green", tag="dictation")]
    row, metadata = _row(instance, done["transcript_id"])
    assert row["text"] == "hey, the build is green ✅" and row["status"] == "pasted"
    assert row["raw_text"] == "The build is green."  # as heard, kept
    record = metadata["transform"]
    assert record["original"] == "The build is green" and record["instruction"] == SLACK
    assert record["app"] == "slack" and record["model"] == "qwen3" and "fallback" not in record
    assert "transform" in metadata["timing"]
    # The pill says what is happening, and offers Cancel (which pastes it as spoken).
    assert {"kind": "work", "message": "Rewriting", "detail": "Slack", "action": "cancel"} in states
    assert states[-1]["detail"] == "Rewritten for Slack" and states[-1]["action"] == "undo_paste"

    _no_model_wanted(monkeypatch)
    mail = _dictate(instance, monkeypatch, app="Mail")
    assert mail["text"] == "The build is green."
    assert "transform" not in _row(instance, mail["transcript_id"])[1]
    assert states[-1]["detail"] == "→ Mail"


def test_nothing_is_rewritten_by_default(tmp_path: Path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    assert instance.config.transforms == {}
    _no_model_wanted(monkeypatch)
    assert _dictate(instance, monkeypatch)["text"] == "The build is green"


def test_a_cancelled_dictation_is_not_rewritten(tmp_path: Path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    instance.config.transforms = {"Slack": SLACK}
    _no_model_wanted(monkeypatch)
    done = _dictate(instance, monkeypatch, cancel=True)
    assert done["status"] == "cancelled" and done["text"] == "The build is green"


@pytest.mark.parametrize(
    ("setup", "reason"),
    [
        ("none", transforms.NO_MODEL),
        ("cloud", transforms.NOT_LOCAL),
        ("slow", transforms.TOO_SLOW),
        ("broken", transforms.FAILED),
        ("empty", transforms.NO_ANSWER),
        ("blank", transforms.NO_ANSWER),
    ],
)
def test_when_the_rewrite_fails_the_dictation_is_pasted_as_spoken(
    tmp_path: Path, monkeypatch, setup, reason
) -> None:
    instance = service(tmp_path, monkeypatch)
    instance.config.transforms = {"Slack": SLACK}
    states: list[dict] = []
    monkeypatch.setattr("talkies.daemon.publish", states.append)
    if setup == "none":
        monkeypatch.setattr("talkies.daemon.find_model", lambda *_a, **_k: None)
    elif setup == "cloud":

        def cloud(*_args, **_kwargs):
            raise ValueError("gemma4:cloud is an Ollama cloud model")

        monkeypatch.setattr("talkies.daemon.find_model", cloud)
    else:
        answer = {
            "slow": TimeoutError("timed out"),
            "broken": ConnectionResetError("reset"),
            "empty": ValueError("The local model returned an empty reply"),
            "blank": "```\n```",
        }[setup]
        _model(monkeypatch, answer)

    done = _dictate(instance, monkeypatch)
    assert done["ok"] and done["status"] == "pasted"
    assert done["text"] == instance.injector.value == "The build is green"
    assert states[-1] == {
        "kind": "done",
        "message": "Pasted as spoken",
        "detail": reason,
        "action": "undo_paste",
    }
    row, metadata = _row(instance, done["transcript_id"])
    assert row["text"] == "The build is green"
    assert metadata["transform"]["fallback"] == reason


def test_the_timeout_comes_from_the_config(tmp_path: Path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    instance.config.transforms = {"Slack": SLACK}
    instance.config.behavior.transform_timeout_seconds = 1.5
    given = []

    def chat(_local, _system, _prompt, *, timeout):
        given.append(timeout)
        return "ok"

    monkeypatch.setattr("talkies.daemon.find_model", lambda *_a, **_k: LOCAL)
    monkeypatch.setattr("talkies.daemon.chat", chat)
    _dictate(instance, monkeypatch)
    assert 1.0 < given[0] <= 1.5


def test_history_puts_a_rewrite_back_as_said_and_rewrites_it_again(
    tmp_path: Path, monkeypatch
) -> None:
    instance = service(tmp_path, monkeypatch)
    instance.config.transforms = {"Slack": SLACK}
    _model(monkeypatch)
    done = _dictate(instance, monkeypatch)
    transcript_id = done["transcript_id"]
    instance.store.update_metadata(transcript_id, {"notes": "keep me"})

    undone = instance.handle(
        {"command": "transform_transcript", "transcript_id": transcript_id, "action": "undo"}
    )
    assert undone["ok"] and undone["text"] == "The build is green"
    row, metadata = _row(instance, transcript_id)
    assert row["text"] == "The build is green" and row["edited_at"] is None  # not a fix
    assert metadata["transform"]["undone"] is True and metadata["notes"] == "keep me"
    assert "timing" in metadata and row["raw_text"] == "The build is green."

    # Again, with the app's instruction as it is now.
    instance.config.transforms = {"Slack": "Shout it"}
    asked = _model(monkeypatch, "THE BUILD IS GREEN")
    states: list[dict] = []
    monkeypatch.setattr("talkies.daemon.publish", states.append)
    again = instance.handle(
        {"command": "transform_transcript", "transcript_id": transcript_id, "action": "retry"}
    )
    assert again["ok"] and again["text"] == "THE BUILD IS GREEN"
    assert asked == [command_prompt("Shout it", "The build is green", tag="dictation")]
    assert states == []  # asked in the window: no pill over it
    row, metadata = _row(instance, transcript_id)
    assert row["text"] == "THE BUILD IS GREEN" and "undone" not in metadata["transform"]
    assert metadata["transform"]["original"] == "The build is green"

    # A retry that fails changes nothing.
    monkeypatch.setattr("talkies.daemon.find_model", lambda *_a, **_k: None)
    failed = instance.handle(
        {"command": "transform_transcript", "transcript_id": transcript_id, "action": "retry"}
    )
    assert failed["ok"] is False and transforms.NO_MODEL in failed["error"]
    assert _row(instance, transcript_id)[0]["text"] == "THE BUILD IS GREEN"


def test_a_rewrite_that_ends_late_leaves_what_changed_meanwhile(
    tmp_path: Path, monkeypatch
) -> None:
    """The recording was transcribed again, or the text corrected, while the model wrote."""

    instance = service(tmp_path, monkeypatch)
    instance.config.transforms = {"Slack": SLACK}
    _model(monkeypatch)
    transcript_id = _dictate(instance, monkeypatch)["transcript_id"]

    def rewrite(_app, text, **_kwargs):
        instance.store.update_text(transcript_id, "The build is red.")
        return transforms.Rewrite("the build is green, again", {"original": text})

    monkeypatch.setattr(instance, "_rewrite_for_app", rewrite)
    late = instance.handle(
        {"command": "transform_transcript", "transcript_id": transcript_id, "action": "retry"}
    )
    assert late["ok"] is False and "changed meanwhile" in late["error"]
    assert _row(instance, transcript_id)[0]["text"] == "The build is red."


def test_history_refuses_a_dictation_that_was_not_rewritten(tmp_path: Path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    done = _dictate(instance, monkeypatch)
    refused = instance.handle(
        {
            "command": "transform_transcript",
            "transcript_id": done["transcript_id"],
            "action": "undo",
        }
    )
    assert refused["ok"] is False and "wasn’t rewritten" in refused["error"]


def test_rewrites_are_added_changed_and_removed_and_saved(tmp_path: Path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    added = instance.handle({"command": "set_transform", "app": " Slack ", "instruction": SLACK})
    assert added["ok"] and instance.config.transforms == {"Slack": SLACK}
    instance.handle({"command": "set_transform", "app": "slack", "instruction": "Shorter"})
    assert instance.config.transforms == {"slack": "Shorter"}  # the same app, any case
    assert load_config(config_dir() / "config.toml").transforms == {"slack": "Shorter"}
    instance.handle({"command": "remove_transform", "app": "SLACK"})
    assert instance.config.transforms == {}
    assert load_config(config_dir() / "config.toml").transforms == {}
    for bad in ({"app": "", "instruction": "x"}, {"app": "Slack", "instruction": " "}):
        assert instance.handle({"command": "set_transform", **bad})["ok"] is False
    too_long = "x" * (transforms.MAX_INSTRUCTION_CHARS + 1)
    assert (
        instance.handle({"command": "set_transform", "app": "Slack", "instruction": too_long})["ok"]
        is False
    )


def test_the_settings_endpoint_lists_rewrites_and_the_apps_dictated_into(
    tmp_path: Path, monkeypatch
) -> None:
    instance = service(tmp_path, monkeypatch)
    _no_model_wanted(monkeypatch)
    for app in ("Slack", "Mail", "Slack", ""):
        _dictate(instance, monkeypatch, app=app)
    handle = start_dashboard(instance, port=0, token=TOKEN)
    try:
        settings = _read_json(f"{handle.url}api/settings")["settings"]
        assert settings["transforms"] == [] and settings["apps"] == ["Slack", "Mail"]
        assert settings["transform_timeout"] == 4.0
        added = _send_json(
            f"{handle.url}api/transforms", "POST", {"app": "Slack", "instruction": SLACK}
        )
        assert added["settings"]["transforms"] == [{"app": "Slack", "instruction": SLACK}]
        assert load_config(config_dir() / "config.toml").transforms == {"Slack": SLACK}

        _model(monkeypatch, "rewritten")
        done = _dictate(instance, monkeypatch)
        undone = _send_json(
            f"{handle.url}api/transcripts/{done['transcript_id']}/transform",
            "POST",
            {"action": "undo"},
        )
        assert undone["item"]["text"] == "The build is green"
        assert undone["item"]["metadata"]["transform"]["undone"] is True

        removed = _send_json(
            f"{handle.url}api/transforms", "POST", {"app": "Slack", "instruction": None}
        )
        assert removed["settings"]["transforms"] == []
        with pytest.raises(Exception, match="400"):
            _send_json(f"{handle.url}api/transforms", "POST", {"app": "", "instruction": "x"})
    finally:
        handle.shutdown()


def test_press_enter_over_a_rewrite_pastes_it_but_never_sends_it(
    tmp_path: Path, monkeypatch
) -> None:
    # The model's words could say anything: the user reads them before Return is pressed.
    instance = service(tmp_path, monkeypatch)
    instance.config.behavior.press_enter_command = True
    instance.config.transforms = {"slack": SLACK}
    states: list[dict] = []
    monkeypatch.setattr("talkies.daemon.publish", states.append)
    _model(monkeypatch)

    done = _dictate(instance, monkeypatch, said="The build is green. Press enter.")
    assert instance.injector.value == "hey, the build is green ✅"
    assert instance.injector.submitted == 0
    metadata = _row(instance, done["transcript_id"])[1]
    assert metadata["submitted"] is False and metadata["send_held"] is True
    assert states[-1]["detail"] == "Not sent: press Return"

    # As spoken (the rewrite failed), "press enter" sends as it always did.
    _model(monkeypatch, answer=TimeoutError("slow"))
    _dictate(instance, monkeypatch, said="The build is green. Press enter.")
    assert instance.injector.submitted == 1


ANSWERED = "The build is green because 14 tests passed."


def _transform(instance, transcript_id, action):
    return instance.handle(
        {"command": "transform_transcript", "transcript_id": transcript_id, "action": action}
    )


def test_an_edit_that_is_none_is_held_back_and_can_be_used_anyway(
    tmp_path: Path, monkeypatch, caplog
) -> None:
    instance = service(tmp_path, monkeypatch)
    instance.config.transforms = {"Slack": SLACK}
    states: list[dict] = []
    monkeypatch.setattr("talkies.daemon.publish", states.append)
    _model(monkeypatch, ANSWERED)
    with caplog.at_level("INFO"):
        done = _dictate(instance, monkeypatch)
    transcript_id = done["transcript_id"]
    assert done["ok"] and instance.injector.value == "The build is green"
    assert states[-1] == {
        "kind": "done",
        "message": "Kept your words",
        "detail": "The edit added “14”",
        "action": "undo_paste",
    }
    # The log has the kind of fault, never the words in it.
    assert "held back (number)" in caplog.text and "14" not in caplog.text.split("held back")[1][:9]
    row, metadata = _row(instance, transcript_id)
    record = metadata["transform"]
    assert row["text"] == "The build is green" and record["proposed"] == ANSWERED
    assert record["guard"]["code"] == "number" and record["fallback"] == "The edit added “14”"

    # Held back again: the newest version is the one kept beside the words.
    _model(monkeypatch, "The build is green on 2 machines")
    again = _transform(instance, transcript_id, "retry")
    assert again["ok"] and again["text"] == "The build is green"
    row, metadata = _row(instance, transcript_id)
    assert row["text"] == "The build is green"
    assert metadata["transform"]["proposed"] == "The build is green on 2 machines"

    used = _transform(instance, transcript_id, "use")
    assert used["ok"] and used["text"] == "The build is green on 2 machines"
    row, metadata = _row(instance, transcript_id)
    record = metadata["transform"]
    assert row["text"] == "The build is green on 2 machines" and record["used"] is True
    assert "fallback" not in record and record["original"] == "The build is green"
    # And back again.
    assert _transform(instance, transcript_id, "undo")["text"] == "The build is green"


def test_only_a_version_that_was_held_back_can_be_used(tmp_path: Path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    instance.config.transforms = {"Slack": SLACK}
    monkeypatch.setattr("talkies.daemon.find_model", lambda *_a, **_k: None)
    done = _dictate(instance, monkeypatch)
    refused = _transform(instance, done["transcript_id"], "use")
    assert refused["ok"] is False
    assert _row(instance, done["transcript_id"])[0]["text"] == "The build is green"


def test_a_retry_that_is_held_back_leaves_an_accepted_rewrite_alone(
    tmp_path: Path, monkeypatch
) -> None:
    instance = service(tmp_path, monkeypatch)
    instance.config.transforms = {"Slack": SLACK}
    _model(monkeypatch)
    done = _dictate(instance, monkeypatch)
    _model(monkeypatch, ANSWERED)
    failed = _transform(instance, done["transcript_id"], "retry")
    assert failed["ok"] is False and "The edit added “14”" in failed["error"]
    row, metadata = _row(instance, done["transcript_id"])
    assert row["text"] == "hey, the build is green ✅" and "guard" not in metadata["transform"]


def test_with_the_check_off_whatever_the_model_wrote_is_pasted(tmp_path: Path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    instance.config.transforms = {"Slack": SLACK}
    assert instance.config.behavior.check_edits is True  # on unless turned off
    instance.set_option("check_edits", False)
    assert load_config().behavior.check_edits is False
    _model(monkeypatch, ANSWERED)
    assert _dictate(instance, monkeypatch)["text"] == ANSWERED


def test_an_app_whose_instruction_asks_for_a_reply_is_recorded_as_unchecked(
    tmp_path: Path, monkeypatch
) -> None:
    instance = service(tmp_path, monkeypatch)
    instance.config.transforms = {"Slack": "Write a reply to this message."}
    _model(monkeypatch, "Thanks, Tuesday works for me.")
    done = _dictate(instance, monkeypatch, said="Can we meet on Tuesday?")
    assert done["text"] == "Thanks, Tuesday works for me."
    record = _row(instance, done["transcript_id"])[1]["transform"]
    assert record["guessed"] == "new" and "guard" not in record
    # An instruction that edits is checked, and says nothing.
    instance.config.transforms = {"Slack": SLACK}
    _model(monkeypatch)
    done = _dictate(instance, monkeypatch)
    assert "guessed" not in _row(instance, done["transcript_id"])[1]["transform"]
