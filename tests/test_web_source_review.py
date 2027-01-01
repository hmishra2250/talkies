"""Consequential meeting claims keep a visible, bounded route to their source."""

from pathlib import Path

import pytest
from test_web_app import NODE, run_page
from test_web_proof import LISTS, PAGE

pytestmark = pytest.mark.skipif(NODE is None, reason="node runs the window's script")


def test_unsupported_decisions_explain_the_missing_source_in_lists(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        LISTS
        + """
await open();
await H.advance(0);
go("todos");
await H.advance(0);
const before = part("todo-decided");
await click({ action: "proof", id: "9", n: "0" });
await H.advance(0);
return { before, after: part("todo-decided"), playing: S.playing };
""",
    )
    assert "No source" in result["before"]
    assert "No source found" in result["after"]
    assert "Check the recording before using this decision or action" in result["after"]
    assert result["playing"] is None


def test_missing_audio_is_explained_even_beside_a_wide_transcript(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        PAGE
        + """
answer = where(false);
nodes.scroller.clientWidth = 1400;
await arrive();
await press("proof", 2);
return { shown: shown(), heard };
""",
    )
    assert "Audio is unavailable" in result["shown"]
    assert "Open in transcript" in result["shown"]
    assert result["heard"] == []


def test_unsupported_claim_without_audio_explains_both_limits(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        PAGE
        + """
answer = where(false);
await arrive();
await press("proof", 3);
return { shown: shown(), heard };
""",
    )
    assert "No source found" in result["shown"]
    assert "Audio is unavailable" in result["shown"]
    assert "Check the saved transcript" in result["shown"]
    assert result["heard"] == []


@pytest.mark.parametrize(
    "place",
    [
        "{ start: null, end: null }",
        "{ start: -1, end: 4 }",
        "{ start: 62, end: 61 }",
        "{ start: 62, end: 66, at: 80 }",
    ],
)
def test_invalid_source_timing_never_starts_audio(tmp_path: Path, place: str) -> None:
    result = run_page(
        tmp_path,
        PAGE
        + f"""
Object.assign(answer.lines[2].places[0], {place});
answer.lines[2].places = answer.lines[2].places.slice(0, 1);
await arrive();
await press("proof", 2);
return {{ shown: shown(), heard }};
""",
    )
    assert result["heard"] == []
    assert "No reliable audio timing" in result["shown"]
    assert 'data-action="proof-play"' not in result["shown"]
    assert "NaN" not in result["shown"]


def test_source_context_plays_the_whole_bounded_exchange(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        PAGE
        + """
answer.lines[2].places[0].at = 64;
await arrive();
await press("proof", 2);
const card = shown();
await press("proof-context", 2);
await reach(66.01);
return { card, heard, until: sound.until };
""",
    )
    assert "Hear context" in result["card"]
    assert "1:02–1:06" in result["card"]
    assert result["heard"] == ["play 63.5", "play 61.5", "pause 66.01"]
    assert result["until"] is None


def test_changed_segment_timing_invalidates_the_old_source(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        PAGE
        + """
await arrive();
const before = H.requests.filter(r => r.path === "/api/proofs").length;
shownItem().metadata.segments = [{start: 100, end: 110, text: "A corrected source."}];
await press("proof", 2);
await H.advance(0);
return { heard, after: H.requests.filter(r => r.path === "/api/proofs").length,
  before, toast: nodes.toast.textContent };
""",
    )
    assert result["heard"] == []
    assert result["after"] > result["before"]
    assert "meeting changed" in result["toast"]


@pytest.mark.parametrize("deleted", [False, True])
def test_list_sources_are_refreshed_before_playing(tmp_path: Path, deleted: bool) -> None:
    result = run_page(
        tmp_path,
        LISTS
        + f"""
await open();
await H.advance(0);
const heard = [];
playPassage = async (_item, start, end) => heard.push([start, end]);
const old = S.proofs.get(9);
const changed = JSON.parse(JSON.stringify(old));
changed.lines[1].places[0].start = 20;
changed.lines[1].places[0].end = 30;
H.routes["/api/proofs"] = () => ({{ ok: true, meetings: {"[]" if deleted else "[changed]"} }});
await click({{ action: "proof", id: "9", n: "1" }});
await H.advance(0);
return {{ heard, toast: nodes.toast.textContent, requests: H.requests.map(r => r.path) }};
""",
    )
    assert result["heard"] == []
    assert "source changed" in result["toast"]
    assert all(path.startswith("/api/") for path in result["requests"])


