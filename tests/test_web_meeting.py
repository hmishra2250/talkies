"""A meeting on its own page: opening and leaving it, its transcript as turns, finding in it, naming
its voices by ear, and its player: what is played, what is passed over, and the word being said."""

from __future__ import annotations

from pathlib import Path

from test_web_app import MEETING, run_page

# Three people over a minute and a half, with ten silent seconds; word times for the first line.
TALK = """
const segments = [
  { start: 0, end: 4, speaker: "them", voice: "them-1", text: "Good morning, this is Ines." },
  { start: 4.5, end: 8, speaker: "them", voice: "them-1", text: "I have the new screens." },
  { start: 8, end: 10, speaker: "you", text: "Lovely." },
  { start: 20, end: 24, speaker: "them", voice: "them-2", text: "I was in two of the tests <b>." },
  { start: 24, end: 60, speaker: "them", voice: "them-2",
    text: "One person asked where the screens go, and then said a great deal more about them." },
];
const talk = (metadata = {}, extra = {}) => ({ ...meeting(7),
  text: segments.map((s) => s.text).join(" "),
  duration_seconds: 90, audio_path: "a.wav", words: 40, ...extra,
  metadata: { segments, ...metadata,
    voices: metadata.voices || { "them-1": { name: null, seconds: 8 }, "them-2": { name: "Leo" } },
  } });
let asked = 0; // for when each word was said
const serve = (item) => {
  H.routes["/api/history"] = () => ({ ok: true, items: [item] });
  H.routes["/api/transcripts/7"] = () => ({ ok: true, item });
  H.routes["/api/transcripts/7/words"] = () => {
    asked += 1;
    return { ok: true, words: ["0 50 100 50 50", null, null, null, null] };
  };
  return item;
};
nodes.player.readyState = 1;
nodes.player.currentTime = 0;
nodes.player.play = async () => { nodes.player.paused = false; };
nodes.player.pause = () => { nodes.player.paused = true; };
loadPlayer = async () => {};
const press = (dataset) => {
  const button = { dataset, closest: () => null };
  const closest = (sel) => (sel === "[data-action]" ? button : null);
  return onClick({ target: { dataset, closest } });
};
const html = (name) => region(name).innerHTML;
const open = async (item, from = "meetings") => {
  serve(item);
  go(from);
  await H.advance(0);
  await openItem(7);
  await H.advance(0);
};
"""


def test_a_meeting_opens_on_a_page_of_its_own_and_back_returns(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + TALK
        + """
await open(talk({ title: "Screens" }), "home");
const page = { page: S.page, hash: window.location.hash, title: html("mt-title"),
  facts: html("mt-facts"), more: html("mt-acts") };
goBack();
await H.advance(0);
return { ...page, back: S.page };
""",
    )
    assert result["page"] == "meeting" and result["hash"] == "#meeting-7"
    assert ">Screens</button>" in result["title"]
    assert "1 min 30 s" in result["facts"] and "Leo" in result["facts"]
    assert 'data-input="item-folder"' in result["facts"]
    # Nothing the meeting could do before is lost behind the one menu.
    for action in (
        *("mt-names", "voices-again", "edit", "mt-chat", "compare-open"),
        *("save-as", "private", "discard"),
    ):
        assert f'data-action="{action}"' in result["more"]
    assert result["back"] == "home"


def test_a_failed_meeting_load_does_not_remove_its_ready_notes_from_home(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + TALK
        + """
const item = serve(talk({ summary: "# Notes\\nThe review is complete." }));
S.recall = { ended: [{ meeting_id: 7, written: true, ended_at: item.created_at }] };
S.meeting = { id: 7, item: null };
H.routes["/api/transcripts/7"] = () => ({ ok: false, error: "The service is busy" });
let failed = false;
try { await loadMeeting(); } catch { failed = true; }
const before = callJustEnded()?.meeting_id;
serve(item);
await loadMeeting();
return { failed, before, after: callJustEnded() ?? null };
""",
    )
    assert result == {"failed": True, "before": 7, "after": None}


