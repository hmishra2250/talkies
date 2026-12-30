"""The window's part of Hear the proof (proof.js), and the to-do list, in node (web_harness.js)."""

from __future__ import annotations

import html
import json
import re
import subprocess
from pathlib import Path

import pytest
from test_web_app import MEETING, NODE, run_page
from test_web_setup import HOME, SETUP
from test_web_setup_key_layout import BROWSER

from talkies.dashboard import WEB_ROOT

pytestmark = pytest.mark.skipif(NODE is None, reason="node runs the window's script")

# A meeting with a write-up of six lines: a paragraph of two sentences, and four items.
PAGE = (
    MEETING
    + """
const summary = "**In short:** It works. Nobody left.\\n\\n**Decisions**\\n- Ship <on> Friday\\n" +
  "- Buy a boat\\n\\n**Action items**\\n- [ ] Ana: send the draft\\n- [ ] You: call Bo";
const said = (start, speaker, text) => ({ start, end: start + 4, from: start - 1, to: start + 5,
  speaker, turns: [{ speaker, start, end: start + 4, text }] });
const where = (audio = true) => ({ id: 1, audio, lines: [
  { line: 0, raw: "**In short:** It works. ", sure: true,
    places: [said(5, "Ana Ruiz", "It works.")] },
  { line: 0, raw: "Nobody left.", sure: true, places: [] },
  { line: 3, raw: "Ship <on> Friday", item: "Ship <on> Friday", sure: true,
    places: [said(62, "Ana Ruiz", "Let's <ship> on Friday."), said(90, "You", "Friday, then.")] },
  { line: 4, raw: "Buy a boat", item: "Buy a boat", sure: false, places: [] },
  { line: 7, raw: "Ana: send the draft", item: "Ana: send the draft", sure: false,
    places: [said(862, "Ana Ruiz", "I'll send it.")] },
  { line: 8, raw: "You: call Bo", item: "You: call Bo", sure: true,
    places: [{ ...said(0, "You", "I'll call Bo."), start: null, end: null }] }] });
let answer = where();
H.routes["/api/proofs"] = () => ({ ok: true, meetings: [answer] });
const one = meeting(1, { audio_path: "a.wav", metadata: { summary } });
H.routes["/api/stats"] = () => ({ ok: true, stats: { count: 1 } });
H.routes["/api/history"] = () => ({ ok: true, items: [one] });
H.routes["/api/transcripts/1"] = () => ({ ok: true, item: one });
const player = nodes.player;
const heard = [];
player.readyState = 1;
player.currentTime = 0;
player.play = async () => { heard.push(`play ${player.currentTime}`); };
player.pause = () => {
  heard.push(`pause ${player.currentTime}`);
  for (const tell of player.listeners.pause || []) tell({});
};
const reach = async (seconds) => {
  player.currentTime = seconds;
  for (const tell of player.listeners.timeupdate || []) tell({});
  await H.advance(0);
};
loadPlayer = async () => {};
const press = async (action, n, p = "0") => {
  await click({ action, id: "1", n: String(n), p });
  await H.advance(0);
};
const shown = () => region("mt-text").innerHTML; // the write-up, on the meeting's own page
const arrive = async () => { await poll(); await openItem(1); await H.advance(0); };
"""
)


def test_each_line_of_a_write_up_has_the_time_it_was_said(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        PAGE
        + """
await arrive();
return { shown: shown(), asked: H.requests.filter((r) => r.path === "/api/proofs").length };
""",
    )
    shown = result["shown"]
    assert result["asked"] == 1
    assert shown.count('data-action="proof"') == 6
    assert "<span>0:05</span>" in shown and "<span>1:02</span>" in shown
    # One of them is a stop for Tab; the arrows go to the others.
    assert shown.count('tabindex="0" aria-expanded') == 1
    assert shown.count('tabindex="-1" aria-expanded') == 5
    assert (
        ">Ship &lt;on&gt; Friday</span>" in shown and "<b>In short:</b> It works.</span>" in shown
    )
    # A sentence with nothing behind it isn't marked as such, a decision is; no card is open.
    assert "Nothing in the transcript" not in shown and shown.count("<span>Source</span>") == 2
    assert 'class="proof"' not in shown


def test_a_press_plays_the_passage_and_stops_at_its_end(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        PAGE
        + """
await arrive();
await press("proof", 2);
const playing = shown();
await reach(62);
await reach(65.8);
const early = heard.length;
await reach(66.01);
const ended = shown();
await press("proof", 2);
await reach(63);
await press("proof", 2);
return { playing, early, ended, heard, playingNow: S.playing };
""",
    )
    assert result["heard"] == ["play 61.5", "pause 66.01", "play 61.5", "pause 63"]
    assert result["early"] == 1 and result["playingNow"] is None
    assert "Let&#39;s &lt;ship&gt; on Friday." in result["playing"]
    assert "<b>Ana Ruiz</b>" in result["playing"] and "Friday, then." in result["playing"]
    assert 'aria-label="Pause 1:02"' in result["playing"]
    assert 'aria-label="Play 1:02"' in result["ended"]  # the card stays, to be played again
    assert "Probably here" not in result["playing"]


