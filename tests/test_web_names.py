"""Naming a voice after somebody the app knows (web/js/names.js): who is suggested, in which order,
and the whole name offered for a first one."""

from __future__ import annotations

from pathlib import Path

from test_web_app import run_page
from test_web_meeting import MEETING, TALK

KNOWN = """
H.routes["/api/people/known"] = () => ({ ok: true, people: [
  { name: "Leo Brandt", meetings: 3 }, { name: "Ana Ruiz", meetings: 1 },
  { name: "Ana Lind", meetings: 1 }, { name: "José Leal", meetings: 0 }] });
"""


def test_people_are_found_by_first_or_last_name_the_likeliest_first(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        KNOWN
        + """
await loadKnown();
const about = { voices: { "them-1": { name: null }, "them-2": { name: "Mia Lehn" } },
  calendar: { attendees: [{ name: "Lea Okafor" }] },
  voice_hints: { "them-1": { names: ["Ana Lind"] } } };
const names = namesFor("them-1", about);
const fits = (typed) => fitting(names, typed).map((one) => one.name);
const whole = (name) => wholeName("them-1", { name }, about);
return { all: names.map((one) => [one.name, one.why]), le: fits("le"), last: fits("ruiz"),
  both: fits("a li"), plain: fits("jose"), nobody: fits("x"),
  leo: whole("leo"), ana: whole("Ana"), known: whole("Leo Brandt"), mia: whole("Mia"),
  offer: voiceGuess("them-1", { name: null },
    { ...about, voice_hints: { "them-1": { offer: { name: "Leo", why: "introduced" } } } }) };
""",
    )
    assert result["all"] == [
        ["Ana Lind", "in 1 meeting"],
        ["Lea Okafor", "invited"],
        ["Mia Lehn", "already named here"],
        ["Leo Brandt", "in 3 meetings"],
        ["Ana Ruiz", "in 1 meeting"],
        ["José Leal", "known by voice"],
    ]
    # Those whose first name it begins, then those whose last name it does.
    assert result["le"] == ["Lea Okafor", "Leo Brandt", "Mia Lehn", "José Leal"]
    assert (result["last"], result["both"]) == (["Ana Ruiz"], ["Ana Lind"])
    assert (result["plain"], result["nobody"]) == (["José Leal"], [])
    assert result["leo"] == {"name": "Leo Brandt", "why": "named so in 3 meetings"}
    assert result["mia"]["why"] == "already named here: that makes them one person"
    # Two people are called Ana: nobody is guessed. A whole name needs none.
    assert result["ana"] is None and result["known"] is None
    assert result["offer"] == {"name": "Leo Brandt", "why": "introduced"}


def test_a_first_name_alone_offers_the_person_known_by_it(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + TALK
        + KNOWN
        + """
await open(talk());
S.meeting.named = new Set(["them-2"]); // just named "Leo"
updateMeeting();
const all = whoAreThese(shownItem());
return { all };
""",
    )
    html = result["all"]
    assert html.count('role="combobox"') == 2 and "datalist" not in html
    assert 'data-voice="them-2" data-name="Leo Brandt"' in html
    assert "named so in 3 meetings" in html
