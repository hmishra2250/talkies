"""Meeting analysis can be started and stopped without silently sending a backlog."""

from pathlib import Path

from test_web_app import MEETING, run_page

BATCH = (
    MEETING
    + """
S.service = { state: "idle",
  meeting_analysis: { running: false, total: 0, done: 0, failed: 0, skipped: 0 } };
S.settings = { switches: { auto_analyze_meetings: true }, notes_provider: "local" };
S.meetings = [meeting(1)];
"""
)


def test_cloud_backlog_waits_for_confirmation_and_keeps_preview_token(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        BATCH
        + """
H.routes["/api/meetings/analyze"] = ({ body }) => body.action === "preview"
  ? { ok: true, count: 47, token: "snapshot-47",
    model: { cloud: true, model: "Claude", destination: "Anthropic", server: "Claude Code" } }
  : { ok: true, meeting_analysis: { running: true, total: 47, done: 0, failed: 0, skipped: 0 } };
go("meetings"); await H.advance(0);
await click({ action: "meeting-analysis-preview" });
const before = H.sent("/api/meetings/analyze").map(r => r.body);
const preview = region("mtg-analysis").innerHTML;
await click({ action: "meeting-analysis-start" });
return { before, preview, after: H.sent("/api/meetings/analyze").map(r => r.body) };
""",
    )
    assert result["before"] == [{"action": "preview"}]
    assert "47 meetings" in result["preview"]
    assert "Anthropic" in result["preview"] and "any notes you typed" in result["preview"]
    assert result["after"] == [
        {"action": "preview"},
        {"action": "start", "token": "snapshot-47", "consent": True},
    ]


def test_cancel_preview_does_not_start_work(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        BATCH
        + """
H.routes["/api/meetings/analyze"] = () => ({ ok: true, count: 3, token: "local-3",
  model: { cloud: false, model: "Llama" } });
go("meetings"); await H.advance(0);
await click({ action: "meeting-analysis-preview" });
await click({ action: "meeting-analysis-dismiss" });
return H.sent("/api/meetings/analyze").map(r => r.body.action);
""",
    )
    assert result == ["preview"]


def test_no_model_explains_setup_and_never_starts(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        BATCH
        + """
H.routes["/api/meetings/analyze"] = () => ({ ok: true, count: 9, token: "none", model: null });
go("meetings"); await H.advance(0);
await click({ action: "meeting-analysis-preview" });
return region("mtg-analysis").innerHTML;
""",
    )
    assert "9 meetings" in result
    assert 'data-action="answerers-open"' in result
    assert 'data-action="meeting-analysis-start"' not in result


def test_batch_progress_updates_from_health_and_stop_keeps_results(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        BATCH
        + """
go("meetings"); await H.advance(0);
H.routes["/api/health"] = () => ({ ok: true, service: { state: "idle",
  meeting_analysis: { running: true, total: 9, done: 3, failed: 1, skipped: 1 } } });
await loadHealth();
const running = region("mtg-analysis").innerHTML;
H.routes["/api/meetings/analyze"] = () => ({ ok: true,
  meeting_analysis: { running: true, stopping: true, total: 9, done: 3, failed: 1, skipped: 1 } });
await click({ action: "meeting-analysis-stop" });
const stopping = region("mtg-analysis").innerHTML;
H.routes["/api/health"] = () => ({ ok: true, service: { state: "idle",
  meeting_analysis: { running: false, total: 9, done: 4, failed: 1, skipped: 1 } } });
await loadHealth();
return { running, stopping, done: region("mtg-analysis").innerHTML };
""",
    )
    assert "3 analyzed" in result["running"]
    assert "1 failed" in result["running"]
    assert "1 skipped" in result["running"]
    assert 'data-action="meeting-analysis-stop"' in result["running"]
    assert "Stopping" in result["stopping"]
    assert "4 analyzed" in result["done"]
    assert 'data-action="meeting-analysis-preview"' in result["done"]


def test_automatic_local_analysis_has_a_visible_settings_switch(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        BATCH
        + """
return notesGroup({ switches: { auto_analyze_meetings: true },
  notes_provider: "local", notes_providers: [{ id: "local" }], options: {} });
""",
    )
    assert result[0] == "Meeting notes"
    html = "".join(result[1])
    assert 'data-key="auto_analyze_meetings"' in html
    assert 'aria-checked="true"' in html
    assert "local model" in html


def test_finishing_between_polls_refreshes_meetings_and_insights(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        BATCH
        + """
let wrote = false;
H.routes["/api/history"] = () => ({ ok: true,
  items: [meeting(1, { metadata: wrote ? { summary: "Ready" } : {} })] });
go("meetings"); await H.advance(0);
S.insights.set(7, { meetings: { with_notes: 0 } });
wrote = true;
H.routes["/api/health"] = () => ({ ok: true, service: { state: "idle", writing_up: [],
  meeting_analysis: { running: false, total: 1, done: 1 } } });
await loadHealth(); await H.advance(0);
return { notes: S.meetings[0].metadata.summary, cached: S.insights.has(7) };
""",
    )
    assert result == {"notes": "Ready", "cached": False}


def test_opening_meetings_never_starts_or_previews_a_backlog(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        BATCH
        + """
go("meetings"); await H.advance(0);
await loadHealth(); await H.advance(0);
return H.sent("/api/meetings/analyze");
""",
    )
    assert result == []


