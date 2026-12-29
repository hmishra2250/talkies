"""Home and Insights share requests without reviving invalidated figures or failures."""

from pathlib import Path

import pytest
from test_web_app import NODE, run_page

pytestmark = pytest.mark.skipif(NODE is None, reason="node runs the window's script")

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


def test_speed_changed_in_another_window_updates_each_pending_range(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        DEFERRED
        + """
S.insights.set(0, { words: 100, typing_wpm: 40 });
S.settings.options.language = "en";
H.routes["/api/settings"] = () => ({ ok: true, settings: { options: { typing_wpm: 60 } } });
const week = loadInsights(7);
const month = loadInsights(30);
await H.settle();
answer(0, 7, 60);
await week;
answer(1, 30, 60);
await month;
return { options: S.settings.options, old: S.insights.has(0),
  week: S.insights.get(7)?.words, month: S.insights.get(30)?.words };
""",
    )
    assert result == {
        "options": {"language": "en", "typing_wpm": 60},
        "old": False,
        "week": 7,
        "month": 30,
    }


def test_inconsistent_speed_recounts_once_then_offers_retry(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        DEFERRED
        + """
S.insights.set(30, { words: 99, typing_wpm: 20 });
H.routes["/api/settings"] = () => ({ ok: true, settings: { options: { typing_wpm: 40 } } });
loadInsights(30).catch(() => {});
await H.settle();
answer(0, 31, 60);
await H.settle();
if (requests.length === 2) answer(1, 32, 60);
await H.settle();
return { count: requests.length, stale: S.insights.has(30),
  retry: insightsPage().includes('data-action="insight-retry"'), pending: S.insights.pending.size };
""",
    )
    assert result == {"count": 2, "stale": False, "retry": True, "pending": 0}


def test_clear_while_checking_speed_retires_the_settings_response(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        DEFERRED
        + """
let reply;
H.routes["/api/settings"] = () => new Promise(resolve => { reply = resolve; });
const old = loadInsights(7);
await H.settle();
answer(0, 99, 60);
await H.settle();
S.insights.clear();
const fresh = loadInsights(7);
await H.settle();
reply({ ok: true, settings: { options: { typing_wpm: 60 } } });
await old;
answer(1, 7, 40);
await fresh;
return { count: requests.length, speed: S.settings.options.typing_wpm,
  words: S.insights.get(7)?.words };
""",
    )
    assert result == {"count": 2, "speed": 40, "words": 7}


def test_late_settings_check_cannot_undo_a_confirmed_speed(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        DEFERRED
        + """
const checks = [];
H.routes["/api/settings"] = () => new Promise(resolve => checks.push(typing_wpm =>
  resolve({ ok: true, settings: { options: { typing_wpm } } })));
const week = loadInsights(7);
const month = loadInsights(30);
await H.settle();
answer(0, 7, 60);
answer(1, 30, 60);
await H.settle();
checks[1](60);
await month;
checks[0](40);
await H.settle();
if (requests.length > 2) answer(2, 7, 40);
await week;
return { speed: S.settings.options.typing_wpm, count: requests.length, ranges: S.insights.size };
""",
    )
    assert result == {"speed": 60, "count": 2, "ranges": 2}


@pytest.mark.parametrize("missing", ["{}", "{ insights: null }"])
def test_missing_figures_offer_retry_without_a_home_toast(tmp_path: Path, missing: str) -> None:
    result = run_page(
        tmp_path,
        DEFERRED
        + f"""
S.insightDays = 7;
const loading = load("home");
await H.settle();
requests[0].resolve({{ ok: true, ...{missing} }});
await loading;
const error = {{ retry: insightsPage().includes('data-action="insight-retry"'),
  cached: S.insights.has(7), toast: H.posted.some(message => message.toast) }};
const fresh = loadInsights(7);
await H.settle();
answer(1, 12);
await fresh;
return {{ error, words: S.insights.get(7)?.words, cleared: !S.insightErrors.has(7) }};
""",
        search="?shell=native",
    )
    assert result == {
        "error": {"retry": True, "cached": False, "toast": False},
        "words": 12,
        "cleared": True,
    }