def test_a_meeting_pressed_in_history_opens_its_page_and_history_waits(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + TALK
        + """
serve(talk());
go("history");
await H.advance(0);
await press({ action: "select", id: "7" });
await H.advance(0);
const opened = S.page;
goBack();
await H.advance(0);
return [opened, S.page, S.sel];
""",
    )
    assert result == ["meeting", "history", 7]


def test_the_transcript_is_turns_with_a_name_above_and_a_time_beside(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + TALK
        + 'await open(talk()); return { tab: region("mt").dataset.tab, html: html("mt-lines") };',
    )
    # Nothing is written up yet: what was said is shown.
    assert result["tab"] == "words"
    html = result["html"]
    assert html.count('class="turn') == 3
    assert html.count('<b class="who">Speaker 1</b>') == 1  # two lines, one turn
    assert (
        '<span data-line="0">Good morning, this is Ines.</span> '
        '<span data-line="1">I have the new screens.</span></p>' in html
    )
    assert "tests &lt;b&gt;." in html
    assert 'data-action="play-at" data-start="20"' in html


def test_the_tab_last_used_is_kept_and_my_notes_always_has_one(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + TALK
        + """
const kept = {};
window.localStorage = { getItem: (key) => kept[key] ?? null,
  setItem: (key, value) => { kept[key] = value; } };
await open(talk({ summary: "It went **well**." }));
const first = { tab: region("mt").dataset.tab, tabs: html("mt-tabs"), text: html("mt-text") };
await press({ action: "mt-tab", value: "words" });
const second = region("mt").dataset.tab;
goBack();
await H.advance(0);
await open(talk({ summary: "It went **well**.", notes: "ask about <colours>" }));
const again = region("mt").dataset.tab;
await press({ action: "mt-tab", value: "mine" });
return { first, second, again, mine: html("mt-text"), copies: html("mt-acts") };
""",
    )
    assert result["first"]["tab"] == "notes" and "It went <b>well</b>." in result["first"]["text"]
    assert "My notes" in result["first"]["tabs"]  # to type in, where nothing was
    assert result["second"] == result["again"] == "words"
    assert "ask about &lt;colours&gt;" in result["mine"]
    assert 'data-action="copy-mine"' in result["copies"]


def test_a_line_searched_for_opens_the_tab_it_is_in(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + TALK
        + """
const item = talk({ summary: "**In short:** Ship on _Monday_.", notes: "- call Ana" });
return ["In short: Ship on Monday.", "call Ana", "gone since"]
  .map((quote) => tabOf(item, { kind: "notes", quote }))
  .concat(tabOf(item, { kind: "said", quote: "Lovely." }));
""",
    )
    assert result == ["notes", "mine", "notes", "words"]


def test_finding_counts_goes_round_and_marks_across_lines(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + TALK
        + """
await open(talk());
lookInMeeting("screens");
const found = [find.hits.length, find.at, html("mt-hits")];
stepHit(1);
const next = find.at;
stepHit(1);
const round = find.at;
lookInMeeting("ines. i have");
const across = paraHtml(drawn.paras[0], [[find.hits[0].from, find.hits[0].to, 0]]);
lookInMeeting("(nothing");
const none = html("mt-hits");
lookInMeeting("");
return { found, next, round, across, none, after: html("mt-hits") };
""",
    )
    assert result["found"][:2] == [2, 0] and "1 of 2" in result["found"][2]
    assert result["next"] == 1 and result["round"] == 0
    assert result["across"].count('<mark class="hit" data-hit="0">') == 2
    assert "None" in result["none"]
    assert "mt-hit" not in result["after"]


