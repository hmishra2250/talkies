"""Home and Insights share requests without reviving invalidated figures or failures."""

from pathlib import Path

import pytest
from test_web_app import run_page

DEFERRED = """
S.insights.clear();
S.insightErrors.clear();
S.settings = { options: { typing_wpm: 40 } };
const requests = [];
H.routes["/api/insights"] = ({ query }) => new Promise(resolve => {
  requests.push({ days: query.get("days"), resolve });
});
const answer = (index, words = 10, typing = 40) => requests[index].resolve({
  ok: true, insights: { words, typing_wpm: typing }
});
"""


def test_rapid_home_loads_share_one_week_request(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        DEFERRED
        + """
const pages = [load("home"), load("home"), load("home")];
await H.settle();
const count = requests.length;
requests.forEach((_, index) => answer(index));
await Promise.all(pages);
return { count, words: S.insights.get(7)?.words };
""",
    )
    assert result == {"count": 1, "words": 10}


@pytest.mark.parametrize("failed", [False, True])
def test_old_request_cannot_publish_or_remove_new_request_after_clear(
    tmp_path: Path, failed: bool
) -> None:
    result = run_page(
        tmp_path,
        DEFERRED
        + """
const old = loadInsights(7).catch(error => error.message);
await H.settle();
S.insights.clear();
const fresh = loadInsights(7);
await H.settle();
"""
        + (
            "requests[0].resolve({ ok: false, error: 'Old private figures failed' });"
            if failed
            else "answer(0, 999);"
        )
        + """
const oldResult = await old;
const stale = S.insights.has(7) || S.insightErrors.has(7);
const joined = loadInsights(7);
await H.settle();
const count = requests.length;
for (let index = 1; index < requests.length; index++) answer(index, 20);
await Promise.all([fresh, joined]);
return { stale, count, oldResult: oldResult ?? null, words: S.insights.get(7)?.words };
""",
    )
    assert result == {"stale": False, "count": 2, "oldResult": None, "words": 20}


def test_distinct_ranges_do_not_share_requests(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        DEFERRED
        + """
const pages = [loadInsights(7), loadInsights(30), loadInsights(7), loadInsights(30)];
await H.settle();
const ranges = requests.map(request => request.days);
requests.forEach((_, index) => answer(index, 10 + index));
await Promise.all(pages);
return { ranges, week: S.insights.get(7)?.words, month: S.insights.get(30)?.words };
""",
    )
    assert result == {"ranges": ["7", "30"], "week": 10, "month": 11}


def test_current_error_is_shared_and_next_attempt_retries(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        DEFERRED
        + """
const first = loadInsights(7).catch(error => error.message);
const second = loadInsights(7).catch(error => error.message);
await H.settle();
requests.forEach(request => request.resolve({ ok: false, error: "Busy" }));
const failures = await Promise.all([first, second]);
const error = S.insightErrors.get(7);
const retried = loadInsights(7);
await H.settle();
const retryError = S.insightErrors.get(7) ?? null;
answer(requests.length - 1, 30);
await retried;
return { failures, error, retryError, count: requests.length, words: S.insights.get(7)?.words };
""",
    )
    assert result == {
        "failures": ["Busy", "Busy"],
        "error": "Busy",
        "retryError": None,
        "count": 2,
        "words": 30,
    }


def test_typing_speed_change_supersedes_inflight_request(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        DEFERRED
        + """
const old = loadInsights(7);
await H.settle();
S.settings.options.typing_wpm = 60;
const fresh = loadInsights(7);
const joined = loadInsights(7);
await H.settle();
answer(0, 40, 40);
await old;
const stale = S.insights.has(7);
const count = requests.length;
for (let index = 1; index < requests.length; index++) answer(index, 60, 60);
await Promise.all([fresh, joined]);
const cached = await loadInsights(7);
return { stale, count, cached };
""",
    )
    assert result == {"stale": False, "count": 2, "cached": {"words": 60, "typing_wpm": 60}}


def test_typing_change_without_new_load_does_not_publish_old_figures(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        DEFERRED
        + """
const old = loadInsights(7);
await H.settle();
S.settings.options.typing_wpm = 60;
answer(0, 40, 40);
await old;
return { cached: S.insights.has(7), error: S.insightErrors.has(7) };
""",
    )
    assert result == {"cached": False, "error": False}


def test_recounting_cached_figures_uses_the_new_typing_speed(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        DEFERRED
        + """
S.insights.set(7, { words: 40, typing_wpm: 40 });
const kept = await loadInsights(7);
S.settings.options.typing_wpm = 60;
const fresh = loadInsights(7);
await H.settle();
const count = requests.length;
answer(0, 60, 60);
await fresh;
return { kept, count, cached: S.insights.get(7) };
""",
    )
    assert result == {
        "kept": {"words": 40, "typing_wpm": 40},
        "count": 1,
        "cached": {"words": 60, "typing_wpm": 60},
    }


def test_startup_settings_arrival_joins_the_existing_home_request(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        DEFERRED
        + """
S.settings = null;
const first = loadInsights(7);
await H.settle();
S.settings = { options: { typing_wpm: 40 } };
const second = loadInsights(7);
await H.settle();
const count = requests.length;
requests.forEach((_, index) => answer(index, 40, 40));
const results = await Promise.all([first, second]);
return { count, results, cached: S.insights.get(7) };
""",
    )
    figures = {"words": 40, "typing_wpm": 40}
    assert result == {"count": 1, "results": [figures, figures], "cached": figures}


def test_startup_response_at_wrong_speed_is_recounted_without_publishing(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        DEFERRED
        + """
S.settings = null;
const first = loadInsights(7);
await H.settle();
S.settings = { options: { typing_wpm: 60 } };
const second = loadInsights(7);
await H.settle();
const before = requests.length;
answer(0, 40, 40);
await H.settle();
const stale = S.insights.has(7);
const after = requests.length;
for (let index = 1; index < requests.length; index++) answer(index, 60, 60);
await Promise.all([first, second]);
return { before, after, stale, cached: S.insights.get(7) };
""",
    )
    assert result == {
        "before": 1,
        "after": 2,
        "stale": False,
        "cached": {"words": 60, "typing_wpm": 60},
    }
