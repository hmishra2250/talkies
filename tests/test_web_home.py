"""Home, by the state it is in: what leads, and that nothing on it is a dead end (js/home.js)."""

from __future__ import annotations

from pathlib import Path

import pytest
from test_web_app import run_page
from test_web_setup import HOME, SETUP

# Somebody who has dictated often: the talk key no longer leads.
USED = (
    SETUP
    + HOME
    + """
H.routes["/api/stats"] = () =>
  ({ ok: true, stats: { count: 800, by_status: {}, by_mode: { dictation: 800 } } });
const said = (id, text, status = "pasted") =>
  ({ id, text, status, mode: "dictation", app_name: "Slack",
    created_at: new Date().toISOString() });
let dictated = [said(3, "Third"), said(2, "", "failed"), said(1, "First")];
H.routes["/api/history"] = () => ({ ok: true, items: dictated });
recall = { ...recall, yours: 0, next: null, to_retry: null, actions: [], open_actions: 0,
  decisions: [] };
const key = (pressed, target = null) => {
  const event = { key: pressed, target: target || new H.El("body"), prevented: false,
    preventDefault() { event.prevented = true; } };
  homeKey(event);
  return event.prevented;
};
"""
)


def test_nothing_waiting_is_said_and_the_talk_key_stays_small(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        USED
        + """
await open();
return { top: part("home-top"), talk: part("home-talk"), fix: part("home-fix"),
  memory: part("home-memory") };
""",
    )
    assert '<h2 class="big">Nothing waiting</h2>' in result["top"]
    assert '<p class="hold">Hold' in result["talk"] and "to talk" in result["talk"]
    assert result["fix"] == "" and result["memory"] == ""  # nothing is filled in to look busy


def test_what_is_yours_to_do_leads_in_words(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        USED
        + """
recall = { ...recall, yours: 2, open_actions: 3, actions: [
  { ...from, text: "You: send Priya the runbook", say: "Send Priya the runbook",
    whose: "you", done: false },
  { ...from, text: "You: call the venue", say: "Call the venue", whose: "you", done: false },
  { ...from, text: "Ana: send the draft", say: "Ana: send the draft",
    whose: "others", done: false }] };
await open();
return { top: part("home-top"), memory: part("home-memory") };
""",
    )
    assert "Two things to do" in result["top"]
    # Every number says what it counts, and is found again where it leads.
    assert "3 are open with everybody’s." in result["top"]
    assert "Send Priya the runbook" in result["memory"] and ">You:" not in result["memory"]
    assert "Ana" not in result["memory"] and "Show all 3" in result["memory"]


def test_what_is_due_leads_in_the_big_line_and_in_the_list(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        USED
        + """
const due = (when, says) => ({ day: "2026-12-24", when, says });
const mine = (text, more) => ({ ...from, text: `You: ${text}`, say: text, whose: "you",
  done: false, ...more });
recall = { ...recall, yours: 4, open_actions: 7, due: { today: 1, late: 2 }, actions: [
  mine("Send the <numbers>", { due: due("today", "Due today") }),
  mine("Pay the bill", { due: due("late", "Was due Tuesday") }),
  mine("Call Bo", { due: due("later", "Due Friday") })] };
await open();
const top = part("home-top"), memory = part("home-memory");
H.routes["/api/home/action"] = () => ({ ok: true, done: true });
const tick = async (index) => {
  onChange({ target: { dataset: { input: "home-tick", index }, checked: true } });
  await H.advance(0);
  return part("home-top");
};
const ticked = await tick("0");
const only = async (more) => { recall = { ...recall, actions: [], ...more };
  await open(); return part("home-top"); };
return { top, memory, ticked,
  late: await only({ yours: 1, open_actions: 1, due: { today: 0, late: 1 } }),
  lost: await only({ yours: 0, open_actions: 2, due: { today: 0, late: 0 },
    to_retry: { count: 1, id: 3, mode: "dictation", created_at: from.created_at } }) };
""",
    )
    assert "One thing due today, two late" in result["top"]
    assert "You have 4 open to-dos, 7 with everybody’s." in result["top"]
    assert '<b class="due now">Due today</b> · ' in result["memory"]
    assert '<b class="due">Due Friday</b> · ' in result["memory"]
    assert "due-b" not in result["memory"]  # a day is set in To-dos
    # One ticked here no longer counts, at once.
    assert "Two things are late" in result["ticked"]
    assert "You have 3 open to-dos, 6 with everybody’s." in result["ticked"]
    assert "One thing is late" in result["late"] and "everybody" not in result["late"]
    assert "One thing waiting" in result["lost"]