def test_voices_without_a_name_are_asked_about_by_their_clearest_line(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + TALK
        + """
const offer = { name: "Ines Duarte", why: "introduced themselves" };
const hints = { "them-1": { offer, names: [] } };
const item = talk({ voice_hints: hints });
await open(item);
const card = html("mt-names");
const long = clearestLine(item, "them-2");
// Named: the card goes.
S.meeting.item = talk({ voices: { "them-1": { name: "Ines" }, "them-2": { name: "Leo" } } });
updateMeeting();
const named = html("mt-names");
S.meeting.naming = "all"; // asked for from the menu, to put a name right
updateMeeting();
return { card, long, named, all: html("mt-names") };
""",
    )
    card = result["card"]
    assert "Who is this?" in card and card.count("who-row") == 1
    assert "Good morning, this is Ines." in card
    assert 'data-action="voice-hear" data-voice="them-1"' in card
    assert 'data-name="Ines Duarte"' in card
    # Four seconds alone rather than half a minute.
    assert (result["long"]["start"], result["long"]["end"]) == (20, 24)
    assert result["named"] == ""
    assert 'value="Ines"' in result["all"] and 'value="Leo"' in result["all"]


def test_not_now_is_kept_for_that_meeting_and_the_menu_still_asks(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + TALK
        + """
const kept = {};
window.localStorage = { getItem: (key) => kept[key] ?? null,
  setItem: (key, value) => { kept[key] = value; } };
await open(talk());
const first = html("mt-names").includes("Who is this?");
await press({ action: "mt-names-done" });
const gone = html("mt-names");
goBack();
await H.advance(0);
await open(talk());
const again = html("mt-names");
await press({ action: "mt-names" });
return { first, gone, again, menu: html("mt-names").includes("Speakers") };
""",
    )
    assert result == {"first": True, "gone": "", "again": "", "menu": True}


def test_a_passage_begins_a_little_before_and_stops_at_its_end(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + TALK
        + """
const item = talk();
await open(item);
await playPassage(item, 20, 24);
const began = [nodes.player.currentTime, S.playing];
nodes.player.currentTime = 23.9;
soundTick();
const going = nodes.player.paused;
nodes.player.currentTime = 24.05;
soundTick();
return { began, going, ended: [nodes.player.paused, S.playing] };
""",
    )
    assert result == {"began": [19.5, 7], "going": False, "ended": [True, None]}


def test_silences_and_everybody_else_are_passed_over_when_asked(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + TALK
        + """
const item = talk();
await open(item);
const menu = speedMenu(item);
await press({ action: "listen-skip" });
await playFrom(item, 0);
nodes.player.currentTime = 12;
soundTick();
const skipped = nodes.player.currentTime;
await press({ action: "lane-only", voice: "them-2" });
nodes.player.currentTime = 2;
soundTick();
const only = nodes.player.currentTime;
await press({ action: "lane-only", voice: "them-2" });
return { menu, skipped, only, everybody: listening.only };
""",
    )
    assert "Skip silences<small>saves 39 s</small>" in result["menu"]
    assert result["skipped"] == 19.75 and result["only"] == 19.75
    assert result["everybody"] is None


def test_the_word_being_said_is_found_and_a_line_without_times_is_lit_whole(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + TALK
        + """
const item = talk();
await open(item);
await playFrom(item, 0);
await H.advance(0);
const at = (seconds) => { followSound(seconds); return [listening.on, listening.word]; };
const words = [at(0.1), at(0.6), at(1.6), at(5), at(15)];
// Corrected by hand, its lines are found again in the one text; what was changed lies between.
const edited = talk({}, { edited: true, text_only: true,
  text: "Good morning, this is Ines. I have newer screens. Lovely. I was in two tests." });
placeLines(edited);
return { words, drawn: html("mt-lines"), asked,
  placed: listening.lines.slice(0, 3).map(({ from, text }) =>
    edited.text.slice(from, from + text.length)) };
""",
    )
    assert result["words"] == [[0, 0], [0, 1], [0, 2], [1, -1], [-1, -1]]
    assert result["asked"] == 1
    assert result["placed"] == ["Good morning, this is Ines.", "I have newer screens.", "Lovely."]
    assert "lit" not in result["drawn"].replace("split", "")  # nothing is drawn again for it


