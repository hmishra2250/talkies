"""The update explanation waits for a healthy Home and remembers only dismissal."""

from pathlib import Path

import pytest
from test_web_app import run_page
from test_web_setup import HOME, SETUP

from talkies.first_run import Progress

HEALTHY = SETUP + HOME + "setup.talk_key.works = true;\n"


def test_returning_users_find_the_new_features_without_recording(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        HEALTHY
        + """
await open();
return { updates: part("home-whats-new"), requests: asked(),
  marked: H.sent("/api/setup").filter((r) => r.method === "POST").length };
""",
    )
    assert "What’s new in Talkies" in result["updates"]
    assert "Check details" in result["updates"]
    assert "Reuse a phrase" in result["updates"]
    assert "Recover a missed paste" in result["updates"]
    assert 'data-page-link="history"' in result["updates"]
    assert 'data-page-link="dictionary"' in result["updates"]
    assert 'aria-labelledby="home-update-title"' in result["updates"]
    assert result["requests"] == []
    assert result["marked"] == 0


@pytest.mark.parametrize(
    "change",
    [
        "S.setup.steps.push(HOME_UPDATE)",
        "S.count = 0",
        "S.offline = true",
        "document.hidden = true",
        'S.service.state = "recording"',
        "S.service.busy = true",
        "S.service.writing_up = [3]",
        "S.service.separating = [3]",
        "S.service.model_ready = false",
        'S.setup.access = [{ key: "microphone", state: "unasked" }]',
        'S.setup.access = [{ key: "accessibility", state: "limited" }]',
        "S.setup.talk_key.needs_restart = true",
        'S.setup.state = "started"',
        "S.setupOpen = true",
        "S.recall.to_retry = { count: 1, id: 3, created_at: new Date().toISOString() }",
        "S.recall.to_copy = { id: 3, created_at: new Date().toISOString() }",
    ],
)
def test_explanation_waits_for_prerequisites_and_pending_work(tmp_path: Path, change: str) -> None:
    result = run_page(
        tmp_path,
        HEALTHY + "await open();\n" + change + "; return homeUpdates();",
    )
    assert result == ""


def test_dismissal_survives_reloading(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        HEALTHY
        + """
await open();
await homeAction("home-update-dismiss", { dataset: {} });
await open();
return { updates: part("home-whats-new"), steps: setup.steps,
  writes: H.sent("/api/setup").filter((r) => r.method === "POST").map((r) => r.body) };
""",
    )
    assert result["updates"] == ""
    assert result["steps"] == ["updates-2026-12"]
    assert result["writes"] == [{"step": "updates-2026-12"}]


def test_failed_dismissal_can_be_retried(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        HEALTHY
        + """
await open();
const save = H.routes["/api/setup"];
H.routes["/api/setup"] = (request) => request.method === "POST"
  ? { ok: false, error: "Disk is full" } : save(request);
await homeAction("home-update-dismiss", { dataset: {} });
const failed = { updates: part("home-whats-new"), steps: [...S.setup.steps],
  error: nodes.toast.textContent };
H.routes["/api/setup"] = save;
await homeAction("home-update-dismiss", { dataset: {} });
return { failed, updates: part("home-whats-new") };
""",
    )
    assert "What’s new" in result["failed"]["updates"]
    assert " disabled" not in result["failed"]["updates"]
    assert result["failed"]["steps"] == []
    assert "Disk is full" in result["failed"]["error"]
    assert result["updates"] == ""


def test_second_dismissal_waits_for_pending_write(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        HEALTHY
        + """
await open();
let finish;
const save = H.routes["/api/setup"];
H.routes["/api/setup"] = (request) => request.method === "POST"
  ? new Promise((resolve) => { finish = () => resolve(save(request)); }) : save(request);
const first = homeAction("home-update-dismiss", { dataset: {} });
await H.advance(0);
const pending = part("home-whats-new");
await homeAction("home-update-dismiss", { dataset: {} });
const writes = H.sent("/api/setup").filter((r) => r.method === "POST").length;
finish();
await first;
return { pending, writes, updates: part("home-whats-new") };
""",
    )
    assert "Saving…" in result["pending"]
    assert result["writes"] == 1
    assert result["updates"] == ""


def test_milestone_is_saved_without_changing_setup_completion() -> None:
    progress = Progress()
    before = progress.read()
    progress.mark(step="updates-2026-12")
    saved = Progress().read()
    assert saved["state"] == before["state"]
    assert saved["steps"] == before["steps"] + ["updates-2026-12"]
    assert progress.path.stat().st_mode & 0o777 == 0o600
