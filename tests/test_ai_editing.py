"""Editing text with a model: who edits (a model on this computer, Claude Code or Codex), what
it is asked, Cancel, cleanup levels, and transforms on shortcuts."""

from __future__ import annotations

import ast
import json
import threading
import time
from pathlib import Path

import pytest
from test_service import service

from talkies import cleanup, edit_guard, hotkeys, transforms
from talkies.config import Config, config_dir, load_config
from talkies.hotkeys import (
    KEY_PRESS,
    KEY_RELEASE,
    HotkeyListener,
    KeyEvent,
    ShortcutMachine,
    check_shortcut,
)
from talkies.llm import ProviderError
from talkies.transforms import EDIT_SYSTEM, TRANSFORM_SYSTEM
from talkies.writeup import COMMAND_SYSTEM, LocalModel, command_prompt

LOCAL = LocalModel("Ollama", "http://127.0.0.1:11434/v1", "qwen3")
TESTS = Path(__file__).parent


class FakeCLI:
    """A subscription CLI as the service sees one (llm.cli): records what it is sent."""

    name = "Claude"
    program = "Claude Code"
    company = "Anthropic"
    cloud = True

    def __init__(self, answer: str = "Rewritten.", *, block: bool = False) -> None:
        self.answer = answer
        self.block = block
        self.sent: list[tuple[str, str]] = []
        self.killed = threading.Event()
        self.started = threading.Event()

    def complete(self, system: str, prompt: str, *, timeout: float, gate=None) -> str:
        release = gate(self.killed.set) if gate else None
        try:
            self.sent.append((system, prompt))
            self.started.set()
            if self.block:
                # Like run_cli: the run ends when it is killed (or times out).
                if not self.killed.wait(timeout):
                    raise ProviderError(f"No answer within {timeout:.0f} seconds; stopped it")
                raise ProviderError("Claude Code didn't answer: killed")
            return self.answer
        finally:
            if release:
                release()


def _no_local_model(monkeypatch) -> None:
    def refuse(*_args, **_kwargs):
        raise AssertionError("the local model is never asked when a CLI is chosen")

    monkeypatch.setattr("talkies.daemon.find_model", refuse)
    monkeypatch.setattr("talkies.daemon.chat", refuse)


def _use_cli(instance, monkeypatch, cli: FakeCLI | None) -> None:
    instance.config.behavior.edit_provider = "claude-cli"
    monkeypatch.setattr("talkies.daemon.cloud_editor", lambda *_a, **_k: cli)
    _no_local_model(monkeypatch)


def _local(monkeypatch, answer: str = "Rewritten.") -> list[tuple[str, str]]:
    asked: list[tuple[str, str]] = []

    def chat(_local, system, prompt, **_kwargs):
        asked.append((system, prompt))
        return answer

    monkeypatch.setattr("talkies.daemon.find_model", lambda *_a, **_k: LOCAL)
    monkeypatch.setattr("talkies.daemon.chat", chat)
    return asked


def _dictate(instance, monkeypatch, said: str, *, app: str = "Notes", **start):
    monkeypatch.setattr("talkies.daemon.window_app_name", lambda _target: app)
    instance.transcriber.transcribe = lambda _path: (said, {"model": "fake"})
    instance.handle({"command": "start", "mode": "dictation", **start})
    return instance.handle({"command": "stop"})


def _metadata(instance, transcript_id: int) -> dict:
    return json.loads(instance.store.get(transcript_id)["metadata_json"])


# --- who edits ----------------------------------------------------------------------------------


def test_text_is_edited_on_this_computer_unless_the_user_chooses_a_cli() -> None:
    assert Config().behavior.edit_provider == "local"
    assert load_config(Path("/nonexistent/config.toml")).behavior.edit_provider == "local"


def test_settings_offer_each_installed_cli_and_say_what_it_sends() -> None:
    nothing = transforms.edit_provider_choices(find=lambda _name: None)
    assert [choice["id"] for choice in nothing] == ["local"]

    both = transforms.edit_provider_choices(find=lambda name: f"/usr/local/bin/{name}")
    assert [choice["id"] for choice in both] == ["local", "claude-cli", "codex-cli"]
    claude, codex = both[1], both[2]
    assert claude["label"] == "Claude Code, on your Claude plan"
    assert codex["label"] == "Codex, on your ChatGPT plan"
    for choice, company in ((claude, "Anthropic"), (codex, "OpenAI")):
        consent = choice["consent"]
        assert f"sent to {company}" in consent
        assert "apps you set a rewrite for" in consent
        for what in ("Command Mode", "transform", "in a mode", "Polished", "History", "no audio"):
            assert what in consent
    # Codex's caveat, as when it writes up meetings: a tool it doesn't know could act first.
    assert "a new one could act on this computer first" in codex["consent"]
    assert "could act" not in claude["consent"]

    # The chosen CLI stays listed after it is uninstalled, so Settings can say so.
    gone = transforms.edit_provider_choices("codex-cli", find=lambda _name: None)
    assert [(c["id"], c.get("installed")) for c in gone] == [("local", None), ("codex-cli", False)]


