"""The microphone helper itself (native/mic.swift), and the call's (native/systap.swift), built
here and fed a generated input through the code a device's sound goes through. No microphone is
opened and nothing the Mac plays is captured.

The generated samples count up, 1 to 32767 and again: a lost one, a doubled one and one written
as silence (0) each show. ``--pace`` runs an input's clock faster than real time."""

import re
import subprocess
import sys
import time
from pathlib import Path

import numpy as np
import pytest

from talkies import mic, systap

pytestmark = pytest.mark.skipif(
    sys.platform != "darwin" or not systap._developer_tools(), reason="builds Swift on a Mac"
)


@pytest.fixture(scope="session")
def built(tmp_path_factory):
    folder = tmp_path_factory.mktemp("helpers")

    def build(name: str, source: bytes) -> Path:
        path = folder / name
        if not path.exists():
            swift = path.with_suffix(".swift")
            swift.write_bytes(source)
            subprocess.run(systap.compile_command("swiftc", swift, path), check=True, timeout=600)
        return path

    return build


class Read:
    """What a helper wrote until it ended. The reader stalls ``stall[1]`` s once it has read
    ``stall[0]`` s of audio, and begins ``late`` s after the helper."""

    def __init__(self, command: list, *, stall=(1e9, 0.0), late=0.0, stop_after=None) -> None:
        process = subprocess.Popen(
            [str(part) for part in command], stdout=subprocess.PIPE, stderr=subprocess.PIPE
        )
        time.sleep(late)
        data, stalled, self.stopped = bytearray(), False, None
        while chunk := process.stdout.read1(65536):
            data += chunk
            if not stalled and len(data) >= stall[0] * 32000:
                stalled = True
                time.sleep(stall[1])
            if stop_after is not None and not self.stopped and len(data) >= stop_after * 32000:
                self.stopped = time.monotonic()
                process.terminate()
        self.said = process.stderr.read().decode()
        self.code = process.wait()
        self.samples = np.frombuffer(bytes(data), dtype="<i2").astype(int)
        self.heard = mic.Heard()
        for line in self.said.splitlines():
            if line.startswith("talkies-mic: "):
                self.heard.take(line)

    def counts_up(self) -> bool:
        """Every sample that isn't silence is the one after the one before."""

        steps = np.diff(self.samples[self.samples != 0])
        return bool(((steps == 1) | (steps == -32766)).all())

    @property
    def silent(self) -> np.ndarray:
        return np.flatnonzero(self.samples == 0)


@pytest.fixture
def record(built):
    helper = built("talkies-mic", mic._source())

    def run(*options, **reader) -> Read:
        # At 16 kHz nothing is resampled, so what is written is what was generated.
        return Read([helper, "--test", "count", "--rate", 16000, *options], **reader)

    return run


def test_every_sample_is_written(record) -> None:
    heard = record("--seconds", 3, "--frames", 160)
    assert np.array_equal(heard.samples, np.arange(48000) % 32767 + 1)
    assert heard.heard.lost_seconds == 0 and heard.code == 0


def test_a_reader_that_stalls_costs_nothing(record) -> None:
    heard = record("--seconds", 7, late=1.0, stall=(1.0, 4.0))  # the pipe itself holds 2 s
    assert np.array_equal(heard.samples, np.arange(7 * 16000) % 32767 + 1)
    assert heard.heard.lost_seconds == 0


def test_what_the_ring_cannot_hold_is_counted_and_its_place_kept(record) -> None:
    heard = record("--seconds", 300, "--pace", 40, stall=(20, 4.0))
    assert len(heard.samples) == 300 * 16000
    lost = len(heard.silent)
    assert lost > 0 and heard.heard.lost_seconds == pytest.approx(lost / 16000, abs=0.001)
    # What came after the loss is where it would have been.
    kept = heard.samples != 0
    assert np.array_equal(heard.samples[kept], (np.arange(300 * 16000) % 32767 + 1)[kept])


def test_a_stop_writes_all_that_was_captured(record) -> None:
    heard = record(stop_after=1.0, stall=(1.0, 0.8))
    assert len(heard.samples) >= 1.5 * 16000  # what came while the reader was away, too
    assert np.array_equal(heard.samples, np.arange(len(heard.samples)) % 32767 + 1)
    assert f"done written={len(heard.samples)} " in heard.said


def test_samples_the_device_skips_are_counted_and_written_as_silence(record) -> None:
    heard = record("--seconds", 3, "--skip", "1:480")
    assert len(heard.samples) == 48000 and len(heard.silent) == 480
    assert np.ptp(heard.silent) == 479  # in one piece, where they were missing
    assert heard.heard.lost_seconds == pytest.approx(0.03)


def test_a_device_that_stops_and_goes_on_keeps_time(record) -> None:
    heard = record("--seconds", 3, "--pause", "1:1.5")
    assert len(heard.samples) == 72000 and len(heard.silent) == 24000 and heard.counts_up()
    # Nothing came, so nothing was lost: it is told apart from sound that was.
    assert heard.heard.lost_seconds == 0 and heard.heard.gap_seconds == pytest.approx(1.5)


def test_an_unplugged_device_ends_after_its_last_sample(record) -> None:
    heard = record("--unplug", 1)
    assert heard.heard.ended == "unplugged" and heard.code == 0
    assert np.array_equal(heard.samples, np.arange(len(heard.samples)) % 32767 + 1)


