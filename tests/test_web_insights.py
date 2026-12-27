"""Insights: every figure opens what it counted, one thing worth doing leads (js/insights.js)."""

from __future__ import annotations

from pathlib import Path

from test_web_app import run_page

SHOWN = """
const bar = (from, to, words, extra = {}) =>
  ({ from, to, words, dictations: words ? 2 : 0, notes: 0, ...extra });
let shown = { since: "2026-12-18", until: "2026-12-24", words: 1200, dictations: 20, notes: 0,
  failed: 1,
  seconds: 600, saved_minutes: 20, typing_wpm: 40, daily: [], weekly: [], hours: [],
  bars: [bar("2026-12-22", "2026-12-22", 0), bar("2026-12-23", "2026-12-23", 700),
    bar("2026-12-24", "2026-12-24", 500, { notes: 1 })],
  apps: [{ name: "Google Chrome", words: 900 }, { name: "Slack", words: 200 },
    { name: "Other apps", words: 100 }] };
H.routes["/api/insights"] = () => ({ ok: true, insights: shown });
let names = { ok: true, revision: 1, looking: false, offers: [], added: [] };
H.routes["/api/misspelled"] = () => names;
S.insightDays = 7;
const open = async () => {
  S.insights.clear();
  go("home");
  await H.advance(0);
  go("insights");
  await H.advance(0);
  return insightsPage();
};
const queries = (html) => [...html.matchAll(/data-query="([^"]*)" data-filter="([^"]*)"/g)]
  .map((m) => [m[1].replaceAll("&quot;", '"'), m[2]]);
"""


def test_every_number_opens_the_matching_search(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SHOWN
        + """
const html = await open();
await insightAction("insight-open",
  { dataset: { query: 'in:"google chrome" after:2026-12-17', filter: "dictation" } });
await H.advance(0);
return { html, queries: queries(html), page: S.page, query: S.hist.query, filter: S.hist.filter };
""",
    )
    span = "after:2026-12-17"  # "after:" a day begins with the next one
    assert result["queries"] == [
        [span, "dictation"],
        ["on:2026-12-22", "dictation"],
        ["on:2026-12-23", "dictation"],
        ["on:2026-12-24", "all"],
        [f'in:"google chrome" {span}', "dictation"],
        [f"in:slack {span}", "dictation"],
        [span, "failed:dictation"],
    ]
    assert result["page"] == "history" and result["query"] == f'in:"google chrome" {span}'
    assert result["filter"] == "dictation"
    assert "streak" not in result["html"].lower()
    assert "Typing your dictations at 40 words a minute would have taken 30 min" in result["html"]


def test_weeks_and_months_open_all_their_days(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SHOWN
        + """
S.insightDays = 0;
shown.bars = [bar("2026-12-07", "2026-12-13", 5), bar("2026-12-14", "2026-12-20", 7)];
const weeks = queries(await open()).slice(1, 3);
shown.bars = [bar("2026-11-01", "2026-11-30", 5), bar("2026-12-01", "2026-12-24", 7)];
return { weeks, months: queries(await open()).slice(1, 3) };
""",
    )
    assert result["weeks"][0] == ["after:2026-12-06 before:2026-12-14", "dictation"]
    assert result["months"] == [["on:2026-11", "dictation"], ["on:2026-12", "dictation"]]


def test_the_name_it_keeps_getting_wrong_leads_and_is_put_right(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SHOWN
        + """
const form = (written, count, ordinary = false) => ({ written, count, ordinary });
names = { ...names, offers: [
  { name: "Guess", source: "guess", right: 0, forms: [form("Gess", 9)] },
  { name: "Tomasz", source: "dictionary", right: 1,
    forms: [form("Tomash", 5), form("to mash", 3), form("thomas", 2, true)] }] };
const html = await open();
await insightAction("insight-add", { dataset: { name: "Tomasz" } });
return { html, sent: H.sent("/api/misspelled").map((r) => r.body) };
""",
    )
    html = result["html"]
    assert html.index("It keeps getting Tomasz wrong") < html.index("words in the last 7 days")
    assert "8 times" in html and "Tomash" in html
    assert "thomas" not in html  # a word of its own isn't changed from here
    assert "Guess" not in html  # a guess is asked about in Dictionary, not claimed here
    assert result["sent"] == [
        {"do": "add", "offered": "Tomasz", "name": "Tomasz", "forms": ["Tomash", "to mash"]}
    ]


