"""The check is opt-in, bounded, and scoped to the visible Meetings page."""

from pathlib import Path

from test_web_app import MEETING, run_page

CHECK = """
let counter = 0;
H.routes["/api/meeting/sound-check"] = (request) => {
  if (request.body.action === "stop") return { ok: true, state: "stopped" };
  return { ok: true, id: "check-1", state: counter++ > 2 ? "finished" : "checking",
    microphone: { state: "listening", heard: true, level: 0.7, source: "Headset" },
    call: { state: "listening", heard: false, level: 0, silent: true,
      source: "All system audio" } };
};
go("meetings");
await H.advance(0);
"""


def test_opening_meetings_does_not_open_audio_inputs(tmp_path: Path):
    result = run_page(
        tmp_path,
        MEETING
        + CHECK
        + """
return { html: region("sound-check").innerHTML,
  calls: H.sent("/api/meeting/sound-check").length };
""",
    )
    assert result["calls"] == 0
    assert "Check sound" in result["html"]
    assert "No audio is saved or sent" in result["html"]


def test_a_check_shows_separate_sources_and_does_not_claim_silence_is_success(tmp_path: Path):
    result = run_page(
        tmp_path,
        MEETING
        + CHECK
        + """
await click({ action: "sound-check-start" });
const html = region("sound-check").innerHTML;
await H.advance(1600);
return { html, finished: region("sound-check").innerHTML,
  commands: H.sent("/api/meeting/sound-check").map(r => r.body.action) };
""",
    )
    assert "Microphone" in result["html"] and "Call audio" in result["html"]
    assert "Headset" in result["html"] and "All system audio" in result["html"]
    assert "Sound detected" in result["html"] and "No sound detected" in result["html"]
    assert "output device" in result["html"]
    assert "Sound check ended" in result["finished"]
    assert result["commands"] == ["start", "read", "read", "read"]


def test_leaving_the_page_stops_inputs_and_cancels_polling(tmp_path: Path):
    result = run_page(
        tmp_path,
        MEETING
        + CHECK
        + """
await click({ action: "sound-check-start" });
go("history");
await H.advance(1600);
return H.sent("/api/meeting/sound-check").map(r => r.body);
""",
    )
    assert result == [{"action": "start"}, {"action": "stop", "id": "check-1"}]


def test_a_late_start_response_is_stopped_after_leaving_the_page(tmp_path: Path):
    result = run_page(
        tmp_path,
        MEETING
        + CHECK
        + """
let reply;
H.routes["/api/meeting/sound-check"] = (request) => request.body.action === "start"
  ? new Promise(resolve => { reply = resolve; }) : { ok: true, state: "stopped" };
const starting = click({ action: "sound-check-start" });
await H.advance(0);
go("history");
reply({ ok: true, state: "checking", id: "late" });
await starting;
await H.advance(1000);
return H.sent("/api/meeting/sound-check").map(r => r.body);
""",
    )
    assert result == [{"action": "start"}, {"action": "stop", "id": "late"}]


def test_a_recording_starting_closes_the_sound_check(tmp_path: Path):
    result = run_page(
        tmp_path,
        MEETING
        + CHECK
        + """
await click({ action: "sound-check-start" });
S.live = live("meeting-now");
updateMeetings();
await H.advance(800);
return { requests: H.sent("/api/meeting/sound-check").map(r => r.body.action),
  check: Boolean(region("sound-check")) };
""",
    )
    assert result == {"requests": ["start", "stop"], "check": False}


def test_hiding_the_page_stops_the_check_at_the_next_poll(tmp_path: Path):
    result = run_page(
        tmp_path,
        MEETING
        + CHECK
        + """
await click({ action: "sound-check-start" });
document.hidden = true;
await H.advance(1200);
return H.sent("/api/meeting/sound-check").map(r => r.body.action);
""",
    )
    assert result == ["start", "stop"]
