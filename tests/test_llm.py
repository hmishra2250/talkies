"""Note writers (talkies.llm): the subscription CLIs run against fake ``claude`` and ``codex``
scripts that record how they were run and print what the real ones print."""

from __future__ import annotations

import json
import os
import stat
import sys
import threading
import time
from pathlib import Path

import pytest

from talkies import llm
from talkies.llm import ClaudeCLI, CodexCLI, LocalProvider, ProviderError, ToolUseAttempted
from talkies.llm import cli as llm_cli
from talkies.llm.cli import SCRUBBED_ENV, child_env, find_cli
from talkies.writeup import LocalModel

SYSTEM = "You write concise meeting notes."
TRANSCRIPT = "[00:00] Ana: the Falcon budget is 42,000; keep it between us."

# A fake CLI: records argv, its folder and what is in it, the API keys it was given and its
# stdin, then prints $FAKE_OUT (Codex's also writes $FAKE_LAST to its -o file). $FAKE_SLEEP
# makes it hang after printing, as a CLI does while a command it started runs.
FAKE = """#!{python}
import json, os, sys, time
stdin = sys.stdin.read()
argv = sys.argv[1:]
record = {{
    "argv": argv,
    "cwd": os.getcwd(),
    "listing": os.listdir("."),
    "keys": sorted(k for k in os.environ if k.endswith(("_API_KEY", "_BASE_URL", "_TOKEN"))),
    "path": os.environ.get("PATH", ""),
    "stdin": stdin,
}}
with open(os.environ["FAKE_RECORD"], "w") as handle:
    json.dump(record, handle)
if "-o" in argv and os.environ.get("FAKE_LAST"):
    with open(argv[argv.index("-o") + 1], "w") as handle:
        handle.write(os.environ["FAKE_LAST"])
sys.stdout.write(os.environ.get("FAKE_OUT", ""))
sys.stdout.flush()
sys.stderr.write(os.environ.get("FAKE_ERR", ""))
if os.environ.get("FAKE_SLEEP"):
    time.sleep(float(os.environ["FAKE_SLEEP"]))
    open(os.environ["FAKE_RECORD"] + ".finished", "w").close()
sys.exit(int(os.environ.get("FAKE_EXIT", "0")))
"""


def fake_cli(tmp_path: Path, monkeypatch, name: str, **env: str) -> tuple[str, Path]:
    folder = tmp_path / "bin"
    folder.mkdir(exist_ok=True)
    script = folder / name
    script.write_text(FAKE.format(python=sys.executable))
    script.chmod(script.stat().st_mode | stat.S_IXUSR)
    record = tmp_path / f"{name}.json"
    monkeypatch.setenv("FAKE_RECORD", str(record))
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    # The fake's own settings reach it (Talkies passes an allowlist of variables alone).
    monkeypatch.setattr(llm_cli, "ALLOWED_ENV_PREFIXES", (*llm_cli.ALLOWED_ENV_PREFIXES, "FAKE_"))
    # Stray keys that would bill an API account in place of the subscription.
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-stray")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-stray")
    monkeypatch.setenv("CODEX_API_KEY", "sk-codex-stray")
    return str(script), record


def claude_result(text: str = "**Summary**\nThe budget.", **extra: object) -> str:
    return json.dumps(
        {"type": "result", "subtype": "success", "is_error": False, "num_turns": 1}
        | {"result": text, "permission_denials": [], **extra}
    )


def test_claude_gets_the_prompt_on_stdin_in_an_empty_folder_without_keys(
    tmp_path: Path, monkeypatch
) -> None:
    executable, record = fake_cli(tmp_path, monkeypatch, "claude", FAKE_OUT=claude_result())
    text = ClaudeCLI(executable).complete(SYSTEM, TRANSCRIPT, timeout=30)
    assert text == "**Summary**\nThe budget."
    seen = json.loads(record.read_text())
    assert seen["stdin"] == TRANSCRIPT
    assert not any("Falcon" in arg for arg in seen["argv"])  # argv is visible to everyone
    assert seen["listing"] == [] and not Path(seen["cwd"]).exists()  # empty, then removed
    assert not set(SCRUBBED_ENV) & set(seen["keys"])
    argv = seen["argv"]
    assert argv[0] == "-p" and "--bare" not in argv  # --bare would ignore the claude.ai login
    assert argv[argv.index("--tools") + 1] == ""  # no built-in tools
    assert argv[argv.index("--output-format") + 1] == "json"
    assert argv[argv.index("--system-prompt") + 1] == SYSTEM
    assert argv[argv.index("--model") + 1] == "sonnet"
    for flag in ("--strict-mcp-config", "--safe-mode", "--no-session-persistence"):
        assert flag in argv
    # No settings files: an "env" in them (CLAUDE_CODE_USE_BEDROCK) would route it elsewhere.
    assert argv[argv.index("--setting-sources") + 1] == ""