def test_a_name_put_right_says_how_it_did_since(tmp_path: Path) -> None:
    html = run_page(
        tmp_path,
        SHOWN
        + """
names = { ...names, added: [
  { name: "Tomasz", before: 14, wrong: 0, right: 6, day: "2026-12-20" },
  { name: "Noor", before: 3, wrong: 0, right: 0, day: "2026-12-23" }] };
return await open();
""",
    )
    assert "14 wrong before, 0 since" in html
    assert "3 wrong before. Not said since" in html  # nothing to be proud of yet


def test_the_arrow_keys_go_from_bar_to_bar_and_each_says_its_value(tmp_path: Path) -> None:
    html = run_page(tmp_path, SHOWN + "return await open();")
    assert html.count("data-bar=") == 3
    assert html.count('tabindex="0"') == 1  # one stop for Tab, the arrows do the rest
    assert "700 words in 2 dictations" in html and "nothing said" in html
    assert "500 words in 2 dictations and 1 voice note" in html


def test_with_nothing_counted_it_says_so_and_shows_no_empty_boxes(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SHOWN
        + """
shown = { ...shown, words: 0, dictations: 0, failed: 0, apps: [], first_day: null };
const never = await open();
shown.first_day = "2026-10-01";
return { never, notNow: await open() };
""",
    )
    assert "Nothing to count yet" in result["never"]
    assert "Nothing dictated in the last 7 days" in result["notNow"]
    for html in result.values():
        assert "grp" not in html and "data-bar" not in html


def test_an_insights_load_failure_can_be_retried_without_reopening(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SHOWN
        + """
H.routes["/api/insights"] = () => ({ ok: false, error: "The history is busy" });
const before = await open();
H.routes["/api/insights"] = () => ({ ok: true, insights: shown });
await insightAction("insight-retry", { dataset: {} });
const after = insightsPage();
return { before, after };
""",
    )
    assert "The history is busy" in result["before"]
    assert 'data-action="insight-retry"' in result["before"]
    assert "Loading…" not in result["before"]
    assert "1,200" in result["after"]
    assert "insight-retry" not in result["after"]


def test_a_failed_range_does_not_hide_another_ranges_figures(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        SHOWN
        + """
H.routes["/api/insights"] = ({ query }) => query.get("days") === "30"
  ? { ok: false, error: "The month is busy" } : { ok: true, insights: shown };
S.insightDays = 30;
const failed = await open();
S.insightDays = 7;
await load("insights");
return { failed, week: insightsPage() };
""",
    )
    assert "The month is busy" in result["failed"]
    assert "1,200" in result["week"]
    assert "insight-retry" not in result["week"]


def test_failed_dictations_open_only_that_mode_with_an_escape_to_all(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        """
S.hist.filter = "failed:dictation";
const filters = () => [historyQuery().get("mode"), historyQuery().get("status"), shownFilter()];
const dictations = filters();
const chips = failureKinds();
S.hist.filter = "status:failed";
return { dictations, chips, all: filters() };
""",
    )
    assert result["dictations"] == ["dictation", "failed", "failed"]
    assert 'data-value="failed:dictation" aria-pressed="true"' in result["chips"]
    assert 'data-value="status:failed"' in result["chips"]
    assert result["all"] == [None, "failed", "failed"]


def test_failure_only_history_does_not_claim_there_were_no_dictations(tmp_path: Path) -> None:
    html = run_page(
        tmp_path,
        SHOWN
        + """
shown = { ...shown, words: 0, dictations: 0, failed: 2, apps: [], bars: [] };
return await open();
""",
    )
    assert "No dictations in this time" not in html
    assert "2 of 2 dictations" in html
    assert "No words written" in html
