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
setup.talk_key.works = true;  // a healthy installation, with no pending keyboard repair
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


def test_a_quiet_home_offers_the_days_update_and_the_talk_key_stays_small(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        USED
        + """
await open();
return { top: part("home-top"), talk: part("home-talk"), fix: part("home-fix"),
  memory: part("home-memory") };
""",
    )
    assert '<h2 class="big">Review your day</h2>' in result["top"]
    assert 'data-action="home-day"' in result["top"]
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
    assert "One recording needs transcription" in result["lost"]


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
    assert "One recording needs transcription" in result["before"]["top"]
    assert "Your audio is saved" in result["before"]["top"] and "in Mail" in result["before"]["top"]
    assert "Listen" in result["before"]["top"] and "Try again" in result["before"]["top"]
    assert "needs transcription" not in result["before"]["fix"]
    assert result["sent"] == 1 and result["after"] == ""
    assert "Review your day" in result["top"]


def test_a_microphone_that_macos_refuses_is_said_on_home(tmp_path: Path) -> None:
    """The banner shows a denied or pending microphone once, with the right action."""

    result = run_page(
        tmp_path,
        USED
        + """
service = { ...service, permissions: { input_monitoring: true, accessibility: true } };
setup.access = [{ key: "input_monitoring", state: "allowed" },
  { key: "accessibility", state: "allowed" }, { key: "microphone", state: "needed" }];
await open();
await click({action:"access-review"});
const refused = accessSheet.innerHTML;
await click({action:"access-close"});
setup.access[2].state = "unasked";
await open();
await click({action:"access-review"});
return { refused, unasked: accessSheet.innerHTML, banner: nodes.banner.innerHTML,
  extra: part("home-fix") };
""",
    )
    assert (
        "Privacy_Microphone" in result["refused"] and "access-microphone" not in result["refused"]
    )
    assert "Test mic" in result["unasked"] and "access-microphone" in result["unasked"]
    assert "Privacy_Microphone" not in result["unasked"]
    assert "Microphone" in result["banner"] and "access-review" in result["banner"]
    assert "access-review" not in result["extra"] and "Privacy_" not in result["banner"]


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
    assert 'data-action="home-day"' in result["recent"]
    assert 'data-action="palette"' in result["nav"] and "Find or do" in result["nav"]


def test_meeting_first_users_get_the_next_useful_action(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        USED
        + """
H.routes["/api/stats"] = () => ({ ok: true, stats: {
  count: 1, by_status: { saved: 1 }, by_mode: { meeting: 1 } } });
dictated = [];
recall = { ...recall, latest: from, written: 1 };
await open();
const ready = { top: part("home-top"), recent: part("home-recent"), talk: part("home-talk") };
recall = { ...recall, yours: 1, open_actions: 1,
  actions: [{ ...from, text: "You: send the runbook", whose: "you", done: false }] };
await open();
return { ready, waiting: part("home-top") };
""",
    )
    assert "Review your day" in result["ready"]["top"]
    assert 'data-action="home-day"' in result["ready"]["top"]
    assert 'data-action="home-day"' in result["ready"]["recent"]
    assert "Private recordings stay out" in result["ready"]["top"]
    assert "Hold" in result["ready"]["talk"]
    assert "One thing to do" in result["waiting"]


def test_a_complete_missed_paste_leads_to_the_saved_words_without_previewing_them(
    tmp_path: Path,
) -> None:
    result = run_page(
        tmp_path,
        USED
        + NEXT.replace("CALL", "false")
        + """
recall = { ...recall, to_copy: { id: 8, app_name: "Mail <draft>",
  created_at: new Date().toISOString() } };
await open();
return { top: part("home-top"), next: part("home-next"), fix: part("home-fix") };
""",
    )
    assert "Your words are saved" in result["top"]
    assert "Mail &lt;draft&gt;" in result["top"]
    assert 'data-action="open-item" data-id="8"' in result["top"]
    assert "Review and copy" in result["top"]
    assert "Design &lt;review&gt;" in result["next"]
    assert 'data-id="8"' not in result["fix"]
    assert "Third" not in result["top"] and "First" not in result["top"]