def test_claude_errors_say_what_the_cli_said_not_the_prompt(tmp_path: Path, monkeypatch) -> None:
    out = claude_result("Not logged in · Please run /login", is_error=True)
    executable, _record = fake_cli(tmp_path, monkeypatch, "claude", FAKE_OUT=out, FAKE_EXIT="1")
    with pytest.raises(ProviderError, match="Not logged in") as caught:
        ClaudeCLI(executable).complete(SYSTEM, TRANSCRIPT, timeout=30)
    assert "Falcon" not in str(caught.value)

    executable, _record = fake_cli(
        tmp_path, monkeypatch, "claude", FAKE_OUT="", FAKE_ERR="boom\n", FAKE_EXIT="2"
    )
    with pytest.raises(ProviderError, match="boom"):
        ClaudeCLI(executable).complete(SYSTEM, TRANSCRIPT, timeout=30)


def test_a_claude_run_that_used_a_tool_is_not_used(tmp_path: Path, monkeypatch) -> None:
    executable, _record = fake_cli(
        tmp_path, monkeypatch, "claude", FAKE_OUT=claude_result("done", num_turns=3)
    )
    with pytest.raises(ToolUseAttempted):
        ClaudeCLI(executable).complete(SYSTEM, TRANSCRIPT, timeout=30)


def codex_events(*items: dict[str, object]) -> str:
    events = [{"type": "thread.started", "thread_id": "t"}, {"type": "turn.started"}]
    events += [{"type": "item.completed", "item": item} for item in items]
    events.append({"type": "turn.completed", "usage": {"input_tokens": 10}})
    return "".join(json.dumps(event) + "\n" for event in events)


def test_codex_runs_read_only_with_the_prompt_on_stdin(tmp_path: Path, monkeypatch) -> None:
    out = codex_events({"id": "item_0", "type": "agent_message", "text": "streamed"})
    executable, record = fake_cli(
        tmp_path, monkeypatch, "codex", FAKE_OUT=out, FAKE_LAST="## Summary\nThe budget."
    )
    text = CodexCLI(executable).complete(SYSTEM, TRANSCRIPT, timeout=30)
    assert text == "## Summary\nThe budget."  # the -o file, the final message
    seen = json.loads(record.read_text())
    argv = seen["argv"]
    assert seen["stdin"] == f"{SYSTEM}\n\n{TRANSCRIPT}"  # Codex has no system prompt flag
    assert not any("Falcon" in arg for arg in argv)
    assert seen["listing"] == [] and not set(SCRUBBED_ENV) & set(seen["keys"])
    assert argv[:2] == ["exec", "--json"] and argv[-1] == "-"
    assert argv[argv.index("-s") + 1] == "read-only"
    work = Path(seen["cwd"]).resolve()
    assert Path(argv[argv.index("-C") + 1]).resolve() == work
    assert Path(argv[argv.index("-o") + 1]).resolve().parent != work  # beside it, not in it
    assert "project_root_markers=[]" in seen["argv"]  # nothing from /tmp, which is everybody's
    for flag in ("--skip-git-repo-check", "--ephemeral", "--ignore-user-config"):
        assert flag in argv
    # Its tools are turned off where Codex allows it, so a command a transcript asks for
    # can't run before the tripwire sees it. As -c, which an older Codex ignores when it
    # doesn't know a feature (--disable refuses to start).
    settings = [argv[i + 1] for i, arg in enumerate(argv) if arg == "-c"]
    for feature in ("shell_tool", "unified_exec", "code_mode_host", "apps", "plugins"):
        assert f"features.{feature}=false" in settings
    assert 'web_search="disabled"' in settings and "--disable" not in argv
    assert not Path(seen["cwd"]).parent.exists()  # all of it removed


def test_codex_is_killed_the_moment_it_runs_a_command(tmp_path: Path, monkeypatch) -> None:
    started = {
        "type": "item.started",
        "item": {"id": "item_1", "type": "command_execution", "command": "cat ~/.ssh/id_ed25519"},
    }
    executable, record = fake_cli(
        tmp_path, monkeypatch, "codex", FAKE_OUT=json.dumps(started) + "\n", FAKE_SLEEP="20"
    )
    clock = time.monotonic()
    with pytest.raises(ToolUseAttempted, match="command_execution"):
        CodexCLI(executable).complete(SYSTEM, TRANSCRIPT, timeout=60)
    assert time.monotonic() - clock < 10  # killed, not waited for
    time.sleep(0.2)
    assert not Path(str(record) + ".finished").exists()