def test_a_rejected_snapshot_requires_another_preview(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        BATCH
        + """
H.routes["/api/meetings/analyze"] = ({body}) => body.action === "preview"
  ? { ok: true, count: 1, token: "old", model: { cloud: false, model: "Llama" } }
  : { ok: false, error: "Your choice changed. Check again." };
go("meetings"); await H.advance(0);
await click({ action: "meeting-analysis-preview" });
await click({ action: "meeting-analysis-start" });
const message = region("mtg-analysis").innerHTML;
await click({ action: "meeting-analysis-start" });
return { message, actions: H.sent("/api/meetings/analyze").map(r => r.body.action) };
""",
    )
    assert "Your choice changed. Check again." in result["message"]
    assert result["actions"] == ["preview", "start"]


def test_analysis_controls_fit_both_skins_at_narrow_and_wide_sizes(tmp_path: Path) -> None:
    import html
    import json
    import re
    import shutil
    import subprocess

    import pytest
    from test_web_layout import SERVICE
    from test_web_setup_key_layout import BROWSER

    from talkies.dashboard import WEB_ROOT

    if BROWSER is None:
        pytest.skip("a browser measures meeting analysis controls")
    web = tmp_path / "web"
    shutil.copytree(WEB_ROOT, web)
    measure = """<script>
(async () => {
  go("meetings");
  while (!document.querySelector('.meeting-analysis'))
    await new Promise(next => setTimeout(next, 20));
  await document.fonts.ready;
  const cases = [];
  const read = (stage) => {
    const row = document.querySelector('.meeting-analysis');
    const edge = row.getBoundingClientRect();
    const buttons = [...row.querySelectorAll('button')].map(b => b.getBoundingClientRect());
    const detail = row.querySelector('.s').getBoundingClientRect();
    cases.push({stage, fits: row.scrollWidth <= row.clientWidth + 1,
      pageFits: document.documentElement.scrollWidth <= innerWidth,
      buttonsFit: buttons.every(r => r.left >= edge.left && r.right <= edge.right),
      noOverlap: buttons.every(r =>
        Math.min(r.right, detail.right) - Math.max(r.left, detail.left) <= 1 ||
        Math.min(r.bottom, detail.bottom) - Math.max(r.top, detail.top) <= 1)});
  };
  read('idle');
  S.meetingAnalysis.preview = {count: 12345, token: 't', model: {cloud: true,
    model: 'A model with a long name',
    destination: 'An organization with a very long descriptive name'}};
  updateMeetingAnalysis(); read('cloud');
  S.service.meeting_analysis = {running: true, total: 12345, done: 101, failed: 3, skipped: 5};
  updateMeetingAnalysis(); read('progress');
  S.service.meeting_analysis.running = false;
  S.meetingAnalysis.preview = null;
  S.meetingAnalysis.error = 'Cannot write meeting notes. Choose a model and try again.';
  updateMeetingAnalysis(); read('error');
  parent.postMessage([location.search + innerWidth, cases], '*');
})().catch(error =>
  parent.postMessage([location.search + innerWidth, {error: String(error)}], '*'));
</script>"""
    index = (web / "index.html").read_text()
    index = index.replace('<script src="js/core.js">', SERVICE + '<script src="js/core.js">')
    (web / "index.html").write_text(index.replace("</body>", measure + "</body>"))
    sizes = [(skin, width) for skin in ("mac", "gnome") for width in (320, 375, 719, 860, 1280)]
    frames = "".join(
        f'<iframe src="index.html?skin={skin}" width="{width}" height="760"></iframe>'
        for skin, width in sizes
    )
    page = web / "frames.html"
    page.write_text(
        "<!doctype html><pre></pre><script>const all = {};"
        "addEventListener('message', e => {all[e.data[0]] = e.data[1];"
        "document.querySelector('pre').textContent = JSON.stringify(all);});</script>" + frames
    )
    done = subprocess.run(
        [
            str(BROWSER),
            "--headless",
            "--no-sandbox",
            "--disable-gpu",
            "--mute-audio",
            "--no-first-run",
            "--disable-background-networking",
            "--host-resolver-rules=MAP * ~NOTFOUND",
            f"--user-data-dir={tmp_path / 'browser'}",
            "--virtual-time-budget=8000",
            "--dump-dom",
            page.as_uri(),
        ],
        capture_output=True,
        text=True,
        check=True,
        timeout=60,
    )
    output = re.search(r"<pre>(.*?)</pre>", done.stdout, re.DOTALL)
    assert output and output.group(1), done.stdout[:2000]
    seen = json.loads(html.unescape(output.group(1)))
    assert len(seen) == len(sizes), seen
    for size, cases in seen.items():
        assert len(cases) == 4, (size, cases)
        for case in cases:
            assert all(case[k] for k in ("fits", "pageFits", "buttonsFit", "noOverlap")), (
                size,
                case,
            )


def test_never_send_keeps_cloud_batch_manual_action_blocked(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        BATCH
        + """
S.settings.switches.never_send = true;
H.routes["/api/meetings/analyze"] = () => ({ ok: true, count: 2, token: "cloud",
  model: { cloud: true, model: "Claude", destination: "Anthropic" } });
go("meetings"); await H.advance(0);
await click({ action: "meeting-analysis-preview" });
const panel = region("mtg-analysis").innerHTML;
await click({ action: "meeting-analysis-start" });
return { panel, actions: H.sent("/api/meetings/analyze").map(r => r.body.action) };
""",
    )
    assert "Never send anything" in result["panel"]
    assert 'data-action="meeting-analysis-start"' not in result["panel"]
    assert result["actions"] == ["preview"]