def test_home_keeps_cached_work_when_a_reload_fails_and_can_retry(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        USED
        + """
recall = { ...recall, yours: 1, open_actions: 1,
  actions: [{ ...from, text: "You: send the runbook", whose: "you", done: false }] };
await open();
const success = H.routes["/api/home"];
H.routes["/api/home"] = () => ({ ok: false, error: "The service is busy" });
await loadRecall();
updateHome();
const failed = { top: part("home-top"), memory: part("home-memory"), fix: part("home-fix") };
H.routes["/api/home"] = success;
await homeAction("home-refresh", {});
return { failed, restored: part("home-fix") };
""",
    )
    assert "One thing to do" in result["failed"]["top"]
    assert "send the runbook" in result["failed"]["memory"]
    assert "Showing the last loaded" in result["failed"]["fix"]
    assert 'data-action="home-refresh"' in result["failed"]["fix"]
    assert ">Try again</button>" in result["failed"]["fix"]
    assert "last loaded" not in result["restored"]


def test_home_never_restores_content_invalidated_during_a_read(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        USED
        + """
await open();
H.routes["/api/home"] = () => { savedContentRevision += 1; S.recall = null; return recall; };
await loadRecall();
updateHome();
return { recall: S.recall, memory: part("home-memory"), fix: part("home-fix") };
""",
    )
    assert result["recall"] is None and result["memory"] == ""
    assert "Couldn’t load" in result["fix"] and 'data-action="home-refresh"' in result["fix"]


def test_active_dictation_leads_over_saved_work_and_has_a_stop_button(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        USED
        + """
service = { ...service, state: "recording", mode: "dictation" };
recall = { ...recall, to_copy: { id: 8, created_at: new Date().toISOString() } };
await open();
return { top: part("home-top"), next: part("home-next"), acts: part("home-acts") };
""",
    )
    assert "Recording a dictation" in result["top"]
    assert 'data-action="home-dictation-stop"' in result["top"]
    assert result["next"] == "" and result["acts"] == ""


def test_a_private_only_history_is_opened_directly_without_promising_an_update(
    tmp_path: Path,
) -> None:
    result = run_page(
        tmp_path,
        USED
        + """
dictated = [{ ...said(5, "Private words"), metadata: { private: true } }];
recall = { ...recall, latest: null, written: 0 };
await open();
return part("home-top");
""",
    )
    assert "Your recordings are here" in result
    assert 'data-page-link="history"' in result and "Review and copy an update" not in result
    assert "Private words" not in result


def test_an_older_failed_home_read_cannot_hide_a_newer_success(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        USED
        + """
await open();
let answer;
H.routes["/api/home"] = () => new Promise((resolve) => { answer = resolve; });
const older = loadRecall();
await H.advance(0);
H.routes["/api/home"] = () => ({ ...recall, yours: 2, open_actions: 2 });
await loadRecall();
answer({ ok: false, error: "The service is busy" });
await older;
updateHome();
return { top: part("home-top"), fix: part("home-fix") };
""",
    )
    assert "Two things to do" in result["top"]
    assert "Couldn’t load" not in result["fix"]


def test_authentication_refusal_clears_cached_home_words(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        USED
        + """
await open();
H.routes["/api/home"] = () => ({ ok: false, auth: true, error: "Open Talkies again" });
await loadRecall();
updateHome();
return { recall: S.recall, memory: part("home-memory"), fix: part("home-fix") };
""",
    )
    assert result["recall"] is None and result["memory"] == ""
    assert 'data-action="home-refresh"' in result["fix"]