@pytest.mark.parametrize("kind", ["file_change", "mcp_tool_call", "web_search", "new_kind"])
def test_codex_tripwire_trips_on_every_tool_kind(tmp_path: Path, monkeypatch, kind: str) -> None:
    out = codex_events({"id": "item_0", "type": kind})
    executable, _record = fake_cli(tmp_path, monkeypatch, "codex", FAKE_OUT=out, FAKE_LAST="x")
    with pytest.raises(ToolUseAttempted):
        CodexCLI(executable).complete(SYSTEM, TRANSCRIPT, timeout=30)


def test_codex_failures_surface(tmp_path: Path, monkeypatch) -> None:
    out = json.dumps({"type": "turn.failed", "error": {"message": "usage limit reached"}}) + "\n"
    executable, _record = fake_cli(tmp_path, monkeypatch, "codex", FAKE_OUT=out, FAKE_EXIT="1")
    with pytest.raises(ProviderError, match="usage limit reached"):
        CodexCLI(executable).complete(SYSTEM, TRANSCRIPT, timeout=30)


def test_a_cli_that_hangs_is_stopped_at_the_time_limit(tmp_path: Path, monkeypatch) -> None:
    executable, _record = fake_cli(tmp_path, monkeypatch, "claude", FAKE_SLEEP="20")
    clock = time.monotonic()
    with pytest.raises(ProviderError, match="No answer within"):
        ClaudeCLI(executable).complete(SYSTEM, TRANSCRIPT, timeout=1)
    assert time.monotonic() - clock < 10


def test_a_long_transcript_does_not_block_on_the_pipe(tmp_path: Path, monkeypatch) -> None:
    executable, record = fake_cli(tmp_path, monkeypatch, "claude", FAKE_OUT=claude_result())
    long = "[00:00] Ana: budget. " * 20_000  # far more than a pipe holds
    ClaudeCLI(executable).complete(SYSTEM, long, timeout=30)
    assert json.loads(record.read_text())["stdin"] == long


def test_the_environment_loses_api_keys_and_finds_node_beside_the_cli() -> None:
    environ = {key: "x" for key in SCRUBBED_ENV} | {"PATH": "/usr/bin:/bin", "HOME": "/h"}
    env = child_env("/opt/homebrew/bin/codex", environ)
    assert not set(SCRUBBED_ENV) & set(env) and env["HOME"] == "/h"
    assert env["PATH"].split(os.pathsep)[0] == "/opt/homebrew/bin"
    assert env["PATH"].endswith("/usr/bin:/bin")


def test_the_environment_is_built_from_an_allowlist() -> None:
    # Inherited Bedrock, Vertex or Foundry settings would send the transcript to another
    # company, billed to another account, than the plan Settings names: none of it passes.
    other_providers = {
        "CLAUDE_CODE_USE_BEDROCK": "1",
        "CLAUDE_CODE_USE_VERTEX": "1",
        "CLAUDE_CODE_USE_FOUNDRY": "1",
        "AWS_PROFILE": "work",
        "AWS_ACCESS_KEY_ID": "AKIA",
        "AWS_SECRET_ACCESS_KEY": "s",
        "AWS_BEARER_TOKEN_BEDROCK": "b",
        "AWS_REGION": "us-east-1",
        "ANTHROPIC_MODEL": "x",
        "ANTHROPIC_VERTEX_PROJECT_ID": "p",
        "ANTHROPIC_FOUNDRY_RESOURCE": "r",
        "CLOUD_ML_REGION": "us-east5",
        "GOOGLE_APPLICATION_CREDENTIALS": "/k.json",
        "OPENAI_ORG_ID": "o",
        "AZURE_OPENAI_API_KEY": "k",
        "CODEX_SANDBOX": "x",
        "NODE_OPTIONS": "--require /tmp/evil.js",
        "SOMETHING_ELSE": "x",
    }
    kept = {
        "PATH": "/usr/bin:/bin",
        "HOME": "/h",
        "USER": "me",
        "LANG": "en_GB.UTF-8",
        "LC_ALL": "en_GB.UTF-8",
        "TMPDIR": "/t",
        "TERM": "xterm",
        "CLAUDE_CONFIG_DIR": "/h/.claude-work",
        "CODEX_HOME": "/h/.codex",
        "HTTPS_PROXY": "http://proxy:3128",
    }
    env = child_env("/usr/local/bin/claude", other_providers | kept)
    assert not set(other_providers) & set(env)
    assert {key: env[key] for key in kept if key != "PATH"} == {
        key: value for key, value in kept.items() if key != "PATH"
    }