def test_moved_elsewhere_the_recording_plays_on(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        PAGE
        + """
await arrive();
await press("proof", 2);
await reach(62);
await seekTo({ id: 1 }, () => 200);
await reach(200);
await reach(66);
await H.advance(500);
return { heard, passage: S.passage, playing: S.playing };
""",
    )
    assert result == {"heard": ["play 61.5"], "passage": None, "playing": 1}


def test_no_source_is_only_said_when_asked_and_unsure_places_say_so(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        PAGE
        + """
await arrive();
await press("proof", 3);
const none = shown();
await press("proof", 3);
const away = shown();
await press("proof", 4);
const unsure = shown();
await press("proof-close", 4);
const closed = shown();
await press("proof", 5); // a corrected transcript has the words, without times
return { none, away, unsure, closed, untimed: shown(), heard };
""",
    )
    assert "No source found" in result["none"] and "No source found" not in result["away"]
    assert "Related passage" in result["unsure"]
    assert 'class="proof"' not in result["closed"]
    assert "I&#39;ll call Bo." in result["untimed"]
    assert result["heard"] == ["play 861.5", "pause 861.5"]


def test_without_kept_sound_the_words_are_there_and_nothing_plays(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        PAGE
        + """
answer = where(false);
await arrive();
await press("proof", 2);
return { shown: shown(), heard };
""",
    )
    assert "Let&#39;s &lt;ship&gt; on Friday." in result["shown"] and result["heard"] == []
    assert 'data-action="proof-play"' not in result["shown"]
    assert '<span class="pf-tm">1:02</span>' in result["shown"]


def test_open_in_transcript_goes_to_the_whole_line(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        PAGE
        + """
await arrive();
await press("proof", 2);
await click({ action: "proof-open", id: "1", n: "2", p: "0" });
await H.advance(0);
return { at: S.at, heard, open: S.heard };
""",
    )
    at = result["at"]
    assert (at["start"], at["end"], at["speaker"], at["kind"]) == (61, 67, "Ana Ruiz", "said")
    assert result["heard"][-1].startswith("pause") and result["open"] is None


def test_a_new_write_up_is_looked_at_again(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        PAGE
        + """
await arrive();
const asked = () => H.requests.filter((r) => r.path === "/api/proofs").length;
updatePage();
const before = asked();
answer = { id: 1, audio: true, lines: [{ line: 0, raw: "New words", sure: true, places: [] }] };
shownItem().metadata = { summary: "New words" };
updatePage();
const meanwhile = shown();
await H.advance(0);
return { before, after: asked(), meanwhile, shown: shown() };
""",
    )
    assert (result["before"], result["after"]) == (1, 2)
    assert 'data-action="proof"' not in result["meanwhile"]
    assert "New words" in result["meanwhile"]
    assert result["shown"].count('data-action="proof"') == 1


# Home and To-dos ----------------------------------------------------------------------------------

LISTS = (
    SETUP
    + HOME
    + """
const place = { start: 763, end: 767, from: 760, to: 770, speaker: "Ana Ruiz",
  turns: [{ speaker: "Ana Ruiz", start: 763, end: 767, text: "I'll send the draft." }] };
H.routes["/api/proofs"] = () => ({ ok: true, meetings: [{ id: 9, audio: true, lines: [
  { line: 1, raw: "x", item: "Ship <on> Friday", sure: true, places: [] },
  { line: 2, raw: "y", item: "Ana: send the draft", sure: false, places: [place] }] }] });
const item = (text, whose, extra = {}) =>
  ({ text, say: text, done: false, whose, group: whose, older: false, ...from, ...extra });
let todos = [
  item("Ana: send the draft", "others"),
  item("You: call the venue", "you", { say: "Call the venue" }),
  item("Hire a tester", ""),
  item("You: water <it>", "you", { say: "Water <it>", older: true }),
  item("You: book the room", "you", { say: "Book the room", done: true })];
H.routes["/api/todos"] = () => ({ ok: true, days: 30, items: todos });
const words = (html) => [...html.matchAll(/class="say">([^<]*)|<h2>([^<]*)|<\\/svg>(Older[^<]*)/g)]
  .map((m) => m[1] || m[2] || m[3]);
"""
)


