"""Shadow cleanup (shadow.py): a second editor's version of each pasted dictation, written in the
background and kept beside it, never pasted. What it is asked, word for word; how its answer is
compared and kept; the queue; what it never sees (private dictations, meetings); llama-server;
and the export for judging offline."""

from __future__ import annotations

import json
import stat
import threading
import time
import tomllib
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from test_service import service

from talkies import cli, shadow
from talkies.config import DEFAULT_CONFIG, Config, load_config
from talkies.llm import ProviderError
from talkies.store import TranscriptStore
from talkies.writeup import LocalModel

LOCAL = LocalModel("Ollama", "http://127.0.0.1:11434/v1", "qwen3")
HEARD = "send it on tuesday no wednesday"
PASTED = "Send it on Wednesday."


# --- what the shadow is asked -------------------------------------------------------------------


def test_the_prompt_is_the_one_the_editor_was_trained_on_byte_for_byte() -> None:
    assert shadow.SHADOW_SYSTEM == (
        "You get what the speech recognizer heard and Talkies' cleaned draft of it. Return the "
        "final text: the draft, changed only where the speaker clearly meant something else (a "
        "self-correction, a spoken command, an obvious recognition slip). What was heard shows "
        "cues the draft may have lost. Keep every name, number and negation. If the draft is "
        "right, return it unchanged. Return only the text."
    )
    assert (
        shadow.shadow_prompt("um hi there", "Hi there.")
        == "Heard:\num hi there\n\nDraft:\nHi there."
    )
    # Nothing is trimmed or added: the texts go in exactly as kept.
    assert shadow.shadow_prompt(" a\n", "b ") == "Heard:\n a\n\n\nDraft:\nb "


def test_same_words_ignores_case_and_punctuation_but_not_words() -> None:
    assert shadow.same_words("Send it on Wednesday.", "send it, on wednesday")
    assert shadow.same_words("Don't go!", "dont go")
    assert shadow.same_words("Hello —  world", "hello world")
    assert not shadow.same_words("Do not approve", "Approve")
    assert not shadow.same_words("Send it on Wednesday", "Send it on Tuesday")
    assert not shadow.same_words("a b", "b a")


def test_an_answer_loses_its_thinking_and_blank_lines_and_nothing_else() -> None:
    assert shadow.clean_answer("\n\nSend it.\n  \n") == "Send it."
    assert shadow.clean_answer("<think>\n\n</think>\n\nSend it.") == "Send it."
    assert shadow.clean_answer("  First line\n\nSecond  ") == "  First line\n\nSecond  "
    for empty in ("", "\n \n", "<think>hmm</think>"):
        with pytest.raises(ProviderError):
            shadow.clean_answer(empty)


def test_an_answer_far_longer_than_the_draft_counts_as_cut_short() -> None:
    draft = "x" * 100
    assert shadow.clean_answer("y" * 500, draft) == "y" * 500  # 3 × 100 + 200: still kept
    with pytest.raises(shadow.Truncated):
        shadow.clean_answer("y" * 501, draft)


def test_a_gguf_file_is_named_without_its_folder() -> None:
    assert shadow.model_label("editor", "/home/someone/models/editor-q4.gguf") == "editor-q4.gguf"
    assert shadow.model_label("local", "qwen3") == "qwen3"


# --- settings -----------------------------------------------------------------------------------


def test_shadow_cleanup_is_off_until_chosen_and_an_unknown_one_is_off(tmp_path: Path) -> None:
    assert Config().behavior.shadow_provider == ""
    assert Config().behavior.shadow_model == ""
    assert load_config(tmp_path / "missing.toml").behavior.shadow_provider == ""
    behavior = tomllib.loads(DEFAULT_CONFIG)["behavior"]
    assert (behavior["shadow_provider"], behavior["shadow_model"]) == ("", "")
    path = tmp_path / "config.toml"
    path.write_text('[behavior]\nshadow_provider = "editor"\nshadow_model = "/m/editor.gguf"\n')
    loaded = load_config(path).behavior
    assert (loaded.shadow_provider, loaded.shadow_model) == ("editor", "/m/editor.gguf")
    for unknown in ('"gemini"', '"claude-cli"', "true"):
        path.write_text(f"[behavior]\nshadow_provider = {unknown}\nshadow_model = 3\n")
        loaded = load_config(path).behavior
        assert (loaded.shadow_provider, loaded.shadow_model) == ("", "")


