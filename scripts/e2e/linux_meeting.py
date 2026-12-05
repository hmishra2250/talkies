"""Run by scripts/e2e-linux-meetings.sh inside a Linux container with PulseAudio."""

import time
import wave
from pathlib import Path

import numpy as np

from talkies import meetings
from talkies.audio import AudioRecorder, default_monitor_source
from talkies.config import AudioConfig
from talkies.meetings import MeetingWatcher, current_meeting

users = meetings.microphone_users()
print("microphone users:", [(u.app_id, u.titles) for u in users])
signal = current_meeting(users)
assert signal is not None and signal.app == "Zoom", signal
print("detected:", signal.app)
watcher = MeetingWatcher(start_after=1, end_after=1)
watcher.poll()
time.sleep(1.1)
event = watcher.poll()
assert event is not None and event.kind == "started", event
print("watcher: started", event.signal.app)

monitor = default_monitor_source()
print("monitor source:", monitor)
assert monitor == "speakers.monitor"
recorder = AudioRecorder(AudioConfig())
out = Path("/tmp/meeting.wav")
recorder.start(out, include_system_audio=True)
time.sleep(1.5)
during = [u.app_id for u in meetings.microphone_users()]
print("microphone users while Talkies records:", during)
assert "ffmpeg" not in during, "Talkies' own ffmpeg counted as a call"
time.sleep(2.0)
path = recorder.stop()
with wave.open(str(path)) as w:
    channels, rate, frames = w.getnchannels(), w.getframerate(), w.getnframes()
    data = np.frombuffer(w.readframes(frames), dtype=np.int16).reshape(-1, channels)
print(f"recording: {channels} ch, {rate} Hz, {frames / rate:.2f} s")
assert channels == 2 and rate == 16000 and frames / rate > 0.5


def peak(x):
    spectrum = np.abs(np.fft.rfft(x.astype(float)))
    return np.fft.rfftfreq(len(x), 1 / rate)[spectrum.argmax()]


left, right = peak(data[:, 0]), peak(data[:, 1])
print(f"left (You) peaks at {left:.0f} Hz, right (Them) at {right:.0f} Hz")
assert abs(left - 440) < 5 and abs(right - 880) < 5
print("LINUX E2E OK")
