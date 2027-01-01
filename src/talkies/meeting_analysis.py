"""Serial, best-effort meeting write-ups. The queue holds identities, never transcripts.

Only a freshly saved meeting can enter automatically, and only for a local writer.
A manual batch is bound to the meetings and model previewed, never a fresh search.
"""

from __future__ import annotations

import logging
import secrets
import threading
import time
from collections import deque
from dataclasses import asdict, dataclass
from typing import TYPE_CHECKING, Any

from . import earlier_text, notefile, outbound
from .llm.base import ProviderError, SendingOff
from .platform import in_words

if TYPE_CHECKING:
    from .daemon import TalkiesService

LOG = logging.getLogger(__name__)
CHANGED = "Meeting notes settings changed. Check the meetings again."


class SyncWarning(Exception):
    """History was updated but the Markdown file could not be synchronized."""


class Skip(Exception):
    """A reserved meeting was changed, removed, or already written up."""


def settings(service: TalkiesService) -> tuple[str, ...]:
    b = service.config.behavior
    return b.notes_provider, b.notes_provider_model, b.notes_model_url, b.notes_model


@dataclass(frozen=True)
class Job:
    number: int
    created: str
    choice: tuple[str, ...]
    model: dict[str, Any] | None = None  # no preview for automatic, local-only jobs

    def check_settings(self, service: TalkiesService) -> None:
        if self.choice != settings(service):
            raise ValueError(CHANGED)
        if self.model is None and (
            self.choice[0] != "local" or not service.config.behavior.auto_analyze_meetings
        ):
            raise Skip

    def eligible(self, row: dict[str, Any] | None, basis: str = "") -> bool:
        if not row or row["mode"] != "meeting" or row["status"] != "saved":
            return False
        meta = earlier_text.metadata_of(row)
        return (
            row["created_at"] == self.created
            and bool(str(row.get("text") or "").strip())
            and not meta.get("private")
            and not meta.get("summary")
            and not meta.get("corrected")
            and (not basis or notefile.summary_fingerprint(row, meta) == basis)
        )


@dataclass
class Progress:
    running: bool = False
    stopping: bool = False
    total: int = 0
    done: int = 0
    skipped: int = 0
    failed: int = 0
    error: str = ""
    revision: int = 0
    completed_id: int | None = None

    def completed(self, number: int) -> None:
        self.done += 1
        self.revision += 1
        self.completed_id = number


class Analysis:
    def __init__(self, service: TalkiesService):
        self.service = service
        self._lock = threading.Lock()
        self._pending: deque[Job] = deque()
        self._progress = Progress()
        self._preview: tuple[str, float, list[Job]] | None = None
        self._closed = False

    def status(self) -> dict[str, Any]:
        with self._lock:
            return asdict(self._progress)

    def automatic(self, number: int) -> None:
        choice = settings(self.service)
        if choice[0] != "local" or not self.service.config.behavior.auto_analyze_meetings:
            return
        row = self.service.store.get(number)
        if not row:
            return
        job = Job(number, str(row["created_at"]), choice)
        if not job.eligible(row):
            return
        with self._lock:
            if not self._closed and not self._progress.stopping:
                self._enqueue([job])

    def command(self, request: dict[str, Any]) -> dict[str, Any]:
        action = request.get("action")
        if action == "preview":
            choice = settings(self.service)
            rows = self.service.store.meetings_without_notes()
            provider = self.service._notes_provider() if rows else None
            model = provider.describe() if provider else None
            token = secrets.token_urlsafe(24)
            jobs = [Job(number, created, choice, model) for number, created in rows]
            with self._lock:
                self._preview = (token, time.monotonic(), jobs) if model else None
            return {
                "ok": True,
                "count": len(rows),
                "model": model,
                "provider": choice[0],
                "token": token,
            }
        with self._lock:
            if action == "stop":
                self._stop()
            elif action == "start":
                if self._closed or self._progress.running:
                    raise ValueError("Meeting analysis is already running or closing.")
                if not self._preview or request.get("token") != self._preview[0]:
                    raise ValueError("Check the meetings and model again before starting.")
                _, when, jobs = self._preview
                if time.monotonic() - when > 300:
                    raise ValueError("The preview expired. Check the meetings again.")
                jobs[0].check_settings(self.service)
                if (
                    jobs[0].model
                    and jobs[0].model.get("cloud")
                    and request.get("consent") is not True
                ):
                    raise ValueError("Confirm sending these meetings to the selected provider.")
                self._preview = None
                self._enqueue(jobs)
            else:
                raise ValueError("Choose preview, start or stop.")
            return {"ok": True, "meeting_analysis": asdict(self._progress)}

    def _stop(self) -> None:
        self._progress.stopping = self._progress.running
        self._progress.skipped += len(self._pending)
        self._pending.clear()

    def close(self) -> None:
        with self._lock:
            self._closed = True
            self._stop()

    def _enqueue(self, jobs: list[Job]) -> None:
        self._pending.extend(jobs)
        if self._progress.running:
            self._progress.total += len(jobs)
            return
        # Windows may miss the entire run between polls, even for consecutive single calls.
        self._progress = Progress(
            running=True,
            total=len(jobs),
            revision=self._progress.revision,
            completed_id=self._progress.completed_id,
        )
        threading.Thread(target=self._run, daemon=True, name="talkies-meeting-analysis").start()

    def _run(self) -> None:
        service = self.service
        while True:
            with self._lock:
                if not self._pending:
                    self._progress.running = self._progress.stopping = False
                    return
                # Leave work queued while recording or identifying speakers. Stop can clear it.
                job = None
                if not (service._separating or service._writing_up) and service._model_idle():
                    job = self._pending.popleft()
            if job is None:
                time.sleep(0.2)
                continue
            try:
                job.check_settings(service)
                service.write_up_meeting(transcript_id=job.number, analysis=job)
            except (Skip, notefile.ExistingSummary) as exc:
                with self._lock:
                    self._progress.skipped += 1
                    if str(exc):
                        self._progress.error = str(exc)
            except SyncWarning as exc:
                with self._lock:
                    self._progress.completed(job.number)
                    self._progress.error = str(exc)
            except (outbound.Blocked, SendingOff) as exc:
                # "Never send anything" was turned on: it worked, and holds for the rest too.
                with self._lock:
                    self._progress.skipped += 1
                    self._progress.error = str(exc)
                    self._stop()
            except Exception as exc:
                LOG.warning("Analysis of meeting %d failed (%s)", job.number, type(exc).__name__)
                with self._lock:
                    self._progress.failed += 1
                    if isinstance(exc, (ProviderError, ValueError)):
                        self._progress.error = in_words(exc)
                    elif isinstance(exc, TimeoutError):
                        self._progress.error = (
                            "Meeting notes timed out. Check the model and try again."
                        )
                    else:
                        self._progress.error = "Check your meeting notes model and try again."
                    if settings(service) != job.choice:
                        self._progress.error = CHANGED
                        self._stop()
            else:
                with self._lock:
                    self._progress.completed(job.number)
