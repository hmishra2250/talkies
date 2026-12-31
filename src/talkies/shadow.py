"""Shadow cleanup: a second editor's version of each dictation, kept beside the real one.

The owner wants to know whether another editor would clean up their dictations better than
Talkies does today, on what they really say. With behavior.shadow_provider set, each dictation
Talkies pastes is handed, once pasted, to that editor in the background; its version is saved
in the dictation's metadata ("shadow") and History shows it under the real text. Nothing about
the paste changes: it has happened before the shadow is asked anything, and nothing the shadow
says is ever pasted.

Who writes the shadow version:

- "editor": the Talkies cleanup editor, a .gguf file (behavior.shadow_model) served by llama.cpp's
  ``llama-server`` on this computer. Talkies starts it when the first dictation needs it, on a
  free loopback port, and stops it after IDLE_SECONDS without one. Experimental.
- "local": the model server that writes meeting notes (Ollama, LM Studio, llama.cpp).
- "claude" / "codex": the subscription CLIs (llm/cli.py), boxed in as for every other use. Each
  dictation is sent to Anthropic or OpenAI, so only ever when the user chose it.

A private dictation is never handed to any of them, and meetings and voice notes never are. One
worker asks them, one dictation at a time; when dictations come faster than it answers, at most
MAX_PENDING wait and the oldest beyond that is dropped (and counted). Whatever goes wrong is
recorded as the shadow's error and never reaches the dictation.
"""

from __future__ import annotations

import contextlib
import json
import logging
import math
import os
import re
import socket
import subprocess
import threading
import time
from collections import deque
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.request import Request

from . import outbound
from .config import SHADOW_PROVIDERS, dashboard_port_path, state_dir, write_private_file
from .edit_contract import TIDY
from .edit_guard import check, unmarked
from .llm import CLI_PROVIDERS, ProviderError, cli_provider
from .llm.cli import find_cli
from .platform import settings_page
from .store import TranscriptStore, is_private
from .writeup import _fetch_json, chat, find_model

LOG = logging.getLogger(__name__)

# The format the experimental editor was trained on, word for word: every shadow provider is
# asked exactly this, so their versions can be compared.
SHADOW_SYSTEM = (
    "You get what the speech recognizer heard and Talkies' cleaned draft of it. Return the final "
    "text: the draft, changed only where the speaker clearly meant something else (a "
    "self-correction, a spoken command, an obvious recognition slip). What was heard shows cues "
    "the draft may have lost. Keep every name, number and negation. If the draft is right, "
    "return it unchanged. Return only the text."
)

# The CLI behind "claude" and "codex" (llm.CLI_PROVIDERS).
CLI_IDS = {"claude": "claude-cli", "codex": "codex-cli"}
# Dictations waiting for the shadow; past this the oldest waiting is dropped.
MAX_PENDING = 2
# How long the shadow may take over one dictation, once its editor is running.
ANSWER_TIMEOUT = 60.0
# How long llama-server may take to load the editor and say it is ready.
START_TIMEOUT = 120.0
# llama-server is stopped after this long without a dictation (its memory comes back).
IDLE_SECONDS = 600.0
# The window's port: never given to llama-server, even when free.
DASHBOARD_PORT = 8765
# How the window's "This week" counts.
STATS_DAYS = 7
# The editor's server is told this much context: a dictation and its draft fit many times over.
EDITOR_CONTEXT = 4096
# What an answer may hold beyond twice the draft's tokens.
EXTRA_TOKENS = 64
# An answer longer than this many times the draft's characters, and a little more, ran away
# (repeating itself, or answering the dictation): it is taken as cut short, never as a version.
MAX_ANSWER_RATIO = 3
MAX_ANSWER_EXTRA = 200
TRUNCATED = "truncated"


class Truncated(ProviderError):
    """The shadow's answer stopped at its length limit, or ran far past the draft's length: not
    a version of the dictation at all."""

    def __init__(self) -> None:
        super().__init__(TRUNCATED)


def shadow_prompt(raw_text: str, pasted_text: str) -> str:
    """What the shadow is asked about one dictation: what was heard, and what was pasted."""

    return f"Heard:\n{raw_text}\n\nDraft:\n{pasted_text}"


def _words(text: str) -> list[str]:
    """``text``'s words, without case or punctuation ("Don't." is "dont")."""

    words = ("".join(ch for ch in word.casefold() if ch.isalnum()) for word in text.split())
    return [word for word in words if word]


