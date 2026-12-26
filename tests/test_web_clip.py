"""Cutting a clip out of a meeting in the window (js/clip.js): its lines pressed or its times typed,
heard, and saved where the user says (clips.py)."""

from __future__ import annotations

from pathlib import Path

import pytest
from test_web_app import NODE, run_page

pytestmark = pytest.mark.skipif(NODE is None, reason="node runs the window's script")

SHEET = """
const line = (start, end, speaker, text) => ({ start, end, speaker, text });
const meeting = { id: 7, mode: "meeting", status: "saved", text: "hello", words: 1,
  audio_path: "x.wav", duration_seconds: 60, created_at: new Date().toISOString(),
  metadata: { title: "Weekly", segments: [
    line(1.234, 4, "you", "Hello."), line(5, 9.009, "them", "The price stays."),
    line(8.5, 12, "you", "Agreed, until Friday."), line(20, 60.4, "them", "Bye.")] } };
const about = { ok: true, seconds: 60, bytes_a_second: 32000, private: false, spare: 100,
  places: [{ path: "/home/sam/Downloads", name: "Downloads", free: 1e9 }] };
H.routes["/api/clip"] = ({ method }) => method === "POST"
  ? { ok: true, folder: "/home/sam/Downloads/Weekly, 0.05 to 0.12", name: "Weekly, 0.05 to 0.12" }
  : about;
H.routes["/api/history"] = () => ({ ok: true, items: [meeting] });
clipSheet.showModal = () => { clipSheet.open = true; };
clipSheet.close = () => { clipSheet.open = false; };
go("history");
await H.advance(0);
const saved = () => H.sent("/api/clip").filter((one) => one.method === "POST").map((o) => o.body);
"""


def test_the_first_line_and_then_the_last_are_pressed(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SHEET
        + """
await openClip(shownItem());
const before = clipFoot();
pressClipLine(2);
const one = [clipping.from, clipping.to, clipFoot()];
pressClipLine(1);
const both = [clipping.from, clipping.to, clipping.lines.map(inClip)];
await saveClip();
const foot = clipFoot();
pressClipLine(0);
const afresh = [clipping.from, clipping.to, clipFoot().includes("Saved as")];
return { before, one, both, sent: saved(), foot, afresh };
""",
    )
    assert "Press the first line you want, then the last" in result["before"]
    assert 'data-clip="save" data-focus="clip-save" disabled' in result["before"]
    assert result["one"][:2] == [8.5, 12]
    assert "1 line, " in result["one"][2] and "Press the last line" in result["one"][2]
    assert "cut in half" in result["one"][2]  # the other's line runs into it
    assert result["both"] == [5, 12, [False, True, True, False]]
    assert result["sent"] == [
        {"id": 7, "start": 5, "end": 12, "folder": "/home/sam/Downloads", "private": False}
    ]
    assert "Saved as “Weekly, 0.05 to 0.12”" in result["foot"]
    assert 'data-clip="show"' in result["foot"]
    assert result["afresh"] == [1.23, 4, False]


def test_the_times_can_be_typed(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SHEET
        + """
const read = Object.fromEntries(
  ["1:30", "90", "1:30.5", "1:02:05", "0:04,5", "", "abc", "1:2:3:4", "-3"]
    .map((typed) => [typed, clipSeconds(typed)]));
await openClip(shownItem());
typedClipTime("from", "0:04");
typedClipTime("to", "9.5");
const fits = [clipping.from, clipping.to, clipping.lines.map(inClip)];
typedClipTime("to", "soon");
const wrong = clipFoot();
await saveClip();
typedClipTime("to", "2");
const backwards = clipFoot();
typedClipTime("to", "3:00");
const long = clipFoot();
typedClipTime("from", "13");
typedClipTime("to", "15");
const empty = clipFoot();
return { read, fits, wrong, backwards, long, empty, sent: saved() };
""",
    )
    assert result["read"] == {
        "1:30": 90,
        "90": 90,
        "1:30.5": 90.5,
        "1:02:05": 3725,
        "0:04,5": 4.5,
        "": None,
        "abc": None,
        "1:2:3:4": None,
        "-3": None,
    }
    assert result["fits"] == [4, 9.5, [False, True, False, False]]
    assert "Write a time as 1:30, or as seconds." in result["wrong"]
    assert "It has to end after it starts." in result["backwards"]
    assert "The recording is 1:00 long." in result["long"]
    assert "No whole line is inside" in result["empty"]
    for foot in ("wrong", "backwards", "long", "empty"):
        assert 'data-focus="clip-save" disabled' in result[foot]
    assert result["sent"] == []


def test_a_private_meeting_and_a_full_disk_are_said_first(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SHEET
        + """
about.private = true;
await openClip(shownItem());
pressClipLine(3);
const end = clipping.to;
const asks = clipFoot();
clipping.sure = true;
const sure = clipFoot();
await saveClip();
clipping.saved = null;
clipping.about.places[0].free = 1000;
return { asks, sure, tight: clipFoot(), end, sent: saved() };
""",
    )
    off = 'data-focus="clip-save" disabled'
    assert "This meeting is private" in result["asks"] and off in result["asks"]
    assert off not in result["sure"]
    assert result["sent"][0]["private"] is True
    assert result["sent"][0]["end"] == 60  # the last line is timed a little past the sound
    assert "There isn’t room for it there" in result["tight"] and off in result["tight"]


def test_only_a_meeting_with_its_sound_and_its_times_offers_one(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SHEET
        + """
H.routes["/api/share"] = () => ({ ok: true, basis: "b", title: "Weekly", facts: "", blocks: [],
  has: {}, name: { value: "Sam", kept: true, matters: false }, private: true,
  mail: { no: "Private", to: [], fits: true }, pdf: false });
shareSheet.showModal = () => { shareSheet.open = true; };
shareSheet.close = () => { shareSheet.open = false; };
await openShare(shownItem());
const offered = shareHtml().includes('data-share="clip"');
await SHARE_DOES.clip();
const opened = [shareSheet.open, clipSheet.open, clipping.id];
closeClip();
const said = rowsNow("clip").map((row) => row.id);
const without = [{ audio_path: null }, { text_only: true }, { status: "cancelled" },
  { mode: "note" }, { metadata: { segments: [] } }]
  .map((change) => canClip({ ...meeting, ...change }));
return { offered, opened, said, without };
""",
    )
    assert result["offered"]
    assert result["opened"] == [False, True, 7]
    assert result["said"][0] == "clip"
    assert result["without"] == [False] * 5


def test_it_is_heard_from_its_start_to_its_end(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SHEET
        + """
const asked = [];
nodes.player.pause = () => {};
playFrom = async (item, from, { until }) => {
  asked.push([item.id, from, until]);
  S.playing = item.id;
};
await openClip(shownItem());
pressClipLine(1);
await hearClip();
const on = clipHear();
pressClipLine(2); // another part: the one before it is over
return { asked, on, after: [clipping.hearing, S.playing] };
""",
    )
    assert result["asked"] == [[7, 5, 9.01]]
    assert "Stop" in result["on"]
    assert result["after"] == [False, None]