NEXT = """
recall = { ...recall, yours: 2, next: { title: "Design <review>", uid: "u1",
  start: new Date(Date.now() + 11 * 60000 - 500).toISOString(),
  end: new Date(Date.now() + 41 * 60000).toISOString(),
  people: ["Priya", "Leo"], call: CALL,
  line: { text: "You owe Priya the runbook", meeting_id: 9 } } };
await open();
"""


@pytest.mark.parametrize("call", ["true", "false"])
def test_the_next_meeting_leads_with_its_one_line_and_a_way_in(tmp_path: Path, call: str) -> None:
    result = run_page(
        tmp_path,
        USED
        + NEXT.replace("CALL", call)
        + """
const top = part("home-top");
const button = { dataset: { uid: "u1", start: recall.next.start,
  ...(CALL ? { join: "1" } : {}) } };
await homeAction("home-next", button);
return { top, sent: H.sent("/api/home/next").map((r) => r.body) };
""".replace("CALL", call),
    )
    assert "Design &lt;review&gt; in 11 min" in result["top"]
    assert "with Priya and Leo" in result["top"]
    assert 'data-id="9"' in result["top"] and "You owe Priya the runbook" in result["top"]
    assert ("Join and record" in result["top"]) == (call == "true")
    assert ("Record it" in result["top"]) == (call == "false")
    assert result["sent"][0]["uid"] == "u1"
    assert result["sent"][0].get("join", False) == (call == "true")


def test_a_recording_that_was_not_written_can_be_tried_again_here(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        USED
        + """
recall = { ...recall, to_retry: { count: 1, id: 2, mode: "dictation", seconds: 41,
  app_name: "Mail", created_at: new Date().toISOString() } };
H.routes["/api/transcripts/2/retry"] = () => {
  recall = { ...recall, to_retry: null };
  return { ok: true };
};
await open();
const before = { top: part("home-top"), fix: part("home-fix") };
await homeAction("home-retry", { dataset: { id: "2" } });
return { before, after: part("home-fix"), top: part("home-top"),
  sent: H.sent("/api/transcripts/2/retry").length };
""",
    )
    assert "One thing waiting" in result["before"]["top"]
    assert "A dictation wasn’t written" in result["before"]["fix"]
    assert "Its sound is kept" in result["before"]["fix"] and "in Mail" in result["before"]["fix"]
    assert result["sent"] == 1 and result["after"] == ""
    assert "Nothing waiting" in result["top"]


def test_a_microphone_that_macos_refuses_is_said_on_home(tmp_path: Path) -> None:
    """The banner above the page knows of the other two permissions only."""

    result = run_page(
        tmp_path,
        USED
        + """
service = { ...service, permissions: { input_monitoring: true, accessibility: true } };
setup.access = [{ key: "input_monitoring", state: "allowed" },
  { key: "accessibility", state: "allowed" }, { key: "microphone", state: "needed" }];
await open();
const refused = part("home-fix");
setup.access[2].state = "unasked";
await open();
return { refused, unasked: part("home-fix") };
""",
    )
    assert "Talkies can’t hear you yet" in result["refused"]
    assert "macOS isn’t letting it use the microphone" in result["refused"]
    assert 'data-action="setup-open" data-step="access"' in result["refused"]
    assert "paste" not in result["refused"] and "talk key" not in result["refused"]
    assert result["unasked"] == ""  # macOS asks for it at the first dictation


def test_the_last_dictations_are_copied_by_button_and_by_number(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        USED
        + """
await open();
const recent = part("home-recent");
const typing = key("1", new H.El("input"));
const pressed = key("2");
await H.advance(0);
const copied = part("home-recent");
await H.advance(2000);
return { recent, typing, pressed, copied, later: part("home-recent"),
  none: key("9"), first: H.sent("/api/transcripts/1/paste").length,
  third: H.sent("/api/transcripts/3/paste").length };
""",
    )
    assert "Third" in result["recent"] and "First" in result["recent"]
    assert (
        result["recent"].count("<span>Copy</span><kbd") == 2
    )  # the one that failed has no words to copy
    assert not result["typing"] and result["pressed"] and not result["none"]
    assert result["first"] == 1 and result["third"] == 0
    assert "Copied" in result["copied"] and "Copied" not in result["later"]