@pytest.mark.parametrize("cancel", ["navigate", "close", "remove"])
def test_pending_source_checks_cannot_restart_playback_after_cancellation(
    tmp_path: Path, cancel: str
) -> None:
    cancel_js = {
        "navigate": 'go("todos");',
        "close": "closeProof();",
        "remove": "savedContentRevision++; S.proofs.delete(9);",
    }[cancel]
    result = run_page(
        tmp_path,
        LISTS
        + f"""
await open();
await H.advance(0);
const heard = [];
playPassage = async (_item, start, end) => heard.push([start, end]);
const snapshot = JSON.parse(JSON.stringify(S.proofs.get(9)));
let finish;
H.routes["/api/proofs"] = () => new Promise(resolve => {{ finish = resolve; }});
const pending = pressProof(9, 1, 0);
await H.settle();
{cancel_js}
finish({{ok: true, meetings: [snapshot]}});
await pending;
return {{ heard }};
""",
    )
    assert result["heard"] == []


@pytest.mark.parametrize("skin", ["mac", "gnome"])
@pytest.mark.parametrize("dark", [False, True])
def test_source_review_controls_fit_narrow_and_wide_windows(
    tmp_path: Path, skin: str, dark: bool
) -> None:
    import html
    import json
    import re
    import subprocess

    from test_web_setup_key_layout import BROWSER

    from talkies.dashboard import WEB_ROOT

    if BROWSER is None:
        pytest.skip("a browser measures source review controls")
    cards = run_page(
        tmp_path,
        PAGE
        + """
answer.lines[2].places[0].at = 64;
await arrive();
S.heard = {id: 1, n: 2};
const available = proofCard(1, 2);
S.proofs.get(1).audio = false;
const missing = proofCard(1, 2);
S.heard = {id: 1, n: 3};
return [available, missing, proofCard(1, 3)];
""",
    )
    cases = "".join(
        f'<section data-case="{width}-{n}" style="width:{width}px;margin:20px;padding:0 16px">'
        f'<div class="summary proofs read">{card}</div></section>'
        for width in (280, 375, 640, 1080)
        for n, card in enumerate(cards)
    )
    page = tmp_path / "source-review.html"
    page.write_text(
        f'<!doctype html><html data-skin="{skin}"><head>'
        f'<link rel="stylesheet" href="{(WEB_ROOT / "app.css").as_uri()}">'
        f"</head><body>{cases}<pre></pre>"
        """<script>
(async () => {
  await document.fonts.ready;
  const all = [...document.querySelectorAll('[data-case]')].map(section => {
    const outside = section.getBoundingClientRect();
    return {name: section.dataset.case,
      fits: section.scrollWidth <= section.clientWidth + 1,
      buttons: [...section.querySelectorAll('button')].map(button => {
        const rect = button.getBoundingClientRect();
        return {label: button.textContent || button.getAttribute('aria-label'),
          left: rect.left >= outside.left - 1, right: rect.right <= outside.right + 1,
          textFits: button.scrollWidth <= button.clientWidth + 1};
      })};
  });
  document.querySelector('pre').textContent = JSON.stringify(all);
})();
</script></body></html>""",
        encoding="utf-8",
    )
    args = [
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
    ]
    if dark:
        args.append("--force-dark-mode")
    done = subprocess.run(
        [*args, page.as_uri()], capture_output=True, text=True, check=True, timeout=45
    )
    measurement = re.search(r"<pre>(.*?)</pre>", done.stdout, re.DOTALL)
    assert measurement and measurement.group(1), done.stdout[:1000]
    measured = json.loads(html.unescape(measurement.group(1)))
    assert len(measured) == 12
    for case in measured:
        assert case["fits"], case
        for button in case["buttons"]:
            assert button["left"] and button["right"] and button["textFits"], (case, button)
