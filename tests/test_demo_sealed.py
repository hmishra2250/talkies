"""The invented Talkies (scripts/demo/serve.py) never opens this computer's microphone, nor speaks
through its speakers."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# In a process of its own: ``quiet`` takes things out of the modules for good. PyAV's own way in is
# replaced before that, so that a gap in the seal is found here and still opens nothing.
ASKS = """
import sys
from pathlib import Path
sys.path[:0] = [sys.argv[2]]
import serve
serve.apart(Path(sys.argv[1]))
import av
opened = []
av.open = lambda *args, **kwargs: opened.append((args, kwargs))
from talkies import capture, first_run, macos_pasteboard, mic, mic_meter
from talkies.audio import AudioError
from talkies.config import AudioConfig
serve.quiet()

def refused(ask):
    try:
        ask()
    except AudioError as exc:
        return str(exc) == "The demo has no microphone"
    return False

assert refused(lambda: capture.DeviceSource("default", sample_rate=16000, channels=1))
assert refused(lambda: mic.start(Path("/nowhere"), "default", sample_rate=16000))
assert refused(lambda: mic_meter.open_microphone("default", AudioConfig(recorder="pyav")))
meter = mic_meter.MicMeter(lambda device: first_run.open_microphone(device, AudioConfig()))
import time
for _ in range(40):
    level = meter.read("default")
    time.sleep(0.05)
meter.stop()
assert level["state"] == "listening", level
assert not opened, opened

# Nor does it speak: what would read aloud is asked for by name, and is the silent one.
from talkies import mac_voice, readback
heard = []
for voice in (
    readback.make_voice(lambda *what: heard.append(what)),
    mac_voice.MacVoice(lambda *what: heard.append(what)),
    readback.SpeechDispatcher(lambda *what: heard.append(what)),
):
    assert type(voice) is serve.SilentVoice, voice
assert mac_voice.run_voice(None, None) is None
voice.say(1, "Hello Priya", "", 2.0)
for _ in range(40):
    if heard and heard[-1][0] == "done":
        break
    time.sleep(0.05)
assert [what[0] for what in heard] == ["word", "word", "done"], heard
try:
    macos_pasteboard.mark()
except RuntimeError as exc:
    assert "clipboard" in str(exc)
else:
    raise AssertionError("the demo looks at the clipboard")

# Nor is a model somebody runs here asked: with --model, the made-up one writes up a meeting too.
from talkies import writeup
from talkies.llm import local
asked = []
writeup._fetch_json = lambda *what, **more: asked.append(what)
serve.time.sleep = lambda _seconds: None
serve.made_up_model()
model = local.LocalProvider(writeup.LocalModel("Ollama", "http://127.0.0.1:11434/v1", "m"))
wrote = model.complete("", "them: So, I have the numbers from the last two weeks.", timeout=1)
assert "Decisions" in wrote and not asked, (wrote, asked)
print("sealed")
"""


def test_the_demo_opens_no_microphone_and_says_nothing(tmp_path: Path) -> None:
    done = subprocess.run(
        [sys.executable, "-c", ASKS, str(tmp_path), str(ROOT / "scripts" / "demo")],
        capture_output=True,
        text=True,
        timeout=50,
        check=False,
        env={**os.environ, "HOME": str(tmp_path), "PYTHONPATH": str(ROOT / "src")},
    )
    assert done.stdout.strip() == "sealed", done.stderr[-2000:]