def test_home_says_when_and_by_whom_and_plays_it_in_place(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        LISTS
        + """
await open();
await H.advance(0);
const before = part("home-memory");
playFrom = async (item, at) => { S.playing = item.id; S.from = at; };
await click({ action: "proof", id: "9", n: "1" });
await H.advance(0);
return { before, after: part("home-memory"), page: S.page, from: S.from };
""",
    )
    assert "<span>14:22 Ana</span>" not in result["before"]
    assert "<span>Related passage · 12:43 Ana</span>" in result["before"]
    assert result["before"].count('data-action="proof"') == 1  # nothing beside the decision
    assert result["page"] == "home" and result["from"] == 762.5
    assert "Related passage" in result["after"] and "I&#39;ll send the draft." in result["after"]


def test_to_dos_are_in_groups_with_the_older_ones_folded(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        LISTS
        + """
await open();
go("todos");
await H.advance(0);
const folded = part("todo-list");
await click({ action: "todo-older", group: "you" });
const unfolded = part("todo-list");
await click({ action: "todo-state", value: "done" });
const ticked = part("todo-list");
await click({ action: "todo-state", value: "open" });
todos = [item("You: water it", "you", { say: "Water it", older: true })];
S.todos.unfolded = {};
await loadTodos();
updatePage();
return { folded: words(folded), unfolded: words(unfolded), done: words(ticked),
  onlyOlder: words(part("todo-list")), html: folded };
""",
    )
    assert result["folded"] == [
        "You said you would",
        "Call the venue",
        "Older, still open",
        "You’re waiting for",
        "Ana: send the draft",
        "Everybody’s",
        "Hire a tester",
    ]
    assert result["unfolded"][2:4] == ["Older, still open", "Water &lt;it&gt;"]
    assert result["done"] == ["You said you would", "Book the room"]
    # Nothing newer to fold them under: they are shown.
    assert result["onlyOlder"] == ["You said you would", "Older, still open", "Water it"]
    assert 'aria-label="Done: Call the venue"' in result["html"]


def test_the_list_is_copied_by_button_or_key_through_the_service(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        LISTS
        + """
H.routes["/api/todos/copy"] = () => ({ ok: true, copied: 4 });
await open();
const key = (extra = {}) => todoListKey({ key: "c", target: nodes.page, ...extra });
key(); // on another page
go("todos");
await H.advance(0);
key({ metaKey: true });
const none = H.sent("/api/todos/copy").length;
key();
await click({ action: "todo-copy" });
await H.advance(0);
return { none, sent: H.sent("/api/todos/copy").map((r) => r.body), toast: nodes.toast.textContent };
""",
    )
    assert result["none"] == 0
    assert result["sent"] == [{"done": False}, {"done": False}]
    assert "4 to-dos copied" in result["toast"]


def test_beside_the_transcript_a_time_plays_there_and_opens_no_card(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        PAGE
        + """
nodes.scroller.clientWidth = 1400;
await arrive();
const wide = region("mt").dataset.wide;
await press("proof", 2);
const playing = shown();
await press("proof", 3); // nothing was found for it, which only its card can say
return { wide, playing, none: shown(), heard };
""",
    )
    assert result["wide"] == "1" and result["heard"][0] == "play 61.5"
    assert 'class="proof"' not in result["playing"] and "No source found" in result["none"]


def test_the_transcript_goes_along_and_a_promise_nobody_made_says_so(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        PAGE
        + """
one.metadata.segments = [{ start: 0, end: 60, text: "Before", speaker: "you" },
  { start: 61, end: 70, text: "Let's ship on Friday.", speaker: "you" }];
answer.lines[2].places[0].at = 64;
await arrive();
const page = shown();
await press("proof", 2);
return { page, heard, lines: listening.lines.length, on: lineAt(65) };
""",
    )
    # The time beside the line is that of the words it rests on, and those are what is heard.
    assert "<span>1:04</span>" in result["page"]
    assert result["heard"][-1].startswith("play 6")
    assert result["lines"] == 2 and result["on"] == 1
    # "Buy a boat" is a decision nobody was heard making; a sentence of the summary isn't marked.
    assert result["page"].count("<span>No source</span>") == 1


def test_uncertain_evidence_stays_visible_beside_a_wide_transcript(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        PAGE
        + """
nodes.scroller.clientWidth = 1400;
await arrive();
const button = proofButton(1, 4);
await press("proof", 4);
return { button, shown: shown(), heard };
""",
    )
    assert "Related passage · 14:22" in result["button"]
    assert 'class="pf-b review"' in result["button"]
    assert "aria-expanded" not in result["button"]
    assert 'class="proof"' not in result["shown"]
    assert result["heard"] == ["play 861.5"]


