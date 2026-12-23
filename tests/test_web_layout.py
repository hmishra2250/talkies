"""The window's layout in a real browser, for what only a browser can say: which part scrolls.

The page's own files, answered by a few lines of script in place of the service, in frames of the
sizes asked about. Both skins are looked at on Linux, where a Chromium or Chrome can run without a
window; on a Mac, and without such a browser, it is skipped.
"""

from __future__ import annotations

import html
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from talkies.dashboard import WEB_ROOT


def _browser() -> str | None:
    if sys.platform != "linux":
        return None
    browsers = os.environ.get("PLAYWRIGHT_BROWSERS_PATH") or Path.home() / ".cache/ms-playwright"
    shells = Path(browsers).glob("chromium_headless_shell-*/*/*shell")
    if found := sorted(map(str, shells)):
        return found[-1]
    names = ("chromium", "chromium-browser", "google-chrome", "google-chrome-stable")
    return next((path for name in names if (path := shutil.which(name))), None)


BROWSER = _browser()  # before a test changes HOME

SERVICE = """<script>
const lines = Array.from({ length: 300 }, (_, i) => ({ start: i * 30, end: i * 30 + 5,
  speaker: i % 2 ? "you" : "them", text: `Line ${i} of the talk.` }));
const meeting = (id, segments) => ({ id, mode: "meeting", status: "saved", text: "Line", words: 1,
  duration_seconds: 9000, created_at: new Date(Date.now() - id * 1000).toISOString(),
  metadata: { title: `Meeting ${id}`, segments } });
const answers = {
  "/api/health": { service: { state: "idle" }, build: "b1" },
  "/api/stats": { stats: { count: 2, by_status: {} } },
  "/api/settings": { settings: { replacements: [], snippets: [] } },
  "/api/hotkey": { hotkey: {} },
  "/api/history": { items: [meeting(1, lines), meeting(2, lines.slice(0, 3))] },
  "/api/live": { active: false },
  "/api/notes-model": { model: null, templates: [] },
};
window.fetch = async (url) => ({ ok: true, status: 200,
  json: async () => ({ ok: true, ...answers[String(url).split("?")[0]] }) });
</script>"""

MEASURE = """<script>
(async () => {
  go("history");
  while (!document.querySelector(".det .ln")) await new Promise((next) => setTimeout(next, 20));
  const pane = document.querySelector(".det");
  const page = document.querySelector("#scroller");
  const hidden = (el) => el.scrollHeight - el.clientHeight;
  const seen = { page: hidden(page), pane: hidden(pane) };
  pane.scrollTop = pane.scrollHeight;
  const last = [...pane.querySelectorAll(".ln")].at(-1).getBoundingClientRect();
  seen.end = last.bottom > 0 && last.bottom <= innerHeight;
  seen.list = document.querySelector(".list .row").getBoundingClientRect().top > 0;
  parent.postMessage([location.search + innerWidth, seen], "*");
})();
</script>"""

SIZES = [(skin, width) for skin in ("mac", "gnome") for width in (1080, 860)]


@pytest.mark.skipif(BROWSER is None, reason="no Chromium or Chrome on Linux")
def test_a_long_item_scrolls_in_its_pane_and_the_page_stays(tmp_path: Path) -> None:
    web = tmp_path / "web"
    shutil.copytree(str(WEB_ROOT), web)
    index = (web / "index.html").read_text(encoding="utf-8")
    first = '<script src="js/core.js">'
    assert index.count(first) == 1
    index = index.replace(first, SERVICE + first).replace("</body>", MEASURE + "</body>")
    (web / "index.html").write_text(index, encoding="utf-8")
    frames = "".join(
        f'<iframe src="index.html?skin={skin}" width="{width}" height="760"></iframe>'
        for skin, width in SIZES
    )
    (web / "frames.html").write_text(
        "<!doctype html><pre></pre><script>const all = {}; addEventListener('message', (event) => {"
        " all[event.data[0]] = event.data[1];"
        " document.querySelector('pre').textContent = JSON.stringify(all); });</script>" + frames,
        encoding="utf-8",
    )
    page = subprocess.run(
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
            "--virtual-time-budget=10000",
            "--dump-dom",
            (web / "frames.html").as_uri(),
        ],
        capture_output=True,
        text=True,
        check=True,
        timeout=600,  # only so that one that hangs is not left running
    ).stdout
    said = re.search(r"<pre>(.*?)</pre>", page, re.DOTALL)
    assert said and said.group(1), page[:2000]
    seen = json.loads(html.unescape(said.group(1)))
    assert sorted(seen) == sorted(f"?skin={skin}{width}" for skin, width in SIZES)
    for size, parts in seen.items():
        assert parts["page"] <= 1, (size, parts)
        assert parts["pane"] > 5000, (size, parts)
        assert parts["end"] and parts["list"], (size, parts)