def same_words(first: str, second: str) -> bool:
    """Whether two versions say the same words, whatever their case and punctuation."""

    return _words(first) == _words(second)


THINKING = re.compile(r"^\s*<think>.*?</think>", re.DOTALL)


def clean_answer(text: str, draft: str | None = None) -> str:
    """The shadow's answer as kept: a reasoning model's thinking left out, and the blank lines
    before and after it. ProviderError when nothing is left; Truncated when it is far longer
    than the ``draft`` it was asked about."""

    text = THINKING.sub("", text or "")
    lines = text.split("\n")
    while lines and not lines[0].strip():
        lines.pop(0)
    while lines and not lines[-1].strip():
        lines.pop()
    answer = "\n".join(lines)
    if not answer.strip():
        raise ProviderError("The shadow editor gave no answer")
    if draft is not None and len(answer) > MAX_ANSWER_RATIO * len(draft) + MAX_ANSWER_EXTRA:
        raise Truncated
    return answer


def model_label(provider: str, model: str) -> str:
    """The shadow's model as History and exports name it: a .gguf file by its name alone (its
    folder could name the owner), else as configured."""

    if provider == "editor":
        return Path(model).name if model else ""
    return model


def find_llama_server(
    configured: str = "", *, find: Callable[[str], str | None] | None = None
) -> str | None:
    """llama-server's full path: the one configured if it is a program, else on PATH or where
    Homebrew and other installers put it; None if there is none."""

    if configured:
        path = Path(configured).expanduser()
        return str(path) if path.is_file() and os.access(path, os.X_OK) else None
    return (find or find_cli)("llama-server")


def free_port(*, avoid: Iterable[int] = ()) -> int:
    """A loopback port nothing listens on now, never one of ``avoid``."""

    avoided = {DASHBOARD_PORT, *avoid}
    for _ in range(20):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.bind(("127.0.0.1", 0))
            port = int(sock.getsockname()[1])
        if port not in avoided:
            return port
    raise OSError("No free port for llama-server")


def _dashboard_port() -> int | None:
    with contextlib.suppress(OSError, ValueError):
        return int(dashboard_port_path().read_text(encoding="utf-8").strip())
    return None


Fetch = Callable[[Request, float], Any]