def test_a_meeting_with_a_fixed_word_is_still_shown_by_speaker(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + TALK
        + """
await open(talk({}, { edited: true, text_only: false }));
const fixed = { lines: html("mt-lines"), more: html("mt-acts") };
await open(talk({}, { edited: true, text_only: true, text: "In my own words." }));
return { fixed, own: { lines: html("mt-lines"), more: html("mt-acts") } };
""",
    )
    assert "Leo" in result["fixed"]["lines"] and "data-line" in result["fixed"]["lines"]
    assert "Subtitles, SRT" in result["fixed"]["more"]
    assert "In my own words." in result["own"]["lines"] and "Leo" not in result["own"]["lines"]
    assert "Subtitles, SRT" not in result["own"]["more"]


def test_past_meetings_are_listed_by_day(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + TALK
        + """
const day = 86400000, now = Date.now();
const items = [0, 0, 3].map((back, i) => ({ ...talk({ title: `Call ${i}` }), id: 20 + i,
  created_at: new Date(now - back * day).toISOString() }));
H.routes["/api/history"] = () => ({ ok: true, items, has_more: true, next_before_id: 22 });
go("meetings");
await H.advance(0);
return html("mtg-past");
""",
    )
    assert "Today" in result and result.count('class="grp') == 2
    assert result.count('data-action="open-item"') == 3
    assert 'data-action="mtg-older"' in result


def test_the_meetings_number_stands_under_its_title_and_is_copied(tmp_path: Path) -> None:
    """Commands ask for it, and it stood nowhere but in the page's address."""

    result = run_page(
        tmp_path,
        MEETING
        + TALK
        + """
const copied = [];
navigator.clipboard = { writeText: async (text) => { copied.push(text); } };
await open(talk());
await press({ action: "mt-number" });
return { facts: html("mt-facts"), copied, toast: nodes.toast.textContent };
""",
    )
    assert 'data-action="mt-number"' in result["facts"] and ">No. 7</button>" in result["facts"]
    assert result["copied"] == ["7"]
    assert result["toast"] == "Copied 7, this meeting’s number"


def test_clearing_find_restores_a_corrected_transcript(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + TALK
        + """
await open(talk({}, { edited: true, text_only: true,
  text: "Read <screens> before screens are approved." }));
const query = nodes.page.querySelector.bind(nodes.page);
nodes.page.querySelector = (selector) =>
  query(selector === "[data-said]" ? '[data-said="7"]' : selector);
lookInMeeting("screens");
const box = nodes.page.querySelector("[data-said]");
const marked = box.innerHTML;
closeFind();
return { marked, cleared: box.innerHTML, query: find.query, hits: find.hits.length };
""",
    )
    assert result["marked"].count('class="hit"') == 2
    assert result["cleared"] == "Read &lt;screens&gt; before screens are approved."
    assert result["query"] == "" and result["hits"] == 0


def test_escape_cancels_the_search_still_waiting_to_run(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + TALK
        + """
await open(talk());
const field = nodes.page.querySelector('[data-input="mt-find"]');
field.value = "screens";
findSoon(field.value);
closeFind();
await H.advance(100);
return { value: field.value, query: find.query, hits: find.hits.length };
""",
    )
    assert result == {"value": "", "query": "", "hits": 0}


def test_a_pending_search_belongs_to_the_meeting_where_it_was_typed(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + TALK
        + """
await open(talk());
const field = nodes.page.querySelector('[data-input="mt-find"]');
field.value = "screens";
findSoon(field.value);
const other = { ...talk(), id: 8 };
H.routes["/api/transcripts/8"] = () => ({ ok: true, item: other });
openMeeting(other);
await H.advance(100);
return { id: S.meeting.id, query: find.query, hits: find.hits.length,
  value: nodes.page.querySelector('[data-input="mt-find"]').value };
""",
    )
    assert result == {"id": 8, "query": "", "hits": 0, "value": ""}


