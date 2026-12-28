"""A pressed setup key stays in place while transcript playback keeps its highlight."""

from __future__ import annotations

import html
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest
from test_web_layout import BROWSER as LINUX_BROWSER

from talkies.dashboard import WEB_ROOT

MAC_CACHE = Path(
    os.environ.get("PLAYWRIGHT_BROWSERS_PATH", Path.home() / "Library/Caches/ms-playwright")
)
MAC_SHELLS = sorted(MAC_CACHE.glob("chromium_headless_shell-*/*/chrome-headless-shell"))
BROWSER = LINUX_BROWSER or (
    str(MAC_SHELLS[-1]) if sys.platform == "darwin" and MAC_SHELLS else None
)


@pytest.mark.skipif(BROWSER is None, reason="a browser measures the pressed key's position")
@pytest.mark.parametrize("skin", ["mac", "gnome"])
def test_setup_key_highlights_in_place_and_playback_tint_stays_under_text(
    tmp_path: Path, skin: str
) -> None:
    page = tmp_path / "key.html"
    page.write_text(
        f"<!doctype html><html data-skin='{skin}'><head>"
        f'<link rel="stylesheet" href="{(WEB_ROOT / "app.css").as_uri()}">'
        "</head><body><main style='margin:100px;width:260px'>"
        "<div class='press'><div class='press-k'><span class='keycap'>Fn</span></div></div>"
        "<p class='lit-in'>Words being played<span class='lit' aria-hidden='true'>"
        "<i style='width:50px;height:20px'></i></span></p></main><pre></pre>"
        """<script>
const key = document.querySelector('.keycap');
const read = () => {
  const r = key.getBoundingClientRect();
  const css = getComputedStyle(key);
  return {x:r.x,y:r.y,width:r.width,height:r.height,
    position:css.position,background:css.backgroundColor};
};
const before = read();
key.classList.add('lit');
setTimeout(() => {
  const pressed = read();
  const tint = document.querySelector('.lit-in > .lit');
  const marker = tint.querySelector('i');
  const playback = {position:getComputedStyle(tint).position,
    behind:getComputedStyle(tint).zIndex,marker:getComputedStyle(marker).position};
  key.classList.remove('lit');
  setTimeout(() => document.querySelector('pre').textContent =
    JSON.stringify({before,pressed,released:read(),playback}), 160);
}, 160);
</script></body></html>""",
        encoding="utf-8",
    )
    completed = subprocess.run(
        [
            str(BROWSER),
            "--headless",
            "--no-sandbox",
            "--disable-gpu",
            "--disable-background-networking",
            "--no-first-run",
            f"--user-data-dir={tmp_path / 'browser'}",
            "--virtual-time-budget=1000",
            "--dump-dom",
            page.as_uri(),
        ],
        capture_output=True,
        text=True,
        check=True,
        timeout=40,
    )
    output = re.search(r"<pre>(.*?)</pre>", completed.stdout, re.DOTALL)
    assert output and output.group(1), completed.stdout[:1500]
    seen = json.loads(html.unescape(output.group(1)))
    before, pressed = seen["before"], seen["pressed"]
    assert before["x"] >= 100 and before["y"] >= 100, seen
    assert pressed["x"] == before["x"], seen
    assert abs(pressed["y"] - before["y"]) <= 3.1, seen
    assert pressed["width"] == before["width"] and pressed["height"] == before["height"], seen
    assert pressed["position"] == before["position"], seen
    assert pressed["background"] != before["background"], seen
    assert seen["released"] == before, seen
    assert seen["playback"] == {"position": "absolute", "behind": "-1", "marker": "absolute"}