def test_an_edited_claim_labels_the_original_source_and_keeps_playback(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        PAGE
        + """
answer.lines[2].original = true;
answer.lines[2].sure = false;
await arrive();
const button = proofButton(1, 2);
await press("proof", 2);
const card = proofCard(1, 2);
await press("proof-open", 2);
return { button, card, at: S.at, heard };
""",
    )
    assert "Source for original wording · 1:02" in result["button"]
    assert '<p class="pf-l">Source for original wording</p>' in result["card"]
    assert "Probably here" not in result["card"]
    assert "Related passage" not in result["card"]
    assert result["heard"][0] == "play 61.5"
    assert result["at"]["start"] == 61 and result["at"]["kind"] == "said"


@pytest.mark.parametrize("original", [False, True])
def test_untimed_evidence_keeps_its_qualification_without_audio(
    tmp_path: Path, original: bool
) -> None:
    result = run_page(
        tmp_path,
        PAGE
        + f"""
answer = where(false);
answer.lines[5].sure = false;
answer.lines[5].original = {str(original).lower()};
await arrive();
const button = proofButton(1, 5);
await press("proof", 5);
return {{ button, card: proofCard(1, 5), heard }};
""",
    )
    label = "Source for original wording" if original else "Related passage"
    assert f"<span>{label}</span>" in result["button"]
    assert f'<p class="pf-l">{label}</p>' in result["card"]
    assert 'data-action="proof-play"' not in result["card"]
    assert 'data-action="proof-open"' in result["card"]
    assert result["heard"] == []


@pytest.mark.skipif(BROWSER is None, reason="a browser measures evidence label wrapping")
@pytest.mark.parametrize("skin", ["mac", "gnome"])
def test_evidence_labels_fit_write_up_and_task_rows(tmp_path: Path, skin: str) -> None:
    buttons = run_page(
        tmp_path,
        PAGE
        + """
await arrive();
answer.lines[2].sure = false;
answer.lines[2].original = true;
S.proofs.set(1, answer);
return [proofButton(1, 4), proofButton(1, 2)];
""",
    )
    cases = "".join(
        f'<section data-case="{width}-{n}" style="width:{width}px;margin:20px">'
        f'<div class="summary proofs"><p><span class="pf"><span>'
        f"Check the release date before sharing these notes.</span>{button}</span></p></div>"
        f'<div class="mem"><div class="mem-w timed"><button class="mem-b">'
        '<span class="say">Check the release date before sharing these notes.</span>'
        f'<span class="app-n">Weekly planning meeting</span></button>{button}</div></div>'
        "</section>"
        for width in (280, 375, 640, 1080)
        for n, button in enumerate(buttons)
    )
    page = tmp_path / "evidence.html"
    page.write_text(
        f'<!doctype html><html data-skin="{skin}"><head>'
        f'<link rel="stylesheet" href="{(WEB_ROOT / "app.css").as_uri()}">'
        f"</head><body>{cases}<pre></pre>"
        """<script>
(async () => {
  await document.fonts.ready;
  const all = [...document.querySelectorAll('[data-case]')].map(section => {
    const outside = section.getBoundingClientRect();
    const labels = [...section.querySelectorAll('.pf-b')].map(button => {
      const r = button.getBoundingClientRect();
      return {left: r.left >= outside.left - 1, right: r.right <= outside.right + 1,
        visible: getComputedStyle(button).opacity === '1', height: r.height,
        textFits: button.scrollWidth <= button.clientWidth + 1};
    });
    const row = section.querySelector('.mem-b').getBoundingClientRect();
    const label = section.querySelector('.mem-w .pf-b').getBoundingClientRect();
    return {name: section.dataset.case, labels, below: label.top >= row.bottom - 1};
  });
  document.querySelector('pre').textContent = JSON.stringify(all);
})();
</script></body></html>""",
        encoding="utf-8",
    )
    done = subprocess.run(
        [
            str(BROWSER),
            "--headless",
            "--no-sandbox",
            "--disable-gpu",
            "--disable-background-networking",
            "--no-first-run",
            f"--user-data-dir={tmp_path / 'browser'}",
            "--window-size=1400,1600",
            "--virtual-time-budget=5000",
            "--dump-dom",
            page.as_uri(),
        ],
        capture_output=True,
        text=True,
        check=True,
        timeout=45,
    )
    measurement = re.search(r"<pre>(.*?)</pre>", done.stdout, re.DOTALL)
    assert measurement and measurement.group(1), done.stdout[:1000]
    measured = json.loads(html.unescape(measurement.group(1)))
    assert len(measured) == 8
    for case in measured:
        assert case["below"], case
        for label in case["labels"]:
            assert label["left"] and label["right"] and label["visible"], case
            assert label["textFits"] and label["height"] >= 24, case
