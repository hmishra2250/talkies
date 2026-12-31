"""The panel explains the lifecycle of its transcript using the meeting's actual engine."""

from pathlib import Path

import pytest
from test_web_app import MEETING, NODE, run_page
from test_web_live_panel import LIVE, PANEL

pytestmark = pytest.mark.skipif(NODE is None, reason="node runs the window's script")


def panel(tmp_path, body):
    return run_page(tmp_path, MEETING + LIVE + body, search=PANEL)


def test_live_model_and_draft_status_follow_the_recording(tmp_path: Path) -> None:
    result = panel(
        tmp_path,
        """
let now = live("A", { mode: "meeting", speech_model: "Parakeet v3", speech_model_ready: true,
  partial_segments: [line(0, "Move the launch")] });
H.routes["/api/live"] = () => now;
go("live");
await H.advance(0);
const status = () => ({ phase: region("lp-phase").textContent,
  detail: region("lp-detail").textContent, engine: region("lp-engine").textContent });
const recording = status();
now = { ...now, paused: "2026-12-31T05:00:00Z" };
await tick();
return { recording, paused: status(), unchanged: Boolean(linesBox()) };
""",
    )
    assert result["recording"] == {
        "phase": "Recording",
        "detail": "Recent words may change as you speak.",
        "engine": "Parakeet v3",
    }
    assert result["paused"]["phase"] == "Paused"
    assert result["paused"]["detail"] == "Nothing is being recorded."
    assert result["unchanged"]


def test_model_load_and_failure_are_not_reported_as_a_working_dictation_engine(
    tmp_path: Path,
) -> None:
    result = panel(
        tmp_path,
        """
S.service = { model: "Native Nano", model_loaded: true };
let now = live("A", { mode: "meeting" });
H.routes["/api/live"] = () => now;
go("live");
await H.advance(0);
const unknown = { text: region("lp-engine").textContent, hidden: region("lp-engine").hidden };
now = { ...now, speech_model: "Parakeet v3", speech_model_ready: false };
await tick();
const preparing = region("lp-engine").textContent;
now = { ...now, error: "worker failed" };
await tick();
return { unknown, preparing, phase: region("lp-phase").textContent,
  detail: region("lp-detail").textContent, failedEngine: region("lp-engine").textContent };
""",
    )
    assert result["unknown"] == {"text": "", "hidden": True}
    assert result["preparing"] == "Preparing Parakeet v3"
    assert result["phase"] == "Captions unavailable"
    assert result["failedEngine"] == "Parakeet v3"
    assert (
        result["detail"]
        == "Recording continues. Talkies will try the full recording when you stop."
    )


def test_finishing_keeps_the_last_lines_and_cannot_pause_or_copy_the_ended_recording(
    tmp_path: Path,
) -> None:
    result = panel(
        tmp_path,
        """
let now = live("A", { mode: "meeting", pending_seconds: 12, segments: [line(1, "Launch Monday.")],
  speech_model: "Parakeet v3", speech_model_ready: true });
H.routes["/api/live"] = () => now;
go("live");
await H.advance(0);
now = { ...now, active: false, finishing: true, partial_segments: [line(4, "Old draft")] };
await tick();
return { phase: region("lp-phase").textContent, detail: region("lp-detail").textContent,
  transcript: linesBox().innerHTML, pause: region("lp-pause").hidden,
  copy: region("lp-copy").hidden, chat: Boolean(region("chat")),
  start: nodes.page.innerHTML.includes('data-action="mtg-start"') };
""",
    )
    assert result["phase"] == "Finishing transcript"
    assert result["detail"] == "Recording stopped. Saving the last words."
    assert "Launch Monday." in result["transcript"]
    assert "Old draft" not in result["transcript"]
    assert result["pause"] and result["copy"]
    assert not result["chat"] and not result["start"]


def test_saved_transcript_has_a_direct_open_action_without_claiming_failed_work_is_ready(
    tmp_path: Path,
) -> None:
    result = panel(
        tmp_path,
        """
H.routes["/api/history"] = () => ({ ok: true, items: [meeting(7)] });
go("live");
await H.advance(0);
const saved = nodes.page.innerHTML;
S.meetings = [meeting(8, { status: "failed", text: "" })];
updatePage();
return { saved, failed: nodes.page.innerHTML };
""",
    )
    assert "Transcript ready" in result["saved"]
    assert 'data-action="open-item" data-id="7"' in result["saved"]
    assert "Open transcript" in result["saved"]
    assert "Transcript ready" not in result["failed"]
    assert "Needs attention" in result["failed"]
    assert 'data-action="open-item" data-id="8"' in result["failed"]


def test_meetings_page_keeps_finishing_words_without_editable_live_controls(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + LIVE
        + """
let now = live("A", { mode: "meeting", pending_seconds: 12, segments: [line(1, "Launch Monday.")],
  speech_model: "Parakeet v3", speech_model_ready: true });
H.routes["/api/live"] = () => now;
go("meetings");
await H.advance(0);
const initial = { phase: region("mtg-phase").textContent,
  engine: region("mtg-engine").textContent };
now = { ...now, active: false, finishing: true, partial_segments: [line(5, "Old draft")] };
await tick();
return { initial, phase: region("mtg-phase").textContent,
  clock: region("mtg-clock").textContent,
  lines: region("mtg-lines").innerHTML, actions: region("mtg-acts").innerHTML,
  notes: Boolean(nodes.page.querySelector('[data-input="mtg-notes"]')),
  chat: Boolean(region("chat")), sound: Boolean(region("sound-check")) };
""",
    )
    assert result["initial"] == {"phase": "Recording", "engine": "Parakeet v3"}
    assert result["phase"] == "Finishing transcript"
    assert "Launch Monday." in result["lines"] and "Old draft" not in result["lines"]
    assert result["actions"] == ""
    assert "catching up" not in result["clock"]
    assert not result["notes"] and not result["chat"] and not result["sound"]


def test_live_capabilities_reflect_the_recording_and_speaker_failure(tmp_path: Path) -> None:
    result = panel(
        tmp_path,
        """
let now = live("A", {mode:"meeting", draft_captions:false});
H.routes["/api/live"] = () => now;
go("live");
await H.advance(0);
const detail = () => region("lp-detail").textContent;
const stable = detail();
now = {...now, voices:{}, draft_captions:true};
await tick();
const active = detail();
now = {...now, speakers_error:"private diagnostic"};
await tick();
return {stable,active,error:detail()};
""",
    )
    assert "complete lines" in result["stable"] and "labels off" in result["stable"]
    assert "Recent words" in result["active"] and "labels on" in result["active"]
    assert "labels unavailable" in result["error"] and "private" not in result["error"]
