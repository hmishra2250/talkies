"""Live controls and lifecycle labels fit the narrow floating panel in both skins."""

import html
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from test_web_layout import SERVICE
from test_web_setup_key_layout import BROWSER

from talkies.dashboard import WEB_ROOT


@pytest.mark.skipif(BROWSER is None, reason="a headless browser measures panel controls")
def test_live_panel_status_and_controls_fit_narrow_and_wide_windows(tmp_path: Path):
    web = tmp_path / "web"
    shutil.copytree(WEB_ROOT, web)
    service = SERVICE.replace(
        "window.fetch =",
        """answers["/api/live"] = { active: true, mode: "meeting", started_at: "A", elapsed: 120,
  app: "A meeting with a long descriptive title that must not cover the controls",
  speech_model: "Parakeet v3 with a deliberately long local model label", speech_model_ready: true,
  segments: [{start: 0, end: 3, speaker: "you", text: "The launch is on Monday."}] };
window.fetch =""",
    )
    service = service.replace(
        "<script>",
        "<script>addEventListener('error', e => "
        "parent.postMessage([location.search, {error: e.message}], '*'));",
    )
    measure = """<script>
(async () => {
  go("live");
  while (!document.querySelector('[data-region="lp-phase"]'))
    await new Promise(next => setTimeout(next, 20));
  const read = () => {
    const head = [...document.querySelector('.lp-head').children].filter(e => !e.hidden);
    const boxes = head.map(e => e.getBoundingClientRect());
    const overlap = boxes.some((a, i) => boxes.slice(i + 1).some(b =>
      Math.min(a.right, b.right) - Math.max(a.left, b.left) > 1 &&
      Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top) > 1));
    const status = document.querySelector('.caption-status').getBoundingClientRect();
    return {width: document.documentElement.scrollWidth, viewport: innerWidth, overlap,
      controlsFit: boxes.every(r => r.left >= 0 && r.right <= innerWidth),
      statusFits: status.left >= 0 && status.right <= innerWidth,
      phase: document.querySelector('[data-region="lp-phase"]').textContent};
  };
  const recording = read();
  answers["/api/live"] = {...answers["/api/live"], active: false, finishing: true};
  await loadLive();
  updatePage();
  parent.postMessage([location.search, {recording, finishing: read()}], "*");
})();
</script>"""
    index = (web / "index.html").read_text()
    index = index.replace('<script src="js/core.js">', service + '<script src="js/core.js">')
    (web / "index.html").write_text(index.replace("</body>", measure + "</body>"))
    sizes = [(skin, width) for skin in ("mac", "gnome") for width in (320, 480, 800)]
    frames = "".join(
        f'<iframe src="index.html?compact=1&skin={skin}&width={width}" '
        f'width="{width}" height="620"></iframe>'
        for skin, width in sizes
    )
    page = web / "frames.html"
    page.write_text(
        "<!doctype html><pre></pre><script>const all = {};"
        "addEventListener('message', e => {all[e.data[0]] = e.data[1];"
        "document.querySelector('pre').textContent = JSON.stringify(all);});</script>" + frames
    )
    result = subprocess.run(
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
    output = re.search(r"<pre>(.*?)</pre>", result.stdout, re.DOTALL)
    assert output and output.group(1), result.stdout[:2000]
    seen = json.loads(html.unescape(output.group(1)))
    assert len(seen) == len(sizes), seen
    for size, stages in seen.items():
        for phase, measurements in stages.items():
            assert measurements["width"] == measurements["viewport"], (size, measurements)
            assert not measurements["overlap"], (size, measurements)
            assert measurements["controlsFit"] and measurements["statusFits"], (size, measurements)
            assert measurements["phase"] == (
                "Recording" if phase == "recording" else "Finishing transcript"
            )