def test_only_the_latest_queued_search_runs_for_the_current_meeting(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + TALK
        + """
await open(talk());
findSoon("morning");
await H.advance(40);
findSoon("screens");
await H.advance(79);
const waiting = [find.query, find.hits.length];
await H.advance(1);
return { waiting, query: find.query, hits: find.hits.length };
""",
    )
    assert result == {"waiting": ["", 0], "query": "screens", "hits": 2}


def test_a_fresh_general_writeup_offers_its_title_and_renaming_is_undoable(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + TALK
        + r"""
const title = 'Atlas release & approval';
const item = talk({ summary_template: "general",
  summary: "# " + title + "\n\n**Summary**\nOnly a pilot." });
const changes = [];
H.routes["/api/transcripts/7/title"] = ({ body }) => {
  changes.push(body.title);
  item.metadata.title = body.title;
  return { ok: true, item };
};
await open(item);
const offered = html("mt-title");
const before = changes.length;
await press({ action: "mt-use-title", id: "7", value: title });
await H.advance(0);
const renamed = html("mt-title");
await takeBack("undo");
await H.advance(0);
return { before, changes, offered, renamed, undone: html("mt-title") };
""",
    )
    assert result["before"] == 0
    assert 'data-action="mt-use-title"' in result["offered"]
    assert "Atlas release &amp; approval" in result["offered"]
    assert result["changes"] == ["Atlas release & approval", ""]
    assert "Atlas release &amp; approval" in result["renamed"]
    assert "mt-use-title" not in result["renamed"]
    assert "mt-use-title" in result["undone"]


def test_title_suggestion_respects_existing_titles_and_the_current_writeup(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + TALK
        + r"""
const notes = {summary_template: "general", summary: "# Atlas test\n\n**Summary**\nFriday."};
const blocked = [
  {title:"Kept"}, {calendar:{title:"Already planned"}}, {summary_template:"interview"},
  {summary_partial:true}, {summary:"# Summary\nHello"}, {summary:"# " + "X".repeat(121)},
  {summary:"# <span>Title</span>\nHello"}, {summary:"# [Link](https://example.org)\nHello"},
  {summary:"## Summary\n# Another section"}, {summary:"# Title only"},
].map(o => talk({...notes, ...o}));
blocked.push(talk(notes, {summary_stale:true}), talk(notes, {status:"cancelled"}));
const found = blocked.filter(m => meetingHead(m).includes('data-action="mt-use-title"')).length;
const calls = [];
H.routes["/api/transcripts/7/title"] = ({ body }) => {
  calls.push(body);
  return {ok:true, item:talk(notes)};
};
await open(talk(notes));
await press({action:"mt-use-title", id:"7", value:"Superseded heading"});
await press({action:"mt-use-title", id:"9", value:"Atlas test"});
return {found, calls};
""",
    )
    assert result == {"found": 0, "calls": []}


def test_the_suggested_or_accepted_title_appears_once_without_shifting_lines(
    tmp_path: Path,
) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + TALK
        + r"""
const summary = "# Atlas release\n\n**Summary**\nKeep the pilot.";
const item = talk({summary_template: "general", summary});
await open(item);
const render = () => notesTab(item);
const before = render();
item.metadata.title = "Atlas release";
const accepted = render();
item.metadata.title = "Management review";
const other = render();
return {before, accepted, other, saved:item.metadata.summary};
""",
    )
    for name in ("before", "accepted"):
        assert "Atlas release" not in result[name]
        assert 'data-at="3"' in result[name]
        assert "Keep the pilot." in result[name]
    assert "Atlas release" in result["other"]
    assert result["saved"].startswith("# Atlas release\n")