class EditorServer:
    """The Talkies cleanup editor: ``llama-server`` running one .gguf file on this computer.

    Started by the first complete() that needs it, on a free 127.0.0.1 port; stopped by
    stop_if_idle() once IDLE_SECONDS pass without one, by close(), or when the model changes.
    Requests go through writeup's loopback fetch: straight to the port, never through a proxy,
    and only to a server this user runs."""

    def __init__(
        self,
        model: str,
        executable: str,
        *,
        popen: Callable[..., Any] = subprocess.Popen,
        fetch: Fetch = _fetch_json,
        clock: Callable[[], float] = time.monotonic,
        port: Callable[[], int] | None = None,
        context: int = EDITOR_CONTEXT,
        parallel: int | None = None,
    ) -> None:
        self.model = model
        self.executable = executable
        self._popen = popen
        self._fetch = fetch
        self._clock = clock
        self._port = port or (lambda: free_port(avoid=[p for p in (_dashboard_port(),) if p]))
        self._context = context
        self._parallel = parallel
        self.process: Any = None
        self.url = ""
        self.last_used = clock()
        self._lock = threading.Lock()

    @property
    def running(self) -> bool:
        return self.process is not None and self.process.poll() is None

    def start(self, timeout: float = START_TIMEOUT) -> None:
        """llama-server, started if it isn't running, and ready (its model loaded)."""

        with self._lock:
            if self.running:
                return
            self._stop()
            path = Path(self.model).expanduser()
            if not self.model or path.suffix.lower() != ".gguf" or not path.is_file():
                raise ProviderError(f"Choose the editor's .gguf file in {settings_page()}")
            port = self._port()
            argv = [
                self.executable,
                "-m",
                str(path),
                "--host",
                "127.0.0.1",
                "--port",
                str(port),
                "-c",
                str(self._context),
                # The chat template from the file, which takes chat_template_kwargs (Qwen3's
                # enable_thinking).
                "--jinja",
            ]
            if self._parallel is not None:
                argv.extend(["--parallel", str(self._parallel)])
            LOG.info("Starting the shadow editor (%s) on port %d", path.name, port)
            self.process = self._popen(
                argv,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                # Its own session: a Ctrl+C meant for a daemon run in a terminal isn't its.
                start_new_session=True,
            )
            self.url = f"http://127.0.0.1:{port}"
            deadline = self._clock() + timeout
            while True:
                if self.process.poll() is not None:
                    code = self.process.returncode
                    self.process = None
                    raise ProviderError(f"llama-server stopped as it started (exit {code})")
                try:
                    health = self._fetch(Request(f"{self.url}/health"), 2.0)
                except (OSError, ValueError):
                    health = None
                if isinstance(health, dict) and health.get("status") in (None, "ok"):
                    break
                if self._clock() >= deadline:
                    self._stop()
                    raise ProviderError(f"llama-server wasn't ready within {timeout:.0f} seconds")
                time.sleep(0.25)
            self.last_used = self._clock()

    def _tokens(self, text: str, timeout: float) -> int:
        """How many tokens ``text`` is to the editor; a generous guess if the server won't say."""

        try:
            reply = self._fetch(
                Request(
                    f"{self.url}/tokenize",
                    data=json.dumps({"content": text}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                ),
                timeout,
            )
            tokens = reply.get("tokens") if isinstance(reply, dict) else None
            if isinstance(tokens, list):
                return len(tokens)
        except (OSError, ValueError, TimeoutError):
            pass
        return math.ceil(len(text) / 2)

    def complete(self, system: str, prompt: str, *, draft: str, timeout: float) -> str:
        """The editor's answer: temperature 0, at most twice the draft's tokens and a little
        more, Qwen3's thinking turned off."""

        self.start()
        self.last_used = self._clock()
        body = {
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": prompt},
            ],
            "temperature": 0,
            "max_tokens": 2 * self._tokens(draft, timeout) + EXTRA_TOKENS,
            "chat_template_kwargs": {"enable_thinking": False},
            "stream": False,
        }
        request = Request(
            f"{self.url}/v1/chat/completions",
            data=json.dumps(body).encode("utf-8"),
            headers={"Content-Type": "application/json", "Accept": "application/json"},
            method="POST",
        )
        try:
            reply = self._fetch(request, timeout)
        except TimeoutError as exc:
            raise ProviderError(f"No answer within {timeout:.0f} seconds") from exc
        except (OSError, ValueError) as exc:
            raise ProviderError(f"llama-server didn't answer: {exc}") from exc
        finally:
            self.last_used = self._clock()
        try:
            choice = reply["choices"][0]
            text = choice["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise ProviderError("llama-server returned no reply") from exc
        if choice.get("finish_reason") == "length":
            raise Truncated  # stopped at max_tokens: what it wrote is cut short
        if not isinstance(text, str):
            raise ProviderError("llama-server returned no reply")
        return text

    def stop_if_idle(self, now: float | None = None) -> bool:
        """Stop llama-server once IDLE_SECONDS have passed since it was last asked; whether it
        was stopped."""

        if not self.running or self._lock.locked():
            return False
        if (self._clock() if now is None else now) - self.last_used < IDLE_SECONDS:
            return False
        with self._lock:
            LOG.info("Stopping the idle shadow editor")
            self._stop()
        return True

    def close(self) -> None:
        with self._lock:
            self._stop()

    def _stop(self) -> None:
        process, self.process = self.process, None
        if process is None or process.poll() is not None:
            return
        # llama-server is one process (it starts none of its own): asked to end, then made to.
        with contextlib.suppress(OSError):
            process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            with contextlib.suppress(OSError):
                process.kill()
            with contextlib.suppress(subprocess.TimeoutExpired):
                process.wait(timeout=5)


@dataclass(frozen=True, slots=True)
class Job:
    transcript_id: int
    raw_text: str
    pasted: str
    provider: str
    model: str


class ShadowCleanup:
    """The worker that writes shadow versions, one dictation at a time, and keeps them in the
    dictation's metadata. ``behavior`` is read for the settings in force (the server's path,
    the notes model's address); the provider and model are each job's own, as when it was
    pasted."""

    def __init__(
        self,
        store: TranscriptStore,
        behavior: Callable[[], Any],
        *,
        editor_server: Callable[[str, str], EditorServer] = EditorServer,
        max_pending: int = MAX_PENDING,
    ) -> None:
        self.store = store
        self._behavior = behavior
        self._editor_server = editor_server
        self.max_pending = max_pending
        self._jobs: deque[Job] = deque()
        self._lock = threading.Condition()
        self._worker: threading.Thread | None = None
        self._closed = False
        self.running: int | None = None  # the dictation being worked on now
        self._stop_run: Callable[[], None] | None = None  # kills the cloud CLI it was given to
        self.dropped = 0  # dictations dropped unasked: more were waiting than max_pending
        self.editor: EditorServer | None = None

    def submit(
        self,
        transcript_id: int,
        raw_text: str,
        pasted: str,
        *,
        mode: str = "dictation",
        private: bool = False,
    ) -> bool:
        """Queue a pasted dictation for the shadow, if it is on; whether it was queued. Never
        raises and never waits: the caller is the dictation's own path."""

        try:
            behavior = self._behavior()
            provider = str(getattr(behavior, "shadow_provider", "") or "")
            if provider not in SHADOW_PROVIDERS or not provider:
                return False
            if mode != "dictation" or private or not pasted.strip() or not raw_text.strip():
                return False
            job = Job(
                transcript_id,
                raw_text,
                pasted,
                provider,
                str(getattr(behavior, "shadow_model", "") or "").strip(),
            )
            with self._lock:
                if self._closed:
                    return False
                self._jobs.append(job)
                while len(self._jobs) > self.max_pending:
                    self._jobs.popleft()
                    self.dropped += 1
                if self._worker is None or not self._worker.is_alive():
                    self._worker = threading.Thread(
                        target=self._work, name="talkies-shadow", daemon=True
                    )
                    self._worker.start()
                self._lock.notify()
            return True
        except Exception:  # noqa: BLE001 - never into the dictation
            LOG.exception("Couldn't queue the shadow cleanup")
            return False

    @property
    def pending(self) -> int:
        return len(self._jobs)

    def snapshot(self) -> dict[str, Any]:
        """The worker as status shows it: no text, no settings beyond the provider."""

        behavior = self._behavior()
        return {
            "provider": str(getattr(behavior, "shadow_provider", "") or ""),
            "pending": self.pending,
            "working": self.running is not None,
            "dropped": self.dropped,
            "editor_running": bool(self.editor and self.editor.running),
        }

    def wait(self, timeout: float = 10.0) -> bool:
        """Until nothing waits or runs (tests, and a quit that can spare the time); whether so."""

        deadline = time.monotonic() + timeout
        with self._lock:
            while self._jobs or self.running is not None:
                left = deadline - time.monotonic()
                if left <= 0:
                    return False
                self._lock.wait(min(left, 0.05))
        return True

    def stop_if_idle(self, now: float | None = None) -> None:
        if self.editor is not None and self.running is None:
            self.editor.stop_if_idle(now)

    def only_here(self) -> None:
        """A shadow in the cloud was turned off: the dictations waiting for it aren't sent, and
        a run under way is stopped. Called once the setting says so."""

        with self._lock:
            here = [job for job in self._jobs if job.provider not in CLI_IDS]
            self._jobs.clear()
            self._jobs.extend(here)
            stop, self._stop_run = self._stop_run, None
        if stop is not None:
            stop()

    def _may_ask(self, job: Job) -> bool:
        """Whether the user still has dictations sent to a cloud, for a job that is one's."""

        return job.provider not in CLI_IDS or self._behavior().shadow_provider in CLI_IDS

    def close(self) -> None:
        """No more dictations; llama-server is stopped."""

        with self._lock:
            self._closed = True
            self._jobs.clear()
            self._lock.notify_all()
        if self.editor is not None:
            self.editor.close()

    def _work(self) -> None:
        while True:
            with self._lock:
                while not self._jobs and not self._closed:
                    self._lock.wait()
                if self._closed:
                    return
                job = self._jobs.popleft()
                self.running = job.transcript_id
            try:
                self.run(job)
            except Exception:  # noqa: BLE001 - the worker goes on to the next one
                LOG.exception("Shadow cleanup failed")
            finally:
                with self._lock:
                    self.running = None
                    self._lock.notify_all()

    def _still_shadowable(self, transcript_id: int) -> bool:
        """The dictation is still there, still a dictation, not private and not discarded."""

        row = self.store.get(transcript_id)
        return (
            row is not None
            and row.get("mode") == "dictation"
            and row.get("status") != "cancelled"
            and not is_private(row)
        )

    def run(self, job: Job) -> dict[str, Any] | None:
        """Ask the shadow about one dictation and keep what it says (or its error) in the
        dictation's metadata; None when it is no longer one to ask about."""

        if not self._still_shadowable(job.transcript_id) or not self._may_ask(job):
            return None
        prompt = shadow_prompt(job.raw_text, job.pasted)
        # The model as configured, until the provider says which it is (the local server's first).
        record: dict[str, Any] = {
            "provider": job.provider,
            "model": model_label(job.provider, job.model),
            # What was pasted, as the shadow saw it: a later "Fix a word" changes the row's text.
            "pasted": job.pasted,
        }
        started = time.monotonic()
        try:
            record["model"], ask = self._editor_for(job)
            started = time.monotonic()  # the answer's time, not llama-server's start
            text = clean_answer(ask(prompt), job.pasted)
            record["text"] = text
            record["same"] = same_words(text, job.pasted)
            if not record["same"]:
                # Whether Talkies' own check would have pasted this version (edit_guard).
                verdict = check(job.pasted, unmarked(job.pasted, text), TIDY, heard=job.raw_text)
                if not verdict.ok:
                    record["guard"] = verdict.record()
        except Truncated:
            # No version: counted neither as the same nor as a different one.
            record["text"] = None
            record["error"] = TRUNCATED
        except ProviderError as exc:
            record["error"] = str(exc)[:300]
        except (OSError, ValueError, TimeoutError) as exc:
            record["error"] = (str(exc) or type(exc).__name__)[:300]
        record["seconds"] = round(time.monotonic() - started, 2)
        record["at"] = datetime.now().astimezone().isoformat(timespec="seconds")
        if not self._still_shadowable(job.transcript_id) or not self._may_ask(job):
            # Made private or discarded meanwhile, or the cloud turned off: no answer is kept.
            return None
        self.store.update_metadata(job.transcript_id, {"shadow": record})
        return record

    def _editor_for(self, job: Job) -> tuple[str, Callable[[str], str]]:
        """The shadow's model as recorded, and how to ask it."""

        behavior = self._behavior()
        if job.provider == "editor":
            executable = find_llama_server(str(getattr(behavior, "shadow_llama_server", "") or ""))
            if executable is None:
                raise ProviderError("llama-server isn't installed (llama.cpp)")
            if self.editor is not None and (
                self.editor.model != job.model or self.editor.executable != executable
            ):
                self.editor.close()
                self.editor = None
            if self.editor is None:
                self.editor = self._editor_server(job.model, executable)
            editor = self.editor
            editor.start()
            return model_label("editor", job.model), lambda prompt: editor.complete(
                SHADOW_SYSTEM, prompt, draft=job.pasted, timeout=ANSWER_TIMEOUT
            )
        if job.provider == "local":
            local = find_model(str(getattr(behavior, "notes_model_url", "") or ""), job.model)
            if local is None:
                raise ProviderError("No local model is running (Ollama, LM Studio)")

            def ask_local(prompt: str) -> str:
                finished: list[str] = []
                text = chat(
                    local,
                    SHADOW_SYSTEM,
                    prompt,
                    timeout=ANSWER_TIMEOUT,
                    temperature=0,
                    finish_reasons=finished,
                )
                if "length" in finished:
                    raise Truncated
                return text

            return local.model, ask_local
        provider_id = CLI_IDS[job.provider]
        cli = cli_provider(provider_id, model=job.model)
        if cli is None:
            program = CLI_PROVIDERS[provider_id][0].program
            raise ProviderError(f"{program} isn't installed")

        def over() -> None:
            with self._lock:
                self._stop_run = None

        def gate(kill: Callable[[], None]) -> Callable[[], None]:
            # Just before the dictation leaves: made private or discarded since, it doesn't. Nor
            # with the cloud turned off: only_here finds the run, or this look finds the change.
            with self._lock:
                self._stop_run = kill
            if not self._still_shadowable(job.transcript_id) or not self._may_ask(job):
                over()
                raise ProviderError("No longer shadowed: private, discarded or turned off")
            return over

        row = self.store.get(job.transcript_id)
        about = outbound.about(
            gate,
            "shadow",
            words=outbound.words(job.pasted),
            items=[outbound.item(row)] if row else [],
        )
        return cli.model or cli.name, lambda prompt: cli.complete(
            SHADOW_SYSTEM, prompt, timeout=ANSWER_TIMEOUT, gate=about
        )


def provider_choices(
    current: str = "",
    *,
    find: Callable[[str], str | None] | None = None,
    llama_server: str = "",
) -> list[dict[str, Any]]:
    """The choices for Settings' shadow cleanup: off, the editor (and whether llama-server is
    here), the notes model, and each CLI that is installed (or chosen), with what it sends."""

    find = find or find_cli
    choices: list[dict[str, Any]] = [
        {"id": "", "label": "Off"},
        {
            "id": "editor",
            "label": "Talkies cleanup editor (experimental)",
            "installed": find_llama_server(llama_server, find=find) is not None,
        },
        {"id": "local", "label": "A model on this computer"},
    ]
    for choice, provider_id in CLI_IDS.items():
        cls, command = CLI_PROVIDERS[provider_id]
        executable = find(command)
        if not executable and choice != current:
            continue
        provider = cls(executable or command)
        choices.append(
            {
                "id": choice,
                "name": provider.program,
                "company": provider.company,
                "label": f"{provider.program}, on your {provider.plan}",
                "consent": shadow_consent(provider.company, provider.program, provider.caveat),
                "installed": bool(executable),
            }
        )
    return choices


def shadow_consent(company: str, program: str, caveat: str = "") -> str:
    """What choosing a CLI for the shadow cleanup sends, and to whom, as Settings says it."""

    consent = (
        f"Each dictation you paste is sent to {company} through {program}, with what the speech "
        "recognizer heard, to be cleaned up a second time for comparison. Private dictations "
        "never are, and nothing else is sent: no audio, meetings or other history."
    )
    return f"{consent} {caveat}" if caveat else consent


def stats(store: TranscriptStore, days: int = STATS_DAYS) -> dict[str, int]:
    """How many dictations of the last ``days`` days have a shadow version, how many of those
    differ from what was pasted, how many the edit check would have held back, and how many
    shadows failed. Counts only."""

    since = (datetime.now().astimezone() - timedelta(days=days)).isoformat()
    return store.shadow_counts(since)


def parse_since(value: str, now: datetime | None = None) -> datetime | None:
    """``--since``: "7d", "12h", "30m" or "2w" ago, or a date ("2026-12-01"); None for "all"."""

    now = now or datetime.now().astimezone()
    value = value.strip().lower()
    if value in {"", "all"}:
        return None
    match = re.fullmatch(r"(\d+)\s*([mhdw])", value)
    if match:
        amount, unit = int(match.group(1)), match.group(2)
        span = {"m": "minutes", "h": "hours", "d": "days", "w": "weeks"}[unit]
        return now - timedelta(**{span: amount})
    try:
        stamp = datetime.fromisoformat(value)
    except ValueError as exc:
        raise ValueError(f"--since: 7d, 12h, 2w or a date, not {value!r}") from exc
    return stamp if stamp.tzinfo else stamp.astimezone()


def export_lines(store: TranscriptStore, since: datetime | None = None) -> list[dict[str, Any]]:
    """The dictations with a shadow version (never a private one), oldest first, as lines for
    offline judging: what was heard, what was pasted, and the shadow's version."""

    lines: list[dict[str, Any]] = []
    for row in store.shadowed(since.isoformat() if since else None):
        metadata = json.loads(str(row.get("metadata_json") or "{}"))
        record = metadata.get("shadow")
        if not isinstance(record, dict) or not isinstance(record.get("text"), str):
            continue
        # The text as the shadow saw it (kept with its version); older records: the text as first
        # pasted, where a spoken edit changed it since.
        edit = metadata.get("spoken_edit")
        pasted = record.get("pasted")
        if not isinstance(pasted, str):
            pasted = edit.get("original") if isinstance(edit, dict) else None
        lines.append(
            {
                "id": int(row["id"]),
                "created_at": str(row["created_at"]),
                "app": row.get("app_name") or "",
                "raw_text": str(row.get("raw_text") or ""),
                "pasted": str(pasted if isinstance(pasted, str) else row.get("text") or ""),
                "shadow": record["text"],
                "provider": str(record.get("provider") or ""),
                "model": str(record.get("model") or ""),
                "guard": str((record.get("guard") or {}).get("code") or ""),
            }
        )
    return lines


def default_export_path(now: datetime | None = None) -> Path:
    now = now or datetime.now().astimezone()
    return state_dir() / "shadow" / f"shadow-{now.strftime('%Y-%m-%d-%H%M%S')}.jsonl"


def export(
    store: TranscriptStore, out: Path | None = None, since: datetime | None = None
) -> tuple[Path, int]:
    """Write export_lines to ``out`` (by default under Talkies' state folder), readable by the
    owner alone: (where, how many lines)."""

    lines = export_lines(store, since)
    path = out or default_export_path()
    text = "".join(json.dumps(line, ensure_ascii=True) + "\n" for line in lines)
    write_private_file(path, text)
    os.chmod(path, 0o600)
    return path, len(lines)