@pytest.mark.parametrize("days_ago", [0, 1, 4])
def test_home_opens_the_actual_latest_day_instead_of_a_previously_viewed_range(
    tmp_path: Path, days_ago: int
) -> None:
    result = run_page(
        tmp_path,
        USED
        + f"const daysAgo = {days_ago};"
        + """
const today = isoDay(new Date());
const wanted = shiftDay(today, -daysAgo);
dictated = [{ ...said(8, "The first actual dictation"), created_at: `${wanted}T10:00:00` }];
recall = { ...recall, latest: null };
S.day = { ...S.day, first: "2020-01-01", days: 7, loaded: true };
H.routes["/api/day"] = ({ query }) => ({ ok: true,
  first: new URLSearchParams(query).get("first"), days: 1, today,
  items: [], private: 0, before: null, after: null, words: 0,
  update: { did: [], todo: [] } });
await open();
const top = part("home-top");
await homeAction("home-day", {});
await H.advance(0);
return { top, wanted, first: S.day.first, span: S.day.days, page: S.page,
  requested: H.requests.filter((r) => r.path === "/api/day").map((r) => r.query),
  head: part("day-head") };
""",
    )
    assert 'data-action="home-day"' in result["top"]
    assert result["first"] == result["wanted"] and result["span"] == 1
    assert result["page"] == "day"
    assert result["requested"] == [f"first={result['wanted']}&days=1"]
    assert 'data-action="day-copy" data-focus="day-copy" disabled' in result["head"]


def test_a_home_day_removed_after_rendering_opens_history_instead_of_an_empty_day(
    tmp_path: Path,
) -> None:
    result = run_page(
        tmp_path,
        USED
        + """
await open();
S.recent = [];
S.recall = null;
await homeAction("home-day", {});
await H.advance(0);
return S.page;
""",
    )
    assert result == "history"


def test_putting_away_a_missed_paste_only_hides_that_reminder(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        USED
        + """
recall = { ...recall, to_copy: { id: 8, app_name: "Mail", created_at: "2026-12-27T20:00:00Z" } };
await open();
const top = () => part("home-top");
const first = top();
const dismiss = (id) => homeAction("home-hide-copy", {dataset:{id}});
await dismiss("7");
const stale = top();
const writes = () => H.requests.filter(r=>r.method==="POST").length;
const before = writes();
await dismiss("8");
updateHome();
const after = top();
const storedKey = keptChoice("paste-dismissed", "");
S.recall.to_copy = { ...S.recall.to_copy, id:9, created_at:"2026-12-28T10:30:00Z" };
updateHome();
return { first, stale, after, kept:storedKey, replacement:top(), writes:writes()-before };
""",
    )
    assert 'data-action="home-hide-copy"' in result["first"]
    assert result["stale"] == result["first"]
    assert "Review and copy" not in result["after"]
    assert "Review and copy" in result["replacement"] and 'data-id="9"' in result["replacement"]
    assert "Mail" not in result["kept"] and result["writes"] == 0


def test_multiple_recoverable_recordings_have_one_clear_review_action(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        USED
        + """
recall = { ...recall, to_retry: { count: 22, id: 2, mode: "dictation", seconds: 41,
  app_name: "Mail", created_at: new Date().toISOString() } };
await open();
const before = { top: part("home-top"), fix: part("home-fix") };
await homeAction("home-lost", { dataset: {} });
await H.advance(0);
return { before, page: S.page, filter: S.hist.filter };
""",
    )
    assert "22 recordings need transcription" in result["before"]["top"]
    assert "Your audio is saved" in result["before"]["top"]
    assert "Review recordings" in result["before"]["top"]
    assert 'data-action="home-lost"' in result["before"]["top"]
    assert "transcription" not in result["before"]["fix"]
    assert result["page"] == "history" and result["filter"] == "failed"


def test_recording_recovery_keeps_personal_todo_priority(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        USED
        + """
recall = { ...recall, yours: 3, open_actions: 5,
  to_retry: { count: 22, id: 2, mode: "dictation", created_at: new Date().toISOString() } };
await open();
return { top: part("home-top"), fix: part("home-fix") };
""",
    )
    assert "Three things to do" in result["top"]
    assert "5 are open with everybody’s" in result["top"]
    assert "22 recordings" not in result["top"]
    assert "22 recordings need transcription" in result["fix"]
    assert "Review recordings" in result["fix"]
    assert 'class="row home-row"' in result["fix"]