def test_a_meeting_being_recorded_leads_and_can_be_stopped(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        USED
        + """
H.routes["/api/live"] = () => ({ ok: true, active: true, mode: "meeting",
  calendar: { title: "Weekly planning" },
  started_at: new Date().toISOString(), segments: [] });
H.routes["/api/health"] = () =>
  ({ ok: true, service: { state: "recording", mode: "meeting" }, build: "b1" });
await loadHealth();
await open();
return { top: part("home-top"), talk: part("home-talk"), acts: part("home-acts") };
""",
    )
    assert "Recording Weekly planning" in result["top"]
    assert "to talk" not in result["talk"]  # the key does nothing during a meeting
    assert 'data-action="mtg-stop"' in result["top"]
    assert result["acts"] == ""  # nothing else can be started now, so nothing is offered


def test_a_model_that_answers_brings_the_question_box_back(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        USED
        + """
await open();
const without = part("home-ask");
H.routes["/api/notes-model"] = () =>
  ({ ok: true, model: { model: "m", server: "s", cloud: false }, templates: [] });
await open();
return { without, withOne: part("home-ask") };
""",
    )
    assert result["without"] == ""  # no strip that only says what is missing: Meetings says that
    assert "<input" in result["withOne"] and "Set it up" not in result["withOne"]


def test_a_long_dictation_is_cut_between_words(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        USED
        + """
return { short: firstWords("As it is.", 100),
  long: firstWords("catch up from the notes, all of it", 25),
  one: firstWords("a".repeat(40), 10) };
""",
    )
    assert result == {
        "short": "As it is.",
        "long": "catch up from the notes…",
        "one": "a" * 10 + "…",
    }


def test_the_sidebar_is_silent_when_ready_and_never_transcribes_a_passing_request(
    tmp_path: Path,
) -> None:
    result = run_page(
        tmp_path,
        USED
        + """
const at = async (service) => {
  H.routes["/api/health"] = () => ({ ok: true, build: "b1", service });
  await loadHealth();
  return nodes.sideFoot.hidden ? "" : nodes.sideFoot.dataset.state + nodes.sideFoot.innerHTML;
};
const idle = { state: "idle" };
const busy = { state: "idle", busy: true, model: "small.en" };
const ready = await at(idle);
const passing = await at(busy);
const still = await at(busy);
await at({ state: "recording", mode: "dictation" });
return { ready, passing, still, after: await at(busy) };
""",
    )
    assert result["ready"] == "" and result["passing"] == ""
    assert "Transcribing" in result["still"] and "Transcribing" in result["after"]


def test_how_near_a_meeting_is_stays_true_after_it_began(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        """
const from = (minutes) => startsIn(new Date(Date.now() + minutes * 60000 - 500).toISOString());
return [from(11), from(1), from(-1), from(-20)];
""",
    )
    assert result == ["in 11 min", "in 1 min", "is starting", "began 20 min ago"]


def test_the_year_is_offered_while_people_look_back_and_put_away_for_good(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        USED
        + """
await open();
S.stats = { ...S.stats, total_words: 9000 };
const on = (month, day, year = 2026) => yearOffered(new Date(year, month - 1, day, 9));
const days = [on(12, 19), on(12, 20), on(12, 31), on(1, 1, 2027), on(1, 10, 2027), on(1, 11, 2027)];
const year = yearOffered() || 2026;
yearOffered = () => year;
const offered = homeYear();
S.stats = { ...S.stats, total_words: 100 };
const few = homeYear();
S.stats = { ...S.stats, total_words: 9000 };
await homeAction("home-year", { dataset: { year: String(year), see: "" } });
return { days, offered, few, after: homeYear(), page: S.page };
""",
    )
    assert result["days"] == [0, 2026, 2026, 2026, 2026, 0]
    assert "is ready" in result["offered"] and "See it" in result["offered"]
    assert result["few"] == "" and result["after"] == "" and result["page"] == "home"


def test_home_and_the_sidebar_lead_to_the_day_and_to_everything(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        USED
        + """
await open();
renderNav();
return { recent: part("home-recent"), nav: nodes.nav.innerHTML };
""",
    )
    assert 'data-page-link="day"' in result["recent"]
    assert 'data-action="palette"' in result["nav"] and "Find or do" in result["nav"]