def test_choosing_the_shadow_is_checked_and_saved(tmp_path: Path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    with pytest.raises(ValueError, match="Shadow cleanup"):
        instance.set_option("shadow_provider", "gemini")
    monkeypatch.setattr("talkies.daemon.cli_provider", lambda *_a, **_k: None)
    with pytest.raises(ValueError, match="claude isn't installed"):
        instance.set_option("shadow_provider", "claude")
    monkeypatch.setattr("talkies.shadow.find_cli", lambda _name: None)
    with pytest.raises(ValueError, match="llama-server isn't installed"):
        instance.set_option("shadow_provider", "editor")
    monkeypatch.setattr("talkies.shadow.find_cli", lambda name: f"/usr/local/bin/{name}")
    assert instance.set_option("shadow_provider", "editor")["value"] == "editor"
    assert instance.set_option("shadow_model", " /models/editor.gguf ")["value"] == (
        "/models/editor.gguf"
    )
    saved = load_config().behavior
    assert (saved.shadow_provider, saved.shadow_model) == ("editor", "/models/editor.gguf")
    assert instance.set_option("shadow_provider", "")["value"] == ""
    assert load_config().behavior.shadow_provider == ""


def test_settings_offer_the_editor_and_say_what_a_cli_sends() -> None:
    nothing = shadow.provider_choices(find=lambda _name: None)
    assert [(c["id"], c.get("installed")) for c in nothing] == [
        ("", None),
        ("editor", False),
        ("local", None),
    ]
    both = shadow.provider_choices(find=lambda name: f"/opt/homebrew/bin/{name}")
    assert [c["id"] for c in both] == ["", "editor", "local", "claude", "codex"]
    assert both[1]["installed"] is True and "experimental" in both[1]["label"]
    for choice, company in ((both[3], "Anthropic"), (both[4], "OpenAI")):
        assert f"Each dictation you paste is sent to {company}" in choice["consent"]
        assert "Private dictations never are" in choice["consent"]
    assert "could act on this computer first" in both[4]["consent"]
    # The chosen CLI stays listed once uninstalled, so Settings can say so.
    gone = shadow.provider_choices("codex", find=lambda _name: None)
    assert [(c["id"], c.get("installed")) for c in gone][-1] == ("codex", False)


# --- the queue ----------------------------------------------------------------------------------


class Blocking:
    """A shadow editor that answers only when told to."""

    def __init__(self) -> None:
        self.release = threading.Event()
        self.started = threading.Event()
        self.asked: list[str] = []

    def __call__(self, prompt: str) -> str:
        self.asked.append(prompt)
        self.started.set()
        assert self.release.wait(10)
        return prompt.rsplit("\n", 1)[-1]  # the draft back, unchanged


def _store(tmp_path: Path) -> TranscriptStore:
    return TranscriptStore(tmp_path / "history.sqlite3")


def _dictation(store: TranscriptStore, text: str = PASTED, **metadata: object) -> int:
    return store.save(
        mode="dictation",
        text=text,
        audio_path=None,
        note_path=None,
        metadata=dict(metadata),
        status="pasted",
        raw_text=HEARD,
        app_name="Notes",
    )


def _worker(tmp_path: Path, editor, provider: str = "local", **kwargs):
    store = _store(tmp_path)
    behavior = SimpleNamespace(
        shadow_provider=provider, shadow_model="", notes_model_url="", shadow_llama_server=""
    )
    worker = shadow.ShadowCleanup(store, lambda: behavior, **kwargs)
    worker._editor_for = lambda job: ("fake-model", editor)  # noqa: SLF001
    return store, behavior, worker


def test_one_dictation_at_a_time_and_the_oldest_waiting_is_dropped(tmp_path: Path) -> None:
    editor = Blocking()
    store, _behavior, worker = _worker(tmp_path, editor)
    ids = [_dictation(store, f"Draft {n}.") for n in range(5)]
    assert worker.submit(ids[0], HEARD, "Draft 0.")
    assert editor.started.wait(5)  # the first is being asked
    for n in range(1, 5):
        assert worker.submit(ids[n], HEARD, f"Draft {n}.")
    assert (worker.pending, worker.dropped, worker.running) == (2, 2, ids[0])
    editor.release.set()
    assert worker.wait()
    # The first, then the two newest; the two in between were dropped unasked.
    assert [prompt.rsplit("\n", 1)[-1] for prompt in editor.asked] == [
        "Draft 0.",
        "Draft 3.",
        "Draft 4.",
    ]
    kept = [json.loads(store.get(i)["metadata_json"]).get("shadow") for i in ids]
    assert [record is not None for record in kept] == [True, False, False, True, True]
    assert worker.snapshot() == {
        "provider": "local",
        "pending": 0,
        "working": False,
        "dropped": 2,
        "editor_running": False,
    }


def test_nothing_is_queued_when_off_private_or_not_a_dictation(tmp_path: Path) -> None:
    editor = Blocking()
    store, behavior, worker = _worker(tmp_path, editor)
    transcript = _dictation(store)
    assert not worker.submit(transcript, HEARD, PASTED, private=True)
    assert not worker.submit(transcript, HEARD, PASTED, mode="meeting")
    assert not worker.submit(transcript, HEARD, PASTED, mode="note")
    assert not worker.submit(transcript, HEARD, "  ")
    behavior.shadow_provider = ""
    assert not worker.submit(transcript, HEARD, PASTED)
    assert worker._worker is None  # noqa: SLF001 - no thread was ever started


def test_a_dictation_made_private_or_discarded_meanwhile_keeps_nothing(tmp_path: Path) -> None:
    store, _behavior, worker = _worker(tmp_path, lambda _prompt: "Send it Wednesday.")
    private = _dictation(store, private=True)
    discarded = _dictation(store)
    store.set_status(discarded, "cancelled")
    for transcript in (private, discarded):
        assert worker.run(shadow.Job(transcript, HEARD, PASTED, "local", "")) is None
        assert "shadow" not in json.loads(store.get(transcript)["metadata_json"])
    assert worker.run(shadow.Job(9999, HEARD, PASTED, "local", "")) is None  # deleted


def test_an_error_is_recorded_and_never_raised(tmp_path: Path) -> None:
    def fail(_prompt: str) -> str:
        raise ProviderError("No local model is running (Ollama, LM Studio)")

    store, _behavior, worker = _worker(tmp_path, fail)
    transcript = _dictation(store)
    record = worker.run(shadow.Job(transcript, HEARD, PASTED, "local", ""))
    assert record["error"] == "No local model is running (Ollama, LM Studio)"
    assert "text" not in record and "same" not in record
    assert json.loads(store.get(transcript)["metadata_json"])["shadow"] == record


def test_a_runaway_answer_is_kept_as_no_version_at_all(tmp_path: Path) -> None:
    store, _behavior, worker = _worker(tmp_path, lambda _prompt: "Send it. " * 200)
    transcript = _dictation(store)
    record = worker.run(shadow.Job(transcript, HEARD, PASTED, "local", ""))
    assert (record["error"], record["text"]) == ("truncated", None)
    assert "same" not in record
    # Neither compared nor different: a failure.
    since = (datetime.now().astimezone() - timedelta(days=1)).isoformat()
    assert store.shadow_counts(since) == {"compared": 0, "different": 0, "failed": 1, "held": 0}


# --- in the service -----------------------------------------------------------------------------


def _local_shadow(monkeypatch, answer: str = "Send it on Wednesday.") -> list[tuple]:
    asked: list[tuple] = []

    def chat(local, system, prompt, **kwargs):
        asked.append((local, system, prompt, kwargs))
        return answer

    monkeypatch.setattr("talkies.shadow.find_model", lambda *_a, **_k: LOCAL)
    monkeypatch.setattr("talkies.shadow.chat", chat)
    return asked


def _dictate(instance, monkeypatch, said: str, *, mode: str = "dictation", private: bool = False):
    monkeypatch.setattr("talkies.daemon.window_app_name", lambda _target: "Notes")
    instance.transcriber.transcribe = lambda _path: (said, {"model": "fake"})
    instance.handle({"command": "start", "mode": mode})
    if private:
        instance.active.private = True
    return instance.handle({"command": "stop"})


def test_a_pasted_dictation_gets_a_shadow_version_beside_it(tmp_path: Path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    instance.config.behavior.shadow_provider = "local"
    asked = _local_shadow(monkeypatch, "Send it on Wednesday!")
    result = _dictate(instance, monkeypatch, "send it on wednesday")
    assert instance.injector.value == result["text"]  # pasted as ever
    assert instance.shadow.wait()
    (local, system, prompt, kwargs) = asked[0]
    assert system == shadow.SHADOW_SYSTEM
    row = instance.store.get(result["transcript_id"])
    assert prompt == f"Heard:\n{row['raw_text']}\n\nDraft:\n{row['text']}"
    assert kwargs["temperature"] == 0
    record = json.loads(row["metadata_json"])["shadow"]
    assert set(record) == {"provider", "model", "pasted", "text", "seconds", "at", "same"}
    assert record["pasted"] == row["text"]
    assert (record["provider"], record["model"], record["text"]) == (
        "local",
        "qwen3",
        "Send it on Wednesday!",
    )
    assert record["same"] is True and record["seconds"] >= 0
    assert datetime.fromisoformat(record["at"]).tzinfo is not None
    assert row["text"] == result["text"]  # the dictation itself is untouched
    stats = instance.handle({"command": "shadow_stats"})
    assert (stats["ok"], stats["compared"], stats["different"], stats["days"]) == (True, 1, 0, 7)
    assert instance.status()["shadow"]["provider"] == "local"


def test_a_different_version_is_marked_so(tmp_path: Path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    instance.config.behavior.shadow_provider = "local"
    _local_shadow(monkeypatch, "Send it on Thursday.")
    result = _dictate(instance, monkeypatch, "send it on wednesday")
    assert instance.shadow.wait()
    record = json.loads(instance.store.get(result["transcript_id"])["metadata_json"])["shadow"]
    assert record["same"] is False
    # Talkies' own check would not have pasted it, and says why.
    assert record["guard"]["code"] == "date"
    stats = instance.handle({"command": "shadow_stats"})
    assert (stats["different"], stats["held"]) == (1, 1)


def test_a_version_the_check_would_paste_is_not_counted_as_held(
    tmp_path: Path, monkeypatch
) -> None:
    instance = service(tmp_path, monkeypatch)
    instance.config.behavior.shadow_provider = "local"
    _local_shadow(monkeypatch, "I'll send it on Wednesday.")
    result = _dictate(instance, monkeypatch, "I will send it on wednesday")
    assert instance.shadow.wait()
    record = json.loads(instance.store.get(result["transcript_id"])["metadata_json"])["shadow"]
    assert record["same"] is False and "guard" not in record
    assert instance.handle({"command": "shadow_stats"})["held"] == 0


def test_the_paste_never_waits_for_the_shadow(tmp_path: Path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    instance.config.behavior.shadow_provider = "local"
    release = threading.Event()

    def slow(*_args, **_kwargs):
        assert release.wait(10)
        return "Later."

    monkeypatch.setattr("talkies.shadow.find_model", lambda *_a, **_k: LOCAL)
    monkeypatch.setattr("talkies.shadow.chat", slow)
    started = time.monotonic()
    result = _dictate(instance, monkeypatch, "hello there")
    assert time.monotonic() - started < 5
    assert result["status"] == "pasted" and instance.injector.value == result["text"]
    release.set()
    assert instance.shadow.wait()


def test_private_dictations_and_meetings_are_never_shadowed(tmp_path: Path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    instance.config.behavior.shadow_provider = "local"
    asked = _local_shadow(monkeypatch)
    private = _dictate(instance, monkeypatch, "my secret", private=True)
    meeting = _dictate(instance, monkeypatch, "we agreed on friday", mode="meeting")
    note = _dictate(instance, monkeypatch, "remember the milk", mode="note")
    assert instance.shadow.wait()
    assert asked == []
    for result in (private, meeting, note):
        metadata = json.loads(instance.store.get(result["transcript_id"])["metadata_json"])
        assert "shadow" not in metadata


def test_a_cancelled_dictation_is_not_shadowed(tmp_path: Path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    instance.config.behavior.shadow_provider = "local"
    asked = _local_shadow(monkeypatch)
    instance.handle({"command": "start", "mode": "dictation"})
    instance.handle({"command": "cancel"})
    assert instance.shadow.wait() and asked == []


def test_the_local_servers_length_stop_counts_as_cut_short(tmp_path: Path, monkeypatch) -> None:
    def chat(_local, _system, _prompt, *, finish_reasons, **_kwargs):
        finish_reasons.append("length")
        return "Send it on"

    monkeypatch.setattr("talkies.shadow.find_model", lambda *_a, **_k: LOCAL)
    monkeypatch.setattr("talkies.shadow.chat", chat)
    store = _store(tmp_path)
    behavior = SimpleNamespace(shadow_provider="local", shadow_model="", notes_model_url="")
    worker = shadow.ShadowCleanup(store, lambda: behavior)
    record = worker.run(shadow.Job(_dictation(store), HEARD, PASTED, "local", ""))
    assert (record["error"], record["text"], record["model"]) == ("truncated", None, "qwen3")


def test_the_chat_reports_why_the_local_model_stopped() -> None:
    from talkies.writeup import chat

    reply = {"choices": [{"message": {"content": "Send it"}, "finish_reason": "length"}]}
    finished: list[str] = []
    assert chat(LOCAL, "s", "p", fetch=lambda _r, _t: reply, finish_reasons=finished) == "Send it"
    assert finished == ["length"]


def test_a_cli_is_asked_through_its_gate_and_named_by_its_model(tmp_path: Path, monkeypatch):
    class FakeCLI:
        name, program, company, model = "Claude", "Claude Code", "Anthropic", "sonnet"

        def __init__(self) -> None:
            self.sent: list[tuple] = []

        def complete(self, system, prompt, *, timeout, gate=None):
            release = gate(lambda: None)
            self.sent.append((system, prompt, timeout))
            release()
            return "Send it on Wednesday."

    fake = FakeCLI()
    chosen: list[tuple] = []

    def provider(provider_id, *, model=""):
        chosen.append((provider_id, model))
        return fake

    monkeypatch.setattr("talkies.shadow.cli_provider", provider)
    store = _store(tmp_path)
    behavior = SimpleNamespace(shadow_provider="claude", shadow_model="", notes_model_url="")
    worker = shadow.ShadowCleanup(store, lambda: behavior)
    transcript = _dictation(store)
    record = worker.run(shadow.Job(transcript, HEARD, PASTED, "claude", "haiku"))
    assert chosen == [("claude-cli", "haiku")]
    assert fake.sent == [(shadow.SHADOW_SYSTEM, shadow.shadow_prompt(HEARD, PASTED), 60.0)]
    assert (record["model"], record["same"]) == ("sonnet", True)
    # Made private just as the CLI starts: the gate stops it, and nothing is kept.
    store.update_metadata(transcript, {"private": True})
    assert worker.run(shadow.Job(transcript, HEARD, PASTED, "claude", "")) is None
    monkeypatch.setattr("talkies.shadow.cli_provider", lambda *_a, **_k: None)
    other = _dictation(store)
    record = worker.run(shadow.Job(other, HEARD, PASTED, "codex", ""))
    assert record["error"] == "Codex isn't installed"


# --- llama-server -------------------------------------------------------------------------------


class FakeProcess:
    pid = 0

    def __init__(self, argv, **kwargs) -> None:
        self.argv, self.kwargs = argv, kwargs
        self.returncode = None
        self.terminated = False

    def poll(self):
        return self.returncode

    def terminate(self) -> None:
        self.terminated = True
        self.returncode = -15

    def kill(self) -> None:
        self.returncode = -9

    def wait(self, timeout=None):
        return self.returncode


class FakeServer:
    """llama-server's HTTP answers, and what it was asked."""

    def __init__(self, answer: str = "Send it on Wednesday.", finish: str = "stop") -> None:
        self.answer, self.finish = answer, finish
        self.requests: list[tuple[str, dict | None]] = []
        self.processes: list[FakeProcess] = []

    def popen(self, argv, **kwargs) -> FakeProcess:
        process = FakeProcess(argv, **kwargs)
        self.processes.append(process)
        return process

    def fetch(self, request, _timeout):
        body = json.loads(request.data) if request.data else None
        self.requests.append((request.full_url, body))
        if request.full_url.endswith("/health"):
            return {"status": "ok"}
        if request.full_url.endswith("/tokenize"):
            return {"tokens": list(range(5))}
        message = {"role": "assistant", "content": self.answer}
        return {"choices": [{"message": message, "finish_reason": self.finish}]}


def _editor(tmp_path: Path, server: FakeServer, clock=None) -> shadow.EditorServer:
    model = tmp_path / "editor-q4.gguf"
    model.write_bytes(b"GGUF")
    return shadow.EditorServer(
        str(model),
        "/opt/homebrew/bin/llama-server",
        popen=server.popen,
        fetch=server.fetch,
        clock=clock or time.monotonic,
        port=lambda: 49152,
    )


def test_the_editor_is_started_on_loopback_and_asked_as_trained(tmp_path: Path) -> None:
    server = FakeServer()
    editor = _editor(tmp_path, server)
    answer = editor.complete("system", "prompt", draft="Send it.", timeout=30)
    assert answer == "Send it on Wednesday."
    (process,) = server.processes
    assert process.argv[:3] == ["/opt/homebrew/bin/llama-server", "-m", editor.model]
    assert process.argv[3:7] == ["--host", "127.0.0.1", "--port", "49152"]
    assert "--jinja" in process.argv and process.kwargs["start_new_session"] is True
    urls = [url for url, _body in server.requests]
    assert urls == [
        "http://127.0.0.1:49152/health",
        "http://127.0.0.1:49152/tokenize",
        "http://127.0.0.1:49152/v1/chat/completions",
    ]
    body = server.requests[-1][1]
    assert body == {
        "messages": [
            {"role": "system", "content": "system"},
            {"role": "user", "content": "prompt"},
        ],
        "temperature": 0,
        "max_tokens": 2 * 5 + 64,
        "chat_template_kwargs": {"enable_thinking": False},
        "stream": False,
    }
    editor.complete("system", "again", draft="x", timeout=30)
    assert len(server.processes) == 1  # still running: not started again


def test_the_editors_port_is_never_the_windows() -> None:
    for _ in range(20):
        assert shadow.free_port() != 8765
    assert shadow.free_port(avoid=[1]) not in {1, 8765}


def test_the_editor_stops_after_ten_idle_minutes_and_on_close(tmp_path: Path) -> None:
    now = [1000.0]
    server = FakeServer()
    editor = _editor(tmp_path, server, clock=lambda: now[0])
    editor.complete("s", "p", draft="d", timeout=30)
    now[0] += 599
    assert not editor.stop_if_idle() and editor.running
    now[0] += 2
    assert editor.stop_if_idle() and not editor.running
    assert server.processes[0].terminated
    editor.complete("s", "p", draft="d", timeout=30)
    assert len(server.processes) == 2
    editor.close()
    assert server.processes[1].terminated and not editor.running


def test_the_editor_needs_a_gguf_file_and_says_when_it_wont_start(tmp_path: Path) -> None:
    server = FakeServer()
    missing = shadow.EditorServer(
        str(tmp_path / "nope.gguf"), "llama-server", popen=server.popen, fetch=server.fetch
    )
    with pytest.raises(ProviderError, match=".gguf file"):
        missing.start()
    assert server.processes == []

    def crash(argv, **kwargs):
        process = FakeProcess(argv, **kwargs)
        process.returncode = 1
        return process

    editor = _editor(tmp_path, server)
    editor._popen = crash  # noqa: SLF001
    with pytest.raises(ProviderError, match="exit 1"):
        editor.start()

    now = [0.0]

    def loading(request, _timeout):
        now[0] += 50
        raise OSError("The local model server answered 503 Service Unavailable")

    slow = _editor(tmp_path, server, clock=lambda: now[0])
    slow._fetch = loading  # noqa: SLF001
    with pytest.raises(ProviderError, match="wasn't ready within 120 seconds"):
        slow.start()
    assert server.processes[-1].terminated


def test_the_editors_length_stop_is_kept_as_cut_short(tmp_path: Path, monkeypatch) -> None:
    server = FakeServer(answer="Send it on", finish="length")
    store = _store(tmp_path)
    model = tmp_path / "editor-q4.gguf"
    behavior = SimpleNamespace(
        shadow_provider="editor", shadow_model=str(model), shadow_llama_server=""
    )
    monkeypatch.setattr("talkies.shadow.find_cli", lambda name: f"/opt/homebrew/bin/{name}")
    worker = shadow.ShadowCleanup(
        store,
        lambda: behavior,
        editor_server=lambda path, executable: _editor(tmp_path, server),
    )
    transcript = _dictation(store)
    record = worker.run(shadow.Job(transcript, HEARD, PASTED, "editor", str(model)))
    assert (record["error"], record["text"], record["model"]) == (
        "truncated",
        None,
        "editor-q4.gguf",
    )
    server.finish = "stop"
    server.answer = "Send it on Wednesday."
    record = worker.run(shadow.Job(transcript, HEARD, PASTED, "editor", str(model)))
    assert record["same"] is True and worker.editor.running
    worker.close()
    assert not worker.editor.running


def test_without_llama_server_the_editor_records_why(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr("talkies.shadow.find_cli", lambda _name: None)
    store = _store(tmp_path)
    behavior = SimpleNamespace(shadow_provider="editor", shadow_model="", shadow_llama_server="")
    worker = shadow.ShadowCleanup(store, lambda: behavior)
    record = worker.run(shadow.Job(_dictation(store), HEARD, PASTED, "editor", "/m/e.gguf"))
    assert record["error"] == "llama-server isn't installed (llama.cpp)"
    assert record["model"] == "e.gguf"


# --- the export ---------------------------------------------------------------------------------


def _shadowed(store: TranscriptStore, text: str, record: dict, **metadata) -> int:
    return _dictation(store, text, shadow=record, **metadata)


def test_the_export_holds_shadowed_dictations_only_never_private(tmp_path, monkeypatch) -> None:
    store = _store(tmp_path)
    version = {"provider": "editor", "model": "editor-q4.gguf", "text": "Send it Wednesday."}
    kept = _shadowed(store, PASTED, {**version, "same": False})
    _shadowed(store, "Secret.", {**version, "same": True}, private=True)
    _shadowed(store, "Failed.", {"provider": "local", "model": "", "error": "No local model"})
    _shadowed(
        store, "Cut.", {"provider": "local", "model": "q", "text": None, "error": "truncated"}
    )
    _dictation(store, "No shadow.")
    edited = _shadowed(
        store, "Send it Thursday.", {**version, "same": False}, spoken_edit={"original": PASTED}
    )
    store.save(
        mode="meeting",
        text="A meeting.",
        audio_path=None,
        note_path=None,
        metadata={"shadow": version},
        raw_text="a meeting",
    )
    lines = shadow.export_lines(store)
    assert [line["id"] for line in lines] == [kept, edited]
    assert lines[0] == {
        "id": kept,
        "created_at": store.get(kept)["created_at"],
        "app": "Notes",
        "raw_text": HEARD,
        "pasted": PASTED,
        "shadow": "Send it Wednesday.",
        "provider": "editor",
        "model": "editor-q4.gguf",
        "guard": "",
    }
    assert lines[1]["pasted"] == PASTED  # as first pasted, before the spoken edit

    out = tmp_path / "out" / "shadow.jsonl"
    path, count = shadow.export(store, out)
    assert (path, count) == (out, 2)
    assert stat.S_IMODE(out.stat().st_mode) == 0o600
    assert [json.loads(line)["id"] for line in out.read_text().splitlines()] == [kept, edited]


def test_the_export_since_and_its_default_place(tmp_path: Path, monkeypatch) -> None:
    store = _store(tmp_path)
    version = {"provider": "local", "model": "qwen3", "text": "Hi.", "same": True}
    old = _shadowed(store, "Hi.", version)
    new = _shadowed(store, "Hi.", version)
    with store._connect() as connection:  # noqa: SLF001
        stamp = (datetime.now().astimezone() - timedelta(days=10)).isoformat()
        connection.execute("UPDATE transcripts SET created_at = ? WHERE id = ?", (stamp, old))
    assert [line["id"] for line in shadow.export_lines(store, shadow.parse_since("7d"))] == [new]
    assert [line["id"] for line in shadow.export_lines(store, shadow.parse_since("all"))] == [
        old,
        new,
    ]
    path, count = shadow.export(store)
    assert count == 2 and path.parent == shadow.state_dir() / "shadow"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_since_reads_spans_and_dates() -> None:
    now = datetime(2026, 12, 8, 12, 0).astimezone()
    assert shadow.parse_since("7d", now) == now - timedelta(days=7)
    assert shadow.parse_since("12h", now) == now - timedelta(hours=12)
    assert shadow.parse_since("2w", now) == now - timedelta(weeks=2)
    assert shadow.parse_since("all", now) is None
    assert shadow.parse_since("2026-12-01", now).date().isoformat() == "2026-12-01"
    with pytest.raises(ValueError, match="--since"):
        shadow.parse_since("last tuesday", now)


def test_talkies_shadow_export_writes_the_file(tmp_path: Path, capsys) -> None:
    store = TranscriptStore()
    version = {"provider": "local", "model": "qwen3", "text": "Hi.", "same": True}
    _shadowed(store, "Hi.", version)
    out = tmp_path / "judge.jsonl"
    assert cli.main(["shadow", "export", "--since", "7d", "--out", str(out)]) == 0
    assert capsys.readouterr().out.strip() == f"Wrote 1 dictation to {out}"
    assert json.loads(out.read_text())["shadow"] == "Hi."
    assert cli.main(["shadow", "export", "--since", "someday"]) == 2
    assert cli.main(["shadow"]) == 2


def test_week_counts_leave_out_older_and_failed_shadows(tmp_path: Path) -> None:
    store = _store(tmp_path)
    same = {"provider": "local", "model": "q", "text": "Hi.", "same": True}
    _shadowed(store, "Hi.", same)
    _shadowed(store, "Hi.", {**same, "text": "Hello.", "same": False})
    _shadowed(store, "Hi.", {"provider": "local", "model": "q", "error": "No local model"})
    old = _shadowed(store, "Hi.", {**same, "same": False})
    with store._connect() as connection:  # noqa: SLF001
        stamp = (datetime.now().astimezone() - timedelta(days=8)).isoformat()
        connection.execute("UPDATE transcripts SET created_at = ? WHERE id = ?", (stamp, old))
    assert shadow.stats(store) == {"compared": 2, "different": 1, "failed": 1, "held": 0}


def test_the_window_reads_the_shadow_settings_and_counts(tmp_path: Path, monkeypatch) -> None:
    from talkies.dashboard import _DashboardContext

    instance = service(tmp_path, monkeypatch)
    monkeypatch.setattr("talkies.shadow.find_cli", lambda _name: None)
    instance.config.behavior.shadow_provider = "local"
    version = {"provider": "local", "model": "q", "text": "Hello.", "same": False}
    _shadowed(instance.store, "Hi.", version)
    settings = _DashboardContext.from_target(instance).settings()
    assert settings["shadow_provider"] == "local"
    assert [choice["id"] for choice in settings["shadow_providers"]] == ["", "editor", "local"]
    assert settings["shadow"] == {"days": 7, "compared": 1, "different": 1, "failed": 0, "held": 0}
    assert settings["options"]["shadow_model"] == ""


def test_copy_puts_the_shadow_version_on_the_clipboard(tmp_path: Path, monkeypatch) -> None:
    instance = service(tmp_path, monkeypatch)
    version = {"provider": "local", "model": "q", "text": "Send it Wednesday.", "same": False}
    transcript = _shadowed(instance.store, PASTED, version)
    result = instance.handle(
        {"command": "paste_transcript", "transcript_id": transcript, "what": "shadow"}
    )
    assert result["ok"] and instance.injector.value == "Send it Wednesday."
    bare = _dictation(instance.store)
    refused = instance.handle(
        {"command": "paste_transcript", "transcript_id": bare, "what": "shadow"}
    )
    assert not refused["ok"] and "no shadow version" in refused["error"]


def test_turned_off_no_dictation_that_waits_goes_to_the_cloud(tmp_path: Path, monkeypatch) -> None:
    sent, stopped = [], []

    class FakeCLI:
        name, model = "Claude", "sonnet"

        def complete(self, _system, prompt, *, timeout, gate=None):
            release = gate(lambda: stopped.append(1))
            sent.append(prompt)
            behavior.shadow_provider = ""  # while it runs: Settings, then the worker told
            worker.only_here()
            release()
            return "Send it on Wednesday."

    monkeypatch.setattr("talkies.shadow.cli_provider", lambda *_a, **_k: FakeCLI())
    store = _store(tmp_path)
    behavior = SimpleNamespace(shadow_provider="claude", shadow_model="", notes_model_url="")
    worker = shadow.ShadowCleanup(store, lambda: behavior)
    jobs = [shadow.Job(_dictation(store), HEARD, PASTED, "claude", "") for _ in range(3)]
    local = shadow.Job(_dictation(store), HEARD, PASTED, "local", "")
    worker._jobs.extend([*jobs[1:], local])
    assert worker.run(jobs[0]) is None  # its answer isn't kept
    assert len(sent) == 1 and stopped == [1]
    assert list(worker._jobs) == [local]  # what stays on this computer goes on
    assert worker.run(jobs[1]) is None and len(sent) == 1  # one the worker had already taken
    # Turned off between that look and the prompt: the gate looks again.
    behavior.shadow_provider = "claude"
    _model, ask = worker._editor_for(jobs[2])
    behavior.shadow_provider = "local"
    with pytest.raises(ProviderError):
        ask("a dictation")
    assert len(sent) == 1