def test_the_first_sound_is_told_apart_from_the_first_sample(record) -> None:
    heard = record("--seconds", 2, "--opening", 1)
    assert heard.heard.sound - heard.heard.began == pytest.approx(1.0, abs=0.04)


@pytest.mark.parametrize(("rate", "frames"), [(48000, 512), (44100, 471), (24000, 240), (8000, 64)])
def test_the_length_is_exact_at_any_rate(built, rate: int, frames: int) -> None:
    helper = built("talkies-mic", mic._source())
    heard = Read(
        [helper, "--test", "tone", "--rate", rate, "--frames", frames, "--channels", 2]
        + ["--seconds", 60, "--pace", 10]
    )
    assert abs(len(heard.samples) - 60 * 16000) <= 1 and heard.heard.lost_seconds == 0
    # A sample lost or doubled anywhere would shift the tone's phase from there on.
    n = np.arange(len(heard.samples))
    turn = 2 * np.pi * 440 / 16000 * n

    def phase(second: int) -> float:
        part = slice(second * 16000, (second + 1) * 16000)
        x = heard.samples[part]
        return np.arctan2((x * np.cos(turn[part])).sum(), (x * np.sin(turn[part])).sum())

    assert phase(58) == pytest.approx(phase(1), abs=0.01)  # a sample is 0.17


def test_a_device_that_changes_its_rate_keeps_time(built) -> None:
    helper = built("talkies-mic", mic._source())
    # Two seconds at 48 kHz, half a second of nothing, then 192,000 more samples at 24 kHz.
    heard = Read(
        [helper, "--test", "tone", "--seconds", 6, "--frames", 480, "--pace", 4]
        + ["--switch", "2:24000:0.5"]
    )
    assert len(heard.samples) == pytest.approx((2 + 0.5 + 8) * 16000, abs=2)
    assert heard.heard.gap_seconds == pytest.approx(0.5, abs=0.001)


def test_the_same_device_at_another_rate_goes_on_without_a_break(built) -> None:
    helper = built("talkies-mic", mic._source())
    heard = Read(
        [helper, "--test", "tone", "--seconds", 6, "--frames", 480, "--pace", 4]
        + ["--switch", "2:16000:0"]
    )
    assert len(heard.samples) == pytest.approx((2 + 12) * 16000, abs=2)
    assert heard.heard.gap_seconds == 0 and heard.heard.lost_seconds == 0


def test_a_microphone_that_is_not_there_is_an_error(built) -> None:
    helper = built("talkies-mic", mic._source())
    heard = Read([helper, "--device", "No Such Microphone"])
    assert heard.code == 2 and heard.heard.error == "the microphone isn't connected"


def test_the_calls_helper_is_not_held_up_by_its_reader(built) -> None:
    helper = built("talkies-systap", systap._source())
    # Longer than the pipe holds, before the reader begins and again in the middle.
    heard = Read([helper, "--test", 7], late=3.0, stall=(2.5, 3.0))
    assert np.array_equal(heard.samples, np.arange(7 * 16000) % 32767 + 1)
    assert systap._STARTED.match(heard.said.splitlines()[0])


def test_the_calls_helper_writes_what_it_has_before_it_stops(built) -> None:
    helper = built("talkies-systap", systap._source())
    heard = Read([helper, "--test", 60], late=3.0, stop_after=0.1)
    # What it captured, by its own count: how long it took to launch isn't its loss.
    captured = int(re.search(r"done written=(\d+)", heard.said)[1])
    assert len(heard.samples) == captured
    assert np.array_equal(heard.samples, np.arange(captured) % 32767 + 1)
    # And that is all the time from its start until it was stopped, but for a block or two.
    began = int(re.search(r"started host_ns=(\d+)", heard.said)[1]) / 1e9
    assert captured / 16000 == pytest.approx(heard.stopped - began, abs=0.1)


def test_nothing_is_opened_until_the_user_has_said_yes(record) -> None:
    heard = record("--seconds", 0.5, "--permission", "asked")
    said = [line.split()[1] for line in heard.said.splitlines()]
    assert said[:3] == ["asking", "opening", "started"]
    assert len(heard.samples) == 8000 and heard.heard.refusal is None


@pytest.mark.parametrize("answer", ["denied", "restricted", "asked-denied"])
def test_a_microphone_talkies_may_not_use_is_never_opened(record, answer: str) -> None:
    heard = record("--seconds", 0.5, "--permission", answer)
    assert heard.code == 3 and len(heard.samples) == 0
    assert "opening" not in heard.said and "Privacy & Security" in heard.heard.refusal


@pytest.mark.parametrize("name", ["talkies-mic", "talkies-systap"])
def test_a_helper_whose_talkies_is_gone_ends_without_crashing(built, name: str) -> None:
    source, test = {
        "talkies-mic": (mic._source(), ["--test", "tone", "--seconds", "30"]),
        "talkies-systap": (systap._source(), ["--test", "30"]),
    }[name]
    process = subprocess.Popen(
        [str(built(name, source)), *test], stdout=subprocess.PIPE, stderr=subprocess.PIPE
    )
    process.stdout.read(3200)
    process.stderr.close()  # what it says next finds nobody, and that is no reason to abort
    process.stdout.close()
    try:
        assert process.wait(20) == 0
    finally:
        process.kill()