def test_choosing_who_edits_is_checked_and_saved(tmp_path: Path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    with pytest.raises(ValueError, match="Edit text with"):
        instance.set_option("edit_provider", "gemini-cli")
    monkeypatch.setattr("talkies.daemon.cli_provider", lambda *_a, **_k: None)
    with pytest.raises(ValueError, match="isn't installed"):
        instance.set_option("edit_provider", "claude-cli")
    monkeypatch.setattr("talkies.daemon.cli_provider", lambda *_a, **_k: FakeCLI())
    assert instance.set_option("edit_provider", "claude-cli")["value"] == "claude-cli"
    assert load_config(config_dir() / "config.toml").behavior.edit_provider == "claude-cli"
    instance.set_option("edit_provider", "local")
    assert load_config(config_dir() / "config.toml").behavior.edit_provider == "local"


def test_command_mode_uses_the_chosen_cli_and_not_the_local_model(
    tmp_path: Path, monkeypatch
) -> None:
    instance = service(tmp_path, monkeypatch)
    cli = FakeCLI("Could you please send the document?")
    _use_cli(instance, monkeypatch, cli)
    instance.injector.copy_selection = lambda: "hey can u send the doc"
    instance.transcriber.transcribe = lambda _path: ("Make this more formal.", {})
    instance.handle({"command": "start", "mode": "command"})
    done = instance.handle({"command": "stop"})
    assert done["ok"] and done["text"] == "Could you please send the document?"
    assert instance.injector.value == "Could you please send the document?"
    assert cli.sent == [
        (
            COMMAND_SYSTEM,
            command_prompt("Make this more formal.", "hey can u send the doc"),
        )
    ]
    metadata = _metadata(instance, done["transcript_id"])
    assert (metadata["model"], metadata["server"], metadata["destination"]) == (
        "Claude",
        "Claude Code",
        "Anthropic",
    )


def test_a_chosen_cli_that_is_gone_is_never_replaced_by_another(
    tmp_path: Path, monkeypatch
) -> None:
    instance = service(tmp_path, monkeypatch)
    _use_cli(instance, monkeypatch, None)  # Claude Code uninstalled since it was chosen
    instance.injector.copy_selection = lambda: "draft"
    instance.transcriber.transcribe = lambda _path: ("Make this shorter.", {})
    instance.handle({"command": "start", "mode": "command"})
    done = instance.handle({"command": "stop"})
    assert done["ok"] is False and "isn't installed" in done["error"]
    assert instance.injector.value == ""

    # A dictation into an app with a rewrite goes in as spoken, and the pill says why.
    instance.config.transforms = {"Notes": "Make it tidy"}
    done = _dictate(instance, monkeypatch, "Lunch is at noon.")
    assert done["text"] == "Lunch is at noon."
    assert _metadata(instance, done["transcript_id"])["transform"]["fallback"] == (
        "Claude Code isn’t installed"
    )


def test_a_dictation_rewrite_by_a_cli_gets_the_cloud_timeout(tmp_path: Path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    seen = []

    class Timed(FakeCLI):
        def complete(self, system, prompt, *, timeout, gate=None):
            seen.append(timeout)
            return super().complete(system, prompt, timeout=timeout, gate=gate)

    _use_cli(instance, monkeypatch, Timed("Lunch’s at noon."))
    instance.config.transforms = {"Notes": "Make it tidy"}
    instance.config.behavior.cloud_edit_timeout_seconds = 12
    done = _dictate(instance, monkeypatch, "Lunch is at noon.")
    assert done["text"] == "Lunch’s at noon."
    assert 11 < seen[0] <= 12  # what is left of 12 s, not the local model's 4 s
    record = _metadata(instance, done["transcript_id"])["transform"]
    assert (record["model"], record["destination"]) == ("Claude", "Anthropic")


# --- Cancel -------------------------------------------------------------------------------------


def _in_background(work):
    result: list = []
    thread = threading.Thread(target=lambda: result.append(work()), daemon=True)
    thread.start()
    return thread, result


def test_cancel_stops_a_cli_rewrite_and_pastes_what_was_said(tmp_path: Path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    states: list[dict] = []
    monkeypatch.setattr("talkies.daemon.publish", states.append)
    cli = FakeCLI(block=True)
    _use_cli(instance, monkeypatch, cli)
    instance.config.transforms = {"Notes": "Make it tidy"}
    monkeypatch.setattr("talkies.daemon.window_app_name", lambda _target: "Notes")
    instance.transcriber.transcribe = lambda _path: ("Lunch is at noon.", {})
    instance.handle({"command": "start", "mode": "dictation"})
    thread, result = _in_background(lambda: instance.handle({"command": "stop"}))
    assert cli.started.wait(5)
    assert instance.status()["editing"] is True
    # The stop holds the operation lock; Cancel (the pill's, or talkies cancel) still reaches it.
    assert instance.handle({"command": "cancel"}) == {"ok": True, "cancelled": "edit"}
    thread.join(5)
    assert cli.killed.is_set()  # the CLI's run was killed, not left to finish
    done = result[0]
    assert done["ok"] and done["text"] == "Lunch is at noon."
    assert instance.injector.value == "Lunch is at noon."
    record = _metadata(instance, done["transcript_id"])["transform"]
    assert record["fallback"] == transforms.CANCELLED
    assert {"kind": "work", "message": "Rewriting with Claude", "detail": "Notes",
            "action": "cancel"} in states  # fmt: skip
    assert instance.status()["editing"] is False


def test_cancel_leaves_a_selection_as_it_was(tmp_path: Path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    cli = FakeCLI(block=True)
    _use_cli(instance, monkeypatch, cli)
    instance.injector.copy_selection = lambda: "draft text"
    thread, result = _in_background(
        lambda: instance.handle({"command": "transform", "name": "make it formal"})
    )
    assert cli.started.wait(5)
    instance.handle({"command": "cancel"})
    thread.join(5)
    assert result[0]["ok"] is False and result[0]["error"] == "Cancelled"
    assert instance.injector.value == ""  # nothing pasted over the selection
    assert instance.store.recent(5) == []


def test_cancel_before_the_text_is_sent_sends_nothing(tmp_path: Path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    with instance._editing("Rewriting", announce=False) as edit:
        assert instance.cancel_edit() is True
        with pytest.raises(ProviderError):
            edit.gate(lambda: None)
    # Once the edit is over (its caller gave up waiting), a CLI still starting sends nothing,
    # and one already running is stopped.
    killed: list[str] = []
    with instance._editing("Rewriting", announce=False) as edit:
        edit.gate(lambda: killed.append("running"))
    assert killed == ["running"]
    with pytest.raises(ProviderError):
        edit.gate(lambda: None)
    assert instance.cancel_edit() is False


def test_cancel_stops_every_edit_running(tmp_path: Path, monkeypatch) -> None:
    # A History retry alongside a transform: Cancel reaches both, and the first to finish
    # does not take Cancel away from the other.
    instance = service(tmp_path, monkeypatch)
    killed: list[str] = []
    with instance._editing("One", announce=False) as one:
        with instance._editing("Two", announce=False) as two:
            two.gate(lambda: killed.append("two"))()  # its CLI finished: released
        one.gate(lambda: killed.append("one"))
        assert instance.status()["editing"] is True
        assert instance.cancel_edit() is True
    assert killed == ["one"] and one.cancel.is_set()


def test_run_cancellable_returns_raises_times_out_and_cancels() -> None:
    assert transforms.run_cancellable(lambda: 3, timeout=1) == 3
    with pytest.raises(KeyError):
        transforms.run_cancellable(lambda: {}["x"], timeout=1)
    with pytest.raises(TimeoutError):
        transforms.run_cancellable(lambda: time.sleep(1), timeout=0.05)
    cancel = threading.Event()
    threading.Timer(0.05, cancel.set).start()
    with pytest.raises(transforms.EditCancelled):
        transforms.run_cancellable(lambda: time.sleep(1), timeout=5, cancel=cancel)


# --- what the model is asked --------------------------------------------------------------------


def test_a_transform_of_the_selection_asks_with_its_instruction(
    tmp_path: Path, monkeypatch
) -> None:
    instance = service(tmp_path, monkeypatch)
    asked = _local(monkeypatch, "```\nPlease send the report.\n```")
    monkeypatch.setattr("talkies.daemon.window_app_name", lambda _target: "Mail")
    instance.injector.copy_selection = lambda: "send report pls"
    done = instance.handle({"command": "transform", "name": "MAKE IT FORMAL"})
    assert done["ok"] and done["text"] == "Please send the report."  # the fence dropped
    instruction = instance.config.named_transforms["Make it formal"]
    assert asked == [(EDIT_SYSTEM, command_prompt(instruction, "send report pls"))]
    assert instance.injector.value == "Please send the report."
    assert instance.injector.same_target is True  # only into the app it was selected in
    row = instance.store.get(done["transcript_id"])
    metadata = json.loads(row["metadata_json"])
    assert row["mode"] == "command" and row["app_name"] == "Mail"
    assert metadata["transform_name"] == "Make it formal" and metadata["selection_chars"] == 15
    assert "guessed" not in metadata  # checked against the selection


@pytest.mark.parametrize("check", [True, False])
def test_a_transform_that_writes_something_new_is_recorded_as_unchecked(
    tmp_path: Path, monkeypatch, check: bool
) -> None:
    instance = service(tmp_path, monkeypatch)
    instance.config.behavior.check_edits = check
    instance.config.named_transforms["Reply"] = "Write a reply to this."
    _local(monkeypatch, "Thanks, Tuesday works for me.")
    instance.injector.copy_selection = lambda: "can we meet on tuesday"
    done = instance.handle({"command": "transform", "name": "Reply"})
    assert done["ok"] and done["text"] == "Thanks, Tuesday works for me."
    metadata = json.loads(instance.store.get(done["transcript_id"])["metadata_json"])
    # With the check off there is no guess that turned it off.
    assert metadata.get("guessed") == ("new" if check else None)


def test_a_selection_changed_meanwhile_is_not_replaced(tmp_path: Path, monkeypatch) -> None:
    # Paragraph A sent to the model, paragraph B selected before it answered: B stays, and
    # the rewrite of A goes on the clipboard.
    instance = service(tmp_path, monkeypatch)
    _local(monkeypatch, "Paragraph A, formally.")
    selections = iter(["paragraph a", "paragraph b"])
    instance.injector.copy_selection = lambda: next(selections)
    pasted: list[bool] = []
    inject = instance.injector.inject
    instance.injector.inject = lambda text, **kw: (pasted.append(kw["paste"]), inject(text, **kw))
    done = instance.handle({"command": "transform", "name": "Make it formal"})
    assert done["ok"] and done["status"] == "saved"
    assert pasted == [False]  # copied, not pasted over paragraph b


def test_a_transform_needs_a_selection_and_a_known_name(tmp_path: Path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    asked = _local(monkeypatch)
    instance.injector.copy_selection = lambda: None
    done = instance.handle({"command": "transform", "name": "Fix grammar"})
    assert done["ok"] is False and "Select some text first" in done["error"]
    done = instance.handle({"command": "transform", "name": "Translate to Klingon"})
    assert done["ok"] is False and "No transform called" in done["error"]
    assert asked == []


def test_holding_a_transform_rewrites_the_dictation(tmp_path: Path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    states: list[dict] = []
    monkeypatch.setattr("talkies.daemon.publish", states.append)
    asked = _local(monkeypatch, "We will meet on Tuesday.")
    instance.config.transforms = {"Notes": "never used: the held transform comes first"}
    done = _dictate(instance, monkeypatch, "um we'll meet tuesday", transform="fix grammar")
    assert done["text"] == "We will meet on Tuesday."
    instruction = instance.config.named_transforms["Fix grammar"]
    # Cleaned first (no "um"), then rewritten by the transform alone.
    prompt = command_prompt(instruction, "We'll meet tuesday", tag="dictation")
    assert asked == [(EDIT_SYSTEM, prompt)]
    record = _metadata(instance, done["transcript_id"])["transform"]
    assert record["kind"] == "transform" and record["name"] == "Fix grammar"
    assert record["original"] == "We'll meet tuesday"
    assert states[0]["kind"] == "live" and states[0]["message"] == "Fix grammar"
    assert states[-1]["detail"] == "Fix grammar"  # the done pill names it

    # Rewrite again (History) uses the transform, not the app's instruction.
    asked.clear()
    instance.transform_transcript(done["transcript_id"], "retry")
    assert asked[0][1].startswith(f"Instruction: {instruction}")


def test_polished_smooths_each_dictation_after_the_standard_cleanup(
    tmp_path: Path, monkeypatch
) -> None:
    instance = service(tmp_path, monkeypatch)
    asked = _local(monkeypatch, "We could try Thursday instead.")
    instance.set_option("cleanup_level", "polished")
    done = _dictate(instance, monkeypatch, "Um, we could try Thursday instead.")
    assert done["text"] == "We could try Thursday instead."
    said = "We could try Thursday instead."
    prompt = command_prompt(cleanup.POLISH_INSTRUCTION, said, tag="dictation")
    assert asked == [(TRANSFORM_SYSTEM, prompt)]
    record = _metadata(instance, done["transcript_id"])["transform"]
    assert record["kind"] == "polish"

    # An app's own rewrite is the one rewrite asked for.
    asked.clear()
    instance.config.transforms = {"Notes": "Make it tidy"}
    _dictate(instance, monkeypatch, "Lunch is at noon.")
    assert len(asked) == 1 and asked[0][1].startswith("Instruction: Make it tidy")


def test_polished_without_a_model_pastes_the_standard_cleanup(tmp_path: Path, monkeypatch) -> None:
    standard = service(tmp_path / "standard", monkeypatch)
    said = "Um, so the, the plan is, you know, first, ship. Second, rest."
    expected = _dictate(standard, monkeypatch, said)["text"]

    polished = service(tmp_path / "polished", monkeypatch)
    polished.set_option("cleanup_level", "polished")
    monkeypatch.setattr("talkies.daemon.find_model", lambda *_a, **_k: None)
    done = _dictate(polished, monkeypatch, said)
    assert done["text"] == expected
    assert _metadata(polished, done["transcript_id"])["transform"]["fallback"] == (
        transforms.NO_MODEL
    )


# --- cleanup levels -----------------------------------------------------------------------------


def test_each_level_is_a_set_of_the_existing_switches() -> None:
    assert set(cleanup.LEVEL_SWITCHES) == set(cleanup.LEVELS)
    for switches in cleanup.LEVEL_SWITCHES.values():
        assert set(switches) == set(cleanup.CLEANUP_SWITCHES)
    assert not any(cleanup.LEVEL_SWITCHES["none"].values())
    assert all(cleanup.LEVEL_SWITCHES["standard"].values())
    assert cleanup.LEVEL_SWITCHES["polished"] == cleanup.LEVEL_SWITCHES["standard"]
    light = {key for key, on in cleanup.LEVEL_SWITCHES["light"].items() if on}
    assert light == {"remove_fillers", "spell_vocabulary", "context_awareness"}


def test_todays_defaults_are_the_standard_level() -> None:
    # Pre-registered: Standard is exactly the switches as Talkies ships them.
    behavior = Config().behavior
    assert cleanup.switches_of(behavior) == cleanup.LEVEL_SWITCHES[cleanup.DEFAULT_LEVEL]
    assert cleanup.level_of(behavior) == "standard" and not cleanup.polishes(behavior)


def test_the_level_shown_follows_the_switches() -> None:
    behavior = Config().behavior
    behavior.backtrack = False
    assert cleanup.level_of(behavior) == "custom"  # an older config, one switch off
    for level in ("none", "light", "standard"):
        for key, on in cleanup.LEVEL_SWITCHES[level].items():
            setattr(behavior, key, on)
        assert cleanup.level_of(behavior) == level
    behavior.cleanup_level = "custom"
    assert cleanup.level_of(behavior) == "custom"  # chosen, though the switches match
    behavior.cleanup_level = "polished"
    assert cleanup.level_of(behavior) == "polished" and cleanup.polishes(behavior)
    behavior.remove_fillers = False  # changed in config.toml since
    assert cleanup.level_of(behavior) == "custom" and not cleanup.polishes(behavior)


def test_choosing_a_level_saves_its_switches_and_a_switch_makes_it_custom(
    tmp_path: Path, monkeypatch
) -> None:
    instance = service(tmp_path, monkeypatch)
    instance.set_option("cleanup_level", "light")
    saved = load_config(config_dir() / "config.toml").behavior
    assert cleanup.switches_of(saved) == cleanup.LEVEL_SWITCHES["light"]
    assert saved.cleanup_level == "light" and cleanup.level_of(saved) == "light"
    instance.set_option("backtrack", True)
    saved = load_config(config_dir() / "config.toml").behavior
    assert saved.cleanup_level == "custom" and saved.backtrack is True
    assert cleanup.level_of(instance.config.behavior) == "custom"
    instance.set_option("cleanup_level", "custom")  # keeps the switches as they are
    assert cleanup.switches_of(instance.config.behavior)["backtrack"] is True
    with pytest.raises(ValueError, match="Cleanup"):
        instance.set_option("cleanup_level", "extra-crispy")


def _text_test_strings() -> list[str]:
    """Every string in the repo's text tests (inputs and expected outputs alike): the
    dictations the pre-registered check runs through the whole pipeline."""

    tree = ast.parse((TESTS / "test_text.py").read_text(encoding="utf-8"))
    found = {
        node.value
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value.strip()
    }
    return sorted(found)


def _pasted(instance, monkeypatch, said: str, app: str) -> str:
    monkeypatch.setattr("talkies.daemon.window_app_name", lambda _target: app)
    instance.transcriber.transcribe = lambda _path: (said, {"model": "fake"})
    instance.injector.value = ""
    instance.handle({"command": "start", "mode": "dictation"})
    done = instance.handle({"command": "stop"})
    return f"{done.get('text')!r} {instance.injector.value!r} {done.get('status')}"


@pytest.mark.parametrize("level", ["none", "light", "standard"])
def test_each_level_cleans_exactly_as_its_switches_do(tmp_path: Path, monkeypatch, level) -> None:
    """Pre-registered: at a level, every dictation in the text tests is pasted byte for byte as
    the same switches set one by one paste it; at Standard, as Talkies' defaults paste it."""

    monkeypatch.setattr("talkies.daemon.publish", lambda _state: None)
    _no_local_model(monkeypatch)  # no model is asked anything below Polished
    # What becomes of the text later isn't compared, and watching it starts a program each time.
    monkeypatch.setattr("talkies.daemon.watch_field", lambda *_args, **_kwargs: None)
    by_switches = service(tmp_path / "switches", monkeypatch)
    if level != "standard":  # Standard: the defaults as they are, untouched
        for key, on in cleanup.LEVEL_SWITCHES[level].items():
            setattr(by_switches.config.behavior, key, on)
    by_level = service(tmp_path / "level", monkeypatch)
    by_level.set_option("cleanup_level", level)
    strings = _text_test_strings()
    assert len(strings) > 100
    for said in strings:
        for app in ("Notes", "Slack"):  # as said, and the casual style of messages
            assert _pasted(by_level, monkeypatch, said, app) == _pasted(
                by_switches, monkeypatch, said, app
            ), said


def test_ordinary_dictations_at_each_level(tmp_path: Path, monkeypatch) -> None:
    said = "Um, I think, you know, we should meet Tuesday, no, Wednesday."
    expected = {
        "none": "Um, I think, you know, we should meet Tuesday, no, Wednesday.",
        "light": "I think, you know, we should meet Tuesday, no, Wednesday.",
        "standard": "I think we should meet Wednesday.",
    }
    for level, text in expected.items():
        instance = service(tmp_path / level, monkeypatch)
        instance.set_option("cleanup_level", level)
        assert _dictate(instance, monkeypatch, said)["text"] == text, level


# --- transforms and their shortcuts -------------------------------------------------------------


def test_a_new_config_has_three_transforms_and_an_empty_table_none(tmp_path: Path) -> None:
    assert list(Config().named_transforms) == ["Fix grammar", "Make it formal", "Make it shorter"]
    path = tmp_path / "config.toml"
    path.write_text("[named_transforms]\n", encoding="utf-8")
    assert load_config(path).named_transforms == {}
    path.write_text(
        '[named_transforms]\n"Spanish" = "Translate to Spanish"\n'
        '[transform_keys]\n"Spanish" = "Control+Alt+s"\n"Gone" = "Control+Alt+g"\n',
        encoding="utf-8",
    )
    loaded = load_config(path)
    assert loaded.named_transforms == {"Spanish": "Translate to Spanish"}
    assert loaded.transform_keys == {"Spanish": "Control+Alt+s"}  # none for a missing transform


def test_transforms_are_added_renamed_given_keys_and_removed(tmp_path: Path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    instance.config.behavior.read_key = ""  # Read aloud has a shortcut of its own here
    given: list[dict] = []
    instance.hotkeys = type("Keys", (), {"set_shortcuts": lambda _self, keys: given.append(keys)})()
    instance.handle(
        {
            "command": "set_named_transform",
            "name": "  Spanish ",
            "instruction": "Translate to   Spanish",
            "key": "ctrl+alt+S",
        }
    )
    saved = load_config(config_dir() / "config.toml")
    assert saved.named_transforms["Spanish"] == "Translate to Spanish"
    assert saved.transform_keys == {"Spanish": "Control+Alt+s"}
    assert given[-1] == {"Spanish": "Control+Alt+s"}

    renamed = instance.handle(
        {
            "command": "set_named_transform",
            "name": "To Spanish",
            "instruction": "Translate to Spanish",
            "key": "Control_R+Alt_L+s",  # captured with sides: the same shortcut
            "previous": "spanish",
        }
    )
    assert renamed["ok"] and "Spanish" not in renamed["named_transforms"]
    assert renamed["transform_keys"] == {"To Spanish": "Control+Alt+s"}

    taken = instance.handle(
        {"command": "set_named_transform", "name": "Other", "instruction": "x", "key": "Alt+Ctrl+s"}
    )
    assert taken["ok"] is False and "To Spanish already has that shortcut" in taken["error"]
    clash = instance.handle(
        {"command": "set_named_transform", "name": "fix GRAMMAR", "instruction": "x", "adding": 1}
    )
    assert clash["ok"] is False and "already a transform" in clash["error"]

    instance.handle({"command": "remove_named_transform", "name": "to spanish"})
    saved = load_config(config_dir() / "config.toml")
    assert "To Spanish" not in saved.named_transforms and saved.transform_keys == {}
    assert given[-1] == {}
    gone = instance.handle({"command": "remove_named_transform", "name": "to spanish"})
    assert gone["ok"] is False


def test_the_status_lists_transforms_for_the_menu(tmp_path: Path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    instance.config.transform_keys = {"Fix grammar": "Control+Alt+g"}
    listed = instance.status()["transforms"]
    assert listed[0] == {"name": "Fix grammar", "key": "Control+Alt+g"}
    assert {"name": "Make it shorter", "key": ""} in listed


@pytest.mark.parametrize(
    ("typed", "expected"),
    [
        ("ctrl+alt+G", "Control+Alt+g"),
        ("Alt_R+Control_L+g", "Control+Alt+g"),
        ("cmd+shift+1", "Shift+Super+1"),
        ("Option+space", "Alt+space"),
        ("F13", "F13"),
        ("XF86Tools", "XF86Tools"),
    ],
)
def test_shortcuts_are_normalised(typed: str, expected: str) -> None:
    assert check_shortcut(typed) == expected


@pytest.mark.parametrize(
    ("typed", "why"),
    [
        ("g", "Add a modifier"),
        ("Control+Alt", "one other key"),
        ("Control+a+b", "one other key"),
        ("Fn+g", "can't be part"),
        ("Control+F18", "talk key"),  # the talk key's own key
        ("Control+Super+v", "Paste last transcript already has"),
        ("Control+Alt+@", "Invalid"),
    ],
)
def test_shortcuts_that_cannot_work_are_refused(typed: str, why: str) -> None:
    with pytest.raises(ValueError, match=why):
        check_shortcut(typed, hold_key="F18", taken={"Paste last transcript": "Control+Super+v"})
    with pytest.raises(ValueError, match="can't listen"):
        check_shortcut("Control+Alt+F21", known=lambda key: key != "F21")


def _keys(machine, *steps):
    """Feed (seconds, "+key" | "-key") steps; the actions emitted, with ticks between."""

    actions = []
    for when, step in steps:
        actions += [a.command for a in machine.tick(when)]
        kind = KEY_PRESS if step[0] == "+" else KEY_RELEASE
        actions += [a.command for a in machine.feed(KeyEvent(kind, step[1:], when))]
    return actions


def test_a_tap_rewrites_the_selection_and_a_hold_dictates() -> None:
    machine = ShortcutMachine({"Fix grammar": "Control+Alt+g"})
    tap = _keys(machine, (0, "+Control_L"), (0.01, "+Alt_R"), (0.05, "+g"), (0.15, "-g"),
                (0.2, "-Alt_R"), (0.2, "-Control_L"))  # fmt: skip
    assert tap == ["transform_tap:Fix grammar"]

    hold = _keys(machine, (1, "+Control_R"), (1, "+Alt_L"), (1.05, "+g"), (1.2, "+g"),
                 (1.5, "+g"), (3.0, "-Alt_L"), (3.0, "-g"), (3.1, "-Control_R"))  # fmt: skip
    # Auto-repeat presses change nothing; letting go of any part ends it.
    assert hold == ["transform_start:Fix grammar", "transform_stop:Fix grammar"]


def test_a_shortcut_needs_exactly_its_modifiers() -> None:
    machine = ShortcutMachine({"Fix grammar": "Control+Alt+g"})
    assert _keys(machine, (0, "+Control_L"), (0, "+Alt_L"), (0, "+Shift_L"), (0.1, "+g"),
                 (0.2, "-g")) == []  # fmt: skip
    machine = ShortcutMachine({"Fix grammar": "Control+Alt+g"})
    assert _keys(machine, (0, "+g"), (0.05, "-g"), (1, "+Alt_L"), (1.1, "+g"), (1.2, "-g")) == []


class Recorder(HotkeyListener):
    def __init__(self, **kwargs) -> None:
        self.commands: list[str] = []
        super().__init__(self.commands.append, **kwargs)

    def feed(self, kind: str, key: str, when: float) -> None:
        self._handle_event(KeyEvent(kind, key, when))
        with self._lock:
            actions = self.machine.tick(when) + self.shortcuts.tick(when)
        self._emit(actions)


def test_the_listener_runs_shortcuts_beside_the_talk_key() -> None:
    listener = Recorder(hold_key="Control_R", cancel_key="Escape")
    listener.set_shortcuts({"Make it formal": "Control+Alt+f"})
    # Right Ctrl is the talk key: as part of a shortcut, it starts no dictation.
    for when, kind, key in [
        (0.0, KEY_PRESS, "Control_R"),
        (0.05, KEY_PRESS, "Alt_L"),
        (0.08, KEY_PRESS, "f"),
        (0.9, KEY_RELEASE, "f"),
        (0.95, KEY_RELEASE, "Alt_L"),
        (1.0, KEY_RELEASE, "Control_R"),
    ]:
        listener.feed(kind, key, when)
    assert listener.commands == ["transform_start:Make it formal", "transform_stop:Make it formal"]

    # Esc while it listens cancels, and letting go then does nothing more.
    listener.commands.clear()
    for when, kind, key in [
        (5.0, KEY_PRESS, "Control_L"),
        (5.0, KEY_PRESS, "Alt_L"),
        (5.0, KEY_PRESS, "f"),
        (5.5, KEY_PRESS, "Escape"),
        (5.6, KEY_RELEASE, "f"),
    ]:
        listener.feed(kind, key, when)
    assert listener.commands == [
        "transform_start:Make it formal",
        "transform_cancel:Make it formal",
    ]
    assert not listener.recording

    # The talk key alone still dictates.
    listener.commands.clear()
    listener.feed(KEY_RELEASE, "Alt_L", 9.0)
    listener.feed(KEY_RELEASE, "Control_L", 9.0)
    listener.feed(KEY_PRESS, "Control_R", 10.0)
    listener.feed(KEY_RELEASE, "Control_R", 11.0)
    assert listener.commands == ["start", "stop"]


def test_the_mac_tap_swallows_a_transform_shortcut_with_its_modifiers() -> None:
    from talkies import macos

    keys = macos.shortcut_keys({"Fix grammar": "Control+Alt+g", "Odd": "Control+Alt+F25"})
    assert keys == {5: {macos._CONTROL_FLAG | macos._OPTION_FLAG}}  # F25: no keycode, skipped
    listener = macos.MacHotkeyListener(lambda _action: None, hold_key="Fn")
    listener.set_shortcuts({"Fix grammar": "Control+Alt+g"})
    both = macos._CONTROL_FLAG | macos._OPTION_FLAG
    assert listener._on_event(macos._KEY_DOWN, 5, both, False) is True  # Talkies', not the app's
    assert listener._on_event(macos._KEY_DOWN, 5, both, True) is True  # its repeats too
    assert listener._on_event(macos._KEY_UP, 5, both, False) is True
    queued = [listener._events.get_nowait() for _ in range(listener._events.qsize())]
    assert [(e.kind, e.key) for e in queued] == [(KEY_PRESS, "g"), (KEY_RELEASE, "g")]
    assert listener._on_event(macos._KEY_DOWN, 5, macos._CONTROL_FLAG, False) is False
    assert listener._on_event(macos._KEY_UP, 5, macos._CONTROL_FLAG, False) is False
    assert macos.mac_knows_key("g") and not macos.mac_knows_key("F25")
    # g held first, the modifiers added, then g repeats: the app has g, and keeps its repeats
    # and its key-up.
    assert listener._on_event(macos._KEY_DOWN, 5, 0, False) is False
    assert listener._on_event(macos._KEY_DOWN, 5, both, True) is False
    assert listener._on_event(macos._KEY_UP, 5, both, False) is False
    # With Fn held, Control+Option+G is another shortcut: the app's.
    listener._down_modifiers.add(macos._FN_KEYCODE)
    assert listener._on_event(macos._KEY_DOWN, 5, both | 0x00800000, False) is False


def test_the_daemon_turns_shortcut_actions_into_requests(tmp_path: Path, monkeypatch) -> None:
    from talkies import daemon

    requests: list[dict] = []
    handled = threading.Event()

    class Service:
        config = Config()

        def handle(self, request):
            requests.append(request)
            handled.set()
            return {"ok": True}

        begin = handle

    made: list = []

    class Listener:
        def __init__(self, callback, **_kwargs):
            made.append(callback)

    monkeypatch.setattr(daemon, "IS_MACOS", False)
    monkeypatch.setattr(daemon, "XInputHotkeyListener", Listener)
    monkeypatch.setenv("DISPLAY", ":1")
    monkeypatch.setenv("XDG_SESSION_TYPE", "x11")
    instance = daemon.Daemon.__new__(daemon.Daemon)
    instance.service = Service()
    instance._create_hotkey_listener()
    callback = made[0]
    callback("transform_start:Fix grammar")
    assert requests[-1] == {
        "command": "start",
        "mode": "dictation",
        "transform": "Fix grammar",
        "source": "hotkey",
    }
    for action, expected in (
        ("transform_tap:Fix grammar", {"command": "transform", "name": "Fix grammar"}),
        ("transform_stop:Fix grammar", {"command": "stop"}),
    ):
        handled.clear()
        callback(action)  # on a thread of its own: the model may take seconds
        assert handled.wait(5)
        assert {k: v for k, v in requests[-1].items() if k != "source"} == expected


def test_the_menus_list_transforms(monkeypatch) -> None:
    from talkies import macos_app

    status = {
        "ok": True,
        "state": "idle",
        "hold_key": "Fn",
        "transforms": [{"name": "Fix grammar", "key": ""}, {"name": "Make it formal", "key": ""}],
    }
    state = macos_app.menu_state(status, microphone="granted")
    items = {item.title: item for item in macos_app.menu_items(state, status)}
    submenu = items["Transform Selection"].submenu
    assert [(i.title, i.action, i.represented) for i in submenu] == [
        ("Fix grammar", "runTransform:", "Fix grammar"),
        ("Make it formal", "runTransform:", "Make it formal"),
    ]
    assert "Cancel Editing" not in items
    editing = {**status, "editing": True}
    items = macos_app.menu_items(macos_app.menu_state(editing), editing)
    assert "Cancel Editing" in [item.title for item in items]


def test_a_menu_transform_is_answered_at_once_and_runs_after(tmp_path: Path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    _local(monkeypatch, "The draft.")
    instance.injector.copy_selection = lambda: "teh draft"
    answer = instance.handle({"command": "transform", "name": "Fix grammar", "background": True})
    assert answer == {"ok": True, "working": True, "transform": "Fix grammar"}
    for _ in range(200):
        if instance.injector.value:
            break
        time.sleep(0.01)
    assert instance.injector.value == "The draft."


def test_the_settings_page_reads_and_changes_all_of_it(tmp_path: Path, monkeypatch) -> None:
    from test_dashboard import TOKEN, _read_json, _send_json

    from talkies.dashboard import start_dashboard

    monkeypatch.setattr(
        "talkies.dashboard.edit_provider_choices", lambda current: [{"id": "local"}]
    )
    instance = service(tmp_path, monkeypatch)
    handle = start_dashboard(instance, port=0, token=TOKEN)
    try:
        settings = _read_json(f"{handle.url}api/settings")["settings"]
        assert settings["edit_provider"] == "local"
        assert settings["edit_providers"] == [{"id": "local"}]
        assert settings["cleanup_level"] == "standard"
        assert settings["cleanup_switches"] == list(cleanup.CLEANUP_SWITCHES)
        assert settings["named_transforms"][0] == {
            "name": "Fix grammar",
            "instruction": Config().named_transforms["Fix grammar"],
            "key": "",
        }
        changed = _send_json(
            f"{handle.url}api/options", "POST", {"key": "cleanup_level", "value": "none"}
        )
        assert changed["settings"]["cleanup_level"] == "none"
        assert changed["settings"]["switches"]["remove_fillers"] is False
        added = _send_json(
            f"{handle.url}api/named-transforms",
            "POST",
            {"name": "Spanish", "instruction": "Translate to Spanish", "key": "ctrl+alt+s",
             "adding": True},
        )  # fmt: skip
        assert {"name": "Spanish", "instruction": "Translate to Spanish",
                "key": "Control+Alt+s"} in added["settings"]["named_transforms"]  # fmt: skip
        with pytest.raises(Exception, match="400"):
            _send_json(
                f"{handle.url}api/named-transforms",
                "POST",
                {"name": "Other", "instruction": "x", "key": "Control+Alt+s", "adding": True},
            )
        removed = _send_json(
            f"{handle.url}api/named-transforms", "POST", {"name": "Spanish", "instruction": None}
        )
        assert "Spanish" not in [t["name"] for t in removed["settings"]["named_transforms"]]
    finally:
        handle.shutdown()


def test_talkies_transform_runs_one_or_lists_them(monkeypatch, capsys) -> None:
    from talkies import cli

    sent: list[dict] = []

    def send(request, **_kwargs):
        sent.append(request)
        if request["command"] == "status":
            return {"ok": True, "transforms": [{"name": "Fix grammar", "key": "Control+Alt+g"}]}
        return {"ok": True, "working": True, "transform": "Fix grammar"}

    monkeypatch.setattr(cli, "send_request", send)
    assert cli.main(["transform", "fix", "grammar"]) == 0
    # In the background: the service stays free for `talkies cancel` meanwhile.
    assert sent[-1] == {"command": "transform", "name": "fix grammar", "background": True}
    assert capsys.readouterr().out.startswith("Rewriting the selection with Fix grammar: ")
    assert cli.main(["transform"]) == 0
    assert "Fix grammar  (Control+Alt+g)" in capsys.readouterr().out


def test_the_linux_top_bar_menu_runs_a_transform() -> None:
    from test_linux_tray import READY, click, labels, make_tray

    status = {**READY, "transforms": [{"name": "Fix grammar", "key": ""}]}
    _tray, bus, daemon, *_ = make_tray(status)
    assert "Transform Selection" in labels(bus)
    click(bus, "Fix grammar")
    assert daemon.requests[-1] == {
        "command": "transform",
        "name": "Fix grammar",
        "background": True,
    }


def test_a_refused_hold_leaves_the_running_recording_alone(tmp_path: Path, monkeypatch) -> None:
    # A transform's shortcut held during a meeting: the start is refused, and that press's
    # release (or Esc) must not then stop or cancel the meeting.
    from talkies import daemon

    class Service:
        config = Config()

        def begin(self, request):
            return {"ok": False, "error": "A meeting is recording"}

    made: list = []

    class Listener:
        def __init__(self, callback, **_kwargs):
            self.callback = callback
            self.shortcuts = hotkeys.ShortcutMachine({"Fix grammar": "Control+Alt+g"})
            made.append(self)

    monkeypatch.setattr(daemon, "IS_MACOS", False)
    monkeypatch.setattr(daemon, "XInputHotkeyListener", Listener)
    monkeypatch.setenv("DISPLAY", ":1")
    monkeypatch.setenv("XDG_SESSION_TYPE", "x11")
    instance = daemon.Daemon.__new__(daemon.Daemon)
    instance.service = Service()
    instance._create_hotkey_listener()
    machine = made[0].shortcuts
    for key in ("Control_L", "Alt_L", "g"):
        machine.feed(hotkeys.KeyEvent(hotkeys.KEY_PRESS, key, 0.0))
    started = machine.tick(1.0)
    assert [a.command for a in started] == ["transform_start:Fix grammar"]
    made[0].callback(started[0].command)
    assert machine.recording is False  # Esc is not taken as "cancel" for it
    released = machine.feed(hotkeys.KeyEvent(hotkeys.KEY_RELEASE, "g", 1.1))
    assert released == []
    # Start and release (or Esc) queued together: the refused start still sends nothing more.
    sent: list[dict] = []
    instance.service.begin = lambda request: (sent.append(request), {"ok": False})[1]
    for batch in (["transform_start:Fix grammar", "transform_stop:Fix grammar"],
                  ["transform_start:Fix grammar", "transform_cancel:Fix grammar"]):  # fmt: skip
        sent.clear()
        for action in batch:
            made[0].callback(action)
        time.sleep(0.05)
        assert [r["command"] for r in sent] == ["start"]


def test_pill_buttons_other_than_cancel_run_off_the_pills_thread(monkeypatch) -> None:
    from talkies import daemon

    seen: list[tuple[str, str]] = []
    done = threading.Event()

    class Service:
        def handle(self, request):
            seen.append((request["command"], threading.current_thread().name))
            if request["command"] == "stop":
                done.set()
            return {"ok": True}

        begin = handle

    instance = daemon.Daemon.__new__(daemon.Daemon)
    instance.service = Service()
    instance._pill_action("cancel")
    instance._pill_action("stop")
    assert done.wait(5)
    assert seen[0] == ("cancel", threading.current_thread().name)
    assert seen[1] == ("stop", "talkies-pill-action")


def test_a_shortcut_with_the_talk_keys_modifier_is_not_also_its_chord() -> None:
    # Control_R talks, and Control_R+Space would be hands-free: a transform on Control+Space
    # takes the Space, and no dictation starts.
    listener = Recorder(hold_key="Control_R", lock_key="space", cancel_key="Escape")
    listener.set_shortcuts({"Make it formal": "Control+space"})
    for when, kind, key in [
        (0.0, KEY_PRESS, "Control_R"),
        (0.05, KEY_PRESS, "space"),
        (0.1, KEY_RELEASE, "space"),
        (0.15, KEY_RELEASE, "Control_R"),
    ]:
        listener.feed(kind, key, when)
    assert listener.commands == ["transform_tap:Make it formal"]
    assert not listener.machine.locked


def test_changing_shortcuts_mid_hold_still_ends_the_hold() -> None:
    machine = ShortcutMachine({"Fix grammar": "Control+Alt+g"})
    pressed = _keys(machine, (0, "+Control_L"), (0, "+Alt_L"), (0.1, "+g"))
    assert pressed == []
    assert [a.command for a in machine.tick(1.0)] == ["transform_start:Fix grammar"]
    machine.set_shortcuts({"Fix grammar": "Control+Alt+h", "Other": "F8"})  # saved meanwhile
    assert machine.recording
    released = machine.feed(KeyEvent(KEY_RELEASE, "g", 1.5))
    assert [a.command for a in released] == ["transform_stop:Fix grammar"]


def test_fn_held_makes_another_shortcut() -> None:
    machine = ShortcutMachine({"Fix grammar": "Control+g"})
    assert _keys(machine, (0, "+Fn"), (0, "+Control_L"), (0.1, "+g"), (0.15, "-g")) == []


def test_a_shortcut_has_one_key_wherever_it_comes_from() -> None:
    with pytest.raises(ValueError):
        hotkeys._shortcut_parts("Control+f+g")
    machine = ShortcutMachine({"Bad": "Control+f+g", "Good": "Control+Alt+1"})
    assert machine.shortcuts == {"Good": "Alt+Control+1"}


def test_detecting_a_number_key_does_not_stop_the_listener() -> None:
    assert hotkeys.normalize_binding("Control_L+1") == "Control_L+1"
    listener = Recorder(hold_key="Control_R")
    listener._finish_capture("Control_L+not a key")
    assert listener.capture_status()["state"] == "timeout"


def test_shortcuts_from_config_toml_are_checked_like_settings(tmp_path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    instance.config.behavior.read_key = ""  # Read aloud has a shortcut of its own here
    instance.config.behavior.hold_key = "Control_R"
    instance.config.transform_keys = {
        "Fix grammar": "g",  # a letter alone: every g typed
        "Make it formal": "ctrl+alt+f",
        "Make it shorter": "Control+Alt+F",  # the same as the one before
    }
    applied: list[dict] = []
    instance.hotkeys = type(
        "Keys", (), {"set_shortcuts": lambda _self, keys: applied.append(keys)}
    )()
    instance._apply_transform_keys()
    assert applied == [{"Make it formal": "Control+Alt+f"}]
    assert instance.config.transform_keys == {"Make it formal": "Control+Alt+f"}


def test_the_talk_key_cannot_take_a_transforms_key(tmp_path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    instance.config.transform_keys = {"Make it formal": "F8"}
    instance.hotkeys = None
    with pytest.raises(ValueError, match="Make it formal uses that key"):
        instance.set_hotkey("F8")


def test_a_level_in_config_toml_sets_the_switches(tmp_path: Path) -> None:
    path = tmp_path / "config.toml"
    path.write_text('[behavior]\ncleanup_level = "none"\nremove_fillers = true\n')
    behavior = load_config(path).behavior
    assert cleanup.switches_of(behavior) == cleanup.LEVEL_SWITCHES["none"]
    assert cleanup.level_of(behavior) == "none"
    path.write_text('[behavior]\ncleanup_level = "custom"\nremove_fillers = false\n')
    behavior = load_config(path).behavior
    assert behavior.remove_fillers is False and behavior.remove_verbal_tics is True
    assert cleanup.level_of(behavior) == "custom"


def test_transforms_and_their_keys_are_saved_in_one_write(tmp_path: Path, monkeypatch) -> None:
    from talkies import config as config_module

    path = tmp_path / "config.toml"
    path.write_text(config_module.DEFAULT_CONFIG)
    writes: list[str] = []
    real = config_module._atomic_write_toml
    monkeypatch.setattr(
        config_module, "_atomic_write_toml", lambda p, text: (writes.append(text), real(p, text))
    )
    config_module.save_named_transforms(
        {"Spanish": "Translate to Spanish"}, {"Spanish": "F8"}, path
    )
    assert len(writes) == 1
    loaded = load_config(path)
    assert loaded.named_transforms == {"Spanish": "Translate to Spanish"}
    assert loaded.transform_keys == {"Spanish": "F8"}


def test_a_shortcut_pressed_while_dictating_leaves_the_talk_key_in_charge() -> None:
    # Dictating with Control_R; Control+G pressed; Control_R let go first: that is the stop.
    listener = Recorder(hold_key="Control_R", cancel_key="Escape")
    listener.set_shortcuts({"Fix grammar": "Control+g"})
    for when, kind, key in [
        (0.0, KEY_PRESS, "Control_R"),
        (0.5, KEY_RELEASE, "x"),  # time passes: the dictation has started
        (1.0, KEY_PRESS, "g"),
        (1.1, KEY_RELEASE, "Control_R"),
        (1.2, KEY_RELEASE, "g"),
    ]:
        listener.feed(kind, key, when)
    assert listener.commands == ["start", "stop"]


def test_esc_while_dictating_cancels_the_dictation_not_a_history_edit(
    tmp_path: Path, monkeypatch
) -> None:
    instance = service(tmp_path, monkeypatch)
    instance.handle({"command": "start", "mode": "dictation"})
    with instance._editing("Rewriting", announce=False) as edit:
        done = instance.handle({"command": "cancel"})
        assert done.get("cancelled") != "edit" and not edit.cancel.is_set()
    assert instance.active is None


def test_a_background_transform_is_refused_while_recording_and_cancellable_at_once(
    tmp_path: Path, monkeypatch
) -> None:
    instance = service(tmp_path, monkeypatch)
    asked = _local(monkeypatch)
    instance.handle({"command": "start", "mode": "dictation"})
    refused = instance.handle({"command": "transform", "name": "Fix grammar", "background": True})
    assert refused["ok"] is False and "Already recording" in refused["error"]
    instance.handle({"command": "cancel"})
    # Acknowledged, then cancelled while it is still reading the selection: nothing is asked.
    reading = threading.Event()
    cancelled = threading.Event()

    def slow_target():
        reading.set()
        assert cancelled.wait(5)
        return "window"

    instance.injector.capture_target = slow_target
    instance.injector.copy_selection = lambda: "some text"
    working = instance.handle({"command": "transform", "name": "Fix grammar", "background": True})
    assert working["working"] is True and instance.status()["editing"] is True
    assert reading.wait(5)
    assert instance.handle({"command": "cancel"}) == {"ok": True, "cancelled": "edit"}
    cancelled.set()
    for _ in range(100):
        if not instance.status()["editing"]:
            break
        time.sleep(0.02)
    assert asked == [] and instance.status()["editing"] is False


def test_command_mode_at_a_bare_cursor_does_not_replace_a_later_selection(
    tmp_path: Path, monkeypatch
) -> None:
    instance = service(tmp_path, monkeypatch)
    _local(monkeypatch, "A polite no.")
    instance.injector.copy_selection = lambda: None
    instance.transcriber.transcribe = lambda _p: ("write a polite no", {})
    instance.handle({"command": "start", "mode": "command"})
    instance.injector.copy_selection = lambda: "a paragraph selected meanwhile"
    pasted: list[bool] = []
    inject = instance.injector.inject
    instance.injector.inject = lambda text, **kw: (pasted.append(kw["paste"]), inject(text, **kw))
    done = instance.handle({"command": "stop"})
    assert done["text"] == "A polite no." and pasted == [False]


def test_custom_keeps_what_a_toml_level_set(tmp_path: Path, monkeypatch) -> None:
    # cleanup_level = "none" alone in config.toml: choosing Custom (or flipping one switch)
    # must not bring the other switches back on after a restart.
    instance = service(tmp_path, monkeypatch)
    path = config_dir() / "config.toml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('[behavior]\ncleanup_level = "none"\n')
    instance.config = load_config(path)
    instance.set_option("remove_fillers", True)
    behavior = load_config(path).behavior
    assert cleanup.level_of(behavior) == "custom"
    assert cleanup.switches_of(behavior) == {
        **cleanup.LEVEL_SWITCHES["none"],
        "remove_fillers": True,
    }


def test_a_transform_named_like_a_mac_shortcut_keeps_its_key(tmp_path: Path, monkeypatch) -> None:
    from talkies import macos

    instance = service(tmp_path, monkeypatch)
    monkeypatch.setattr("talkies.daemon.IS_MACOS", True)
    command = next(iter(macos.MAC_RESERVED_SHORTCUTS))
    with pytest.raises(ValueError, match="already has that shortcut"):
        instance._transform_key("F8", others={command: "F8"})


def test_transform_shortcuts_work_on_the_wayland_key_listener() -> None:
    # evdev names only the keys it needs: a shortcut's keys and modifiers are among them.
    from test_wayland import listener as evdev_listener

    captured: list[str] = []
    keys = evdev_listener(captured)
    keys.set_shortcuts({"Fix grammar": "Control+Alt+g"})
    keys.feed("kbd", 29, 1)  # KEY_LEFTCTRL
    keys.feed("kbd", 56, 1)  # KEY_LEFTALT
    keys.feed("kbd", 34, 1)  # KEY_G
    keys.feed("kbd", 34, 0)
    keys.feed("kbd", 56, 0)
    keys.feed("kbd", 29, 0)
    assert captured == ["transform_tap:Fix grammar"]
    # Other keys stay anonymous.
    assert keys.event_for(35, KEY_PRESS, 0.0).key != "h"


def test_rewriting_a_table_keeps_the_next_tables_comments_and_spacing(tmp_path: Path) -> None:
    from talkies import config as config_module

    path = tmp_path / "config.toml"
    path.write_text(config_module.DEFAULT_CONFIG)
    config_module._save_table("transforms", {"Slack": "Make it friendly"}, path)
    config_module.save_named_transforms(
        dict(config_module.DEFAULT_NAMED_TRANSFORMS), {"Make it formal": "Control+Alt+1"}, path
    )
    text = path.read_text()
    assert "# Transforms: select text and press a transform's shortcut" in text  # kept
    assert '"Make it formal" = "Control+Alt+1"\n\n[styles]' in text
    assert '"Slack" = "Make it friendly"\n\n# Transforms:' in text
    loaded = load_config(path)
    assert loaded.transforms == {"Slack": "Make it friendly"}
    assert loaded.transform_keys == {"Make it formal": "Control+Alt+1"}


def test_the_key_listener_says_why_when_xinput_stops(tmp_path: Path, caplog) -> None:
    # Another Talkies (or any client) already listening on the root window: xinput fails with
    # BadAccess, and the keys silently did nothing. Now it is in the log.
    script = tmp_path / "xinput"
    script.write_text("#!/bin/sh\necho 'X Error of failed request:  BadAccess (attempt to access "
                      "private resource denied)' >&2\nexit 1\n")  # fmt: skip
    script.chmod(0o755)
    listener = hotkeys.XInputHotkeyListener(lambda _a: None, hold_key="Alt_R",
                                            xinput_command=(str(script),))  # fmt: skip
    listener.trouble = lambda _words: listener.stop()  # else it would try again
    with caplog.at_level("WARNING"):
        listener.run_forever()
    said = " ".join(record.getMessage() for record in caplog.records)
    assert "xinput ended (X Error of failed request:  BadAccess" in said
    assert "often another Talkies" in said


def test_a_transform_is_logged_as_a_transform(tmp_path: Path, monkeypatch, caplog) -> None:
    instance = service(tmp_path, monkeypatch)
    _local(monkeypatch)
    instance.injector.copy_selection = lambda: None
    with caplog.at_level("INFO"):
        instance.handle({"command": "transform", "name": "Fix grammar", "source": "hotkey"})
    said = [record.getMessage() for record in caplog.records]
    assert "Transform requested: Fix grammar from hotkey" in said
    assert not any(line.startswith("Recording requested") for line in said)


# --- the check on a model's edit (edit_guard) ----------------------------------------------------


def test_a_transform_that_changes_a_fact_leaves_the_selection_alone(
    tmp_path: Path, monkeypatch
) -> None:
    instance = service(tmp_path, monkeypatch)
    states: list[dict] = []
    monkeypatch.setattr("talkies.daemon.publish", states.append)
    _local(monkeypatch, "Please deliver 15 boxes to Meera.")
    instance.injector.copy_selection = lambda: "send 50 boxes to Meera"
    done = instance.handle({"command": "transform", "name": "Make it formal"})
    assert done["ok"] is False and done["status"] == "held"
    assert done["error"].startswith("Kept your words: The edit lost “50”")
    assert not instance.injector.value  # nothing pasted, nothing on the clipboard
    assert states[-1] == {
        "kind": "quiet",
        "message": "Kept your words",
        "detail": "The edit lost “50”",
    }
    # The model's version is in History, with why; the selection itself is not kept.
    row = instance.store.get(done["transcript_id"])
    metadata = json.loads(row["metadata_json"])
    assert row["text"] == "Please deliver 15 boxes to Meera." and row["status"] == "saved"
    assert metadata["guard"]["code"] == "number" and "50 boxes" not in row["metadata_json"]


@pytest.mark.parametrize("broken", ["contract_for", "unmarked", "check"])
@pytest.mark.parametrize("how", ["transform", "command"])
def test_a_check_that_fails_leaves_the_selection_alone_and_says_so(
    tmp_path: Path, monkeypatch, how, broken
) -> None:
    instance = service(tmp_path, monkeypatch)
    states: list[dict] = []
    monkeypatch.setattr("talkies.daemon.publish", states.append)
    instance.injector.copy_selection = lambda: "hey send it"
    _local(monkeypatch, "Please send it.")

    def fail(*_args, **_kwargs):
        raise RuntimeError("the words of the selection")

    monkeypatch.setattr(edit_guard, broken, fail)
    if broken == "contract_for":  # also called to build the prompt
        monkeypatch.setattr("talkies.daemon.contract_for", fail)

    def run():
        if how == "transform":
            return instance.handle({"command": "transform", "name": "Make it formal"})
        instance.transcriber.transcribe = lambda _path: ("Make it formal.", {})
        instance.handle({"command": "start", "mode": "command"})
        return instance.handle({"command": "stop"})

    done = run()
    assert done["ok"] is False and done["status"] == "held" and instance.injector.value == ""
    assert edit_guard.UNCHECKED.reason in done["error"]
    assert (states[-1]["message"], states[-1]["detail"]) == (
        edit_guard.KEPT,
        edit_guard.UNCHECKED.reason,
    )
    assert instance.store.get(done["transcript_id"])["text"] == "Please send it."  # in History
    # With the check off, its failure stops nothing.
    instance.config.behavior.check_edits = False
    done = run()
    assert done["ok"] and instance.injector.value == "Please send it."


def test_command_mode_holds_back_an_answer_to_the_selection(tmp_path: Path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    asked = _local(monkeypatch, "The library opens at 9 on Saturdays.")
    instance.injector.copy_selection = lambda: "when does the library open on saturdays"
    instance.transcriber.transcribe = lambda _path: ("Fix the grammar.", {})
    instance.handle({"command": "start", "mode": "command"})
    done = instance.handle({"command": "stop"})
    assert done["ok"] is False and done["status"] == "held" and done["state"] == "idle"
    assert not instance.injector.value and "Do not answer it" in asked[-1][1]

    # Asked to answer it, the model may; and with the check off, it may do anything.
    instance.transcriber.transcribe = lambda _path: ("Answer this question.", {})
    instance.handle({"command": "start", "mode": "command"})
    assert instance.handle({"command": "stop"})["ok"] is True
    assert "Do not answer it" not in asked[-1][1]
    instance.set_option("check_edits", False)
    instance.transcriber.transcribe = lambda _path: ("Fix the grammar.", {})
    instance.handle({"command": "start", "mode": "command"})
    assert instance.handle({"command": "stop"})["ok"] is True


def test_a_private_dictation_is_rewritten_again_only_on_this_computer(
    tmp_path: Path, monkeypatch
) -> None:
    instance = service(tmp_path, monkeypatch)
    cli = FakeCLI("Please send the file.")
    _use_cli(instance, monkeypatch, cli)
    instance.config.transforms = {"Mail": "Make it formal"}
    number = _dictate(instance, monkeypatch, "send me the file", app="Mail")["transcript_id"]
    again = {"command": "transform_transcript", "transcript_id": number, "action": "retry"}
    private = {"command": "set_private", "transcript_id": number, "private": True}
    assert instance.handle(private)["ok"] and len(cli.sent) == 1
    refused = instance.handle(again)
    assert not refused["ok"] and "only a model on this computer" in refused["error"]
    assert len(cli.sent) == 1

    # Made private while the program was starting: it is asked again as the words would leave.
    assert instance.handle({**private, "private": False})["ok"]
    complete = cli.complete

    def slow(*args, **options):
        instance.handle(private)
        return complete(*args, **options)

    cli.complete = slow
    refused = instance.handle(again)
    assert not refused["ok"] and "only a model on this computer" in refused["error"]
    assert len(cli.sent) == 1

    instance.config.behavior.edit_provider = "local"
    asked = _local(monkeypatch, "Kindly send the file.")
    assert instance.handle(again)["text"] == "Kindly send the file." and len(asked) == 1