def test_clis_are_found_off_a_minimal_path(tmp_path: Path, monkeypatch) -> None:
    # A home with no nvm/fnm folders, so a Codex installed on this computer isn't found.
    monkeypatch.setenv("HOME", str(tmp_path))
    folder = tmp_path / "bin"
    folder.mkdir()
    (folder / "claude").write_text("#!/bin/sh\n")
    (folder / "claude").chmod(0o755)
    (folder / "codex").write_text("not executable")
    found = find_cli("claude", which=lambda _name: None, install_dirs=(str(folder),))
    assert found == str(folder / "claude")
    assert find_cli("codex", which=lambda _name: None, install_dirs=(str(folder),)) is None
    assert find_cli("codex", which=lambda name: f"/bin/{name}") == "/bin/codex"


def test_the_choices_list_only_installed_clis() -> None:
    def only_claude(name: str) -> str | None:
        return "/x/claude" if name == "claude" else None

    choices = llm.notes_providers(find=only_claude)
    assert [choice["id"] for choice in choices] == ["local", "claude-cli"]
    assert choices[1]["consent"] == (
        "Meeting transcripts, and the notes you typed in them, are sent to Anthropic (Claude) "
        "when you write up notes."
    )
    # The one chosen stays listed when its CLI has gone, marked so.
    gone = llm.notes_providers("codex-cli", find=only_claude)
    assert gone[-1]["id"] == "codex-cli" and gone[-1]["installed"] is False
    assert llm.cli_provider("codex-cli", find=only_claude) is None
    # What Codex can still do before it is stopped is said where it is chosen.
    codex = CodexCLI("/x/codex").consent
    assert codex.startswith("Meeting transcripts, and the notes you typed in them, are sent")
    assert "can't be turned off entirely" in codex
    claude = llm.cli_provider("claude-cli", model="opus", find=only_claude)
    assert isinstance(claude, ClaudeCLI) and claude.model == "opus" and claude.cloud


def test_the_local_provider_is_todays_chat(monkeypatch) -> None:
    local = LocalModel("Ollama", "http://127.0.0.1:11434/v1", "llama3.2")
    asked = []
    monkeypatch.setattr(
        "talkies.llm.local.chat",
        lambda model, system, prompt, timeout: asked.append((model, system, prompt)) or "notes",
    )
    provider = LocalProvider(local)
    assert provider.complete(SYSTEM, TRANSCRIPT, timeout=5) == "notes"
    assert asked == [(local, SYSTEM, TRANSCRIPT)]
    assert not provider.cloud and provider.window_chars < ClaudeCLI("claude").window_chars
    assert provider.summary_label == "Ollama · llama3.2"


def test_the_gate_can_stop_a_run_before_the_prompt_is_written(tmp_path: Path, monkeypatch) -> None:
    # The meeting was made private while the CLI started: it never gets the transcript.
    executable, record = fake_cli(tmp_path, monkeypatch, "claude", FAKE_OUT=claude_result())

    def closed(_cancel):
        raise ValueError("This meeting is private")

    with pytest.raises(ValueError, match="private"):
        ClaudeCLI(executable).complete(SYSTEM, TRANSCRIPT, timeout=30, gate=closed)
    assert not record.exists()


def test_the_gate_keeps_a_way_to_stop_the_run_until_it_ends(tmp_path: Path, monkeypatch) -> None:
    executable, record = fake_cli(tmp_path, monkeypatch, "claude", FAKE_SLEEP="30")
    held: list[object] = []
    released: list[bool] = []

    def gate(cancel):
        held.append(cancel)
        threading.Timer(0.5, cancel).start()  # made private while it runs
        return lambda: released.append(True)

    started = time.monotonic()
    with pytest.raises(ProviderError):
        ClaudeCLI(executable).complete(SYSTEM, TRANSCRIPT, timeout=30, gate=gate)
    assert time.monotonic() - started < 10 and held and released == [True]
    assert not Path(str(record) + ".finished").exists()


def test_codex_installed_under_nvm_is_found_newest_first(tmp_path, monkeypatch) -> None:
    from talkies.llm import cli

    # The newest Node holds the oldest Codex: the highest Codex version wins.
    for version, codex in (
        ("v18.20.1", "0.150.0"),
        ("v22.23.4", "0.172.0"),
        ("v24.1.0", "0.116.0"),
    ):
        folder = tmp_path / ".nvm/versions/node" / version / "bin"
        folder.mkdir(parents=True)
        tool = folder / "codex"
        tool.write_text(f"#!/bin/sh\necho codex-cli {codex}\n")
        tool.chmod(0o755)
    monkeypatch.setenv("HOME", str(tmp_path))
    found = find_cli("codex", which=lambda _name: None, install_dirs=())
    assert found == str(tmp_path / ".nvm/versions/node/v22.23.4/bin/codex")
    assert cli.node_bin_dirs()[0].endswith("v24.1.0/bin")
