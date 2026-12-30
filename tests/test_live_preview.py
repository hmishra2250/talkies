"""Provisional meeting captions cannot change or race final transcription."""

import threading
import wave
from types import SimpleNamespace

import numpy as np
import pytest

from talkies.live import PREVIEW_POLL_SECONDS, PREVIEW_WINDOW_SECONDS, LiveTranscript

RATE = 16000


@pytest.fixture
def recording(tmp_path):
    path = tmp_path / "meeting.wav"
    with wave.open(str(path), "wb") as handle:
        handle.setparams((1, 2, RATE, 0, "NONE", "not compressed"))
    return path


def append(path, seconds, *, quiet=False):
    samples = np.arange(round(seconds * RATE))
    audio = np.zeros(len(samples)) if quiet else np.sin(samples * 0.08) * 4000
    with path.open("ab") as handle:
        handle.write(audio.astype("<i2").tobytes())


@pytest.fixture
def clock(monkeypatch):
    now = [0.0]
    monkeypatch.setattr("talkies.live.time", SimpleNamespace(monotonic=lambda: now[0]))
    return now


def test_preview_arrives_before_final_and_never_enters_final_accessors(recording, clock):
    calls = []

    def final(audio):
        calls.append(len(audio))
        return [(0.0, len(audio) / RATE, "Final wording.")]

    live = LiveTranscript(
        recording, final, preview=lambda audio: [(0.0, len(audio) / RATE, "draft words")]
    )
    live.display_segments()
    append(recording, 0.5)
    live.step()
    assert not live.preview_segments()
    append(recording, 0.5)
    clock[0] = 1.0
    live.step()
    assert [s.text for s in live.preview_segments()] == ["draft words"]
    assert live.display_segments() == ([], live.preview_segments())
    assert live.segments() == [] and live.text == "" and calls == []
    assert live.pending_seconds() == 1.0  # preview consumed no audio
    assert [s.text for s in live.finish()] == ["Final wording."]
    assert calls == [RATE]
    assert live.preview_segments() == []


def test_preview_replaces_hypotheses_without_accumulating_or_repeating_audio(recording, clock):
    calls = []

    def preview(audio):
        calls.append(len(audio))
        return [(0.0, len(audio) / RATE, f"draft {len(calls)}")]

    live = LiveTranscript(recording, lambda _audio: [], preview=preview)
    live.display_segments()
    append(recording, 1)
    live.step()
    clock[0] = 0.5
    append(recording, 1)
    live.step()
    assert len(calls) == 1  # rapid polling does not mean rapid inference
    clock[0] = 1.3
    live.step()
    assert [s.text for s in live.preview_segments()] == ["draft 2"]
    clock[0] = 10
    live.step()
    assert len(calls) == 2  # no new samples


def test_final_chunks_have_priority_and_replace_drafts_atomically(recording, clock):
    preview_calls = []
    final_calls = []

    def preview(audio):
        preview_calls.append(len(audio))
        return [(0, len(audio) / RATE, "provisional")]

    def final(audio):
        final_calls.append(len(audio))
        return [(0, len(audio) / RATE, "final")]

    live = LiveTranscript(recording, final, preview=preview, chunk_seconds=4)
    live.display_segments()
    append(recording, 1)
    live.step()
    append(recording, 4)
    clock[0] = 5
    live.step()
    done, draft = live.display_segments()
    assert final_calls and all(segment.text == "final" for segment in done)
    assert draft == [] and len(preview_calls) == 1


def test_previews_are_optional_and_silence_never_calls_model(recording, clock):
    def forbidden(_audio):
        raise AssertionError("No inference needed")

    disabled = LiveTranscript(recording, forbidden)
    append(recording, 1)
    disabled.step()
    assert disabled.preview_status()["enabled"] is False

    quiet = recording.with_name("quiet.wav")
    quiet.write_bytes(recording.read_bytes()[:44])
    append(quiet, 2, quiet=True)
    live = LiveTranscript(quiet, forbidden, preview=forbidden)
    live.display_segments()
    live.step()
    assert live.healthy and live.preview_segments() == []
    assert live.preview_status()["failures"] == 0


def test_preview_failures_do_not_poison_or_log_final_transcript(recording, clock, caplog):
    def broken(_audio):
        raise RuntimeError("private provisional words")

    live = LiveTranscript(recording, lambda _audio: [(0, 1, "final")], preview=broken)
    live.display_segments()
    append(recording, 1)
    live.step()
    assert live.healthy and live.preview_status()["failures"] == 1
    assert "private provisional words" not in caplog.text
    assert [s.text for s in live.finish()] == ["final"]


def test_slow_previews_back_off_and_yield_before_next_final_chunk(recording, clock):
    calls = []

    def slow(audio):
        calls.append(len(audio))
        clock[0] += 2
        return [(0, len(audio) / RATE, "words")]

    live = LiveTranscript(recording, lambda _audio: [], preview=slow)
    live.display_segments()
    append(recording, 1)
    live.step()
    assert live.preview_status()["interval_seconds"] == 4.0
    append(recording, 1)
    clock[0] = 3.9
    live.step()
    assert len(calls) == 1
    clock[0] = 4.1
    live.display_segments()
    live.step()
    assert len(calls) == 2
    append(recording, 8.5)  # 10.5 s pending, too close to the 12 s final for a 2 s preview
    clock[0] = 20
    live.display_segments()
    live.step()
    assert len(calls) == 2


def test_preview_context_is_bounded_and_timed_from_recording(recording, clock):
    durations = []

    def preview(audio):
        durations.append(len(audio) / RATE)
        return [(0.0, len(audio) / RATE, "recent words")]

    live = LiveTranscript(recording, lambda _audio: [], preview=preview, chunk_seconds=30)
    live.display_segments()
    append(recording, 20)
    live.step()
    assert durations == [PREVIEW_WINDOW_SECONDS]
    segment = live.preview_segments()[0]
    assert segment.start == 20 - PREVIEW_WINDOW_SECONDS and segment.end == 20


def test_stopping_waits_for_inflight_preview_and_suppresses_its_output(recording):
    entered = threading.Event()
    release = threading.Event()
    finished = threading.Event()
    final_called = threading.Event()
    in_model = threading.Lock()

    def preview(_audio):
        assert in_model.acquire(blocking=False)
        try:
            entered.set()
            assert release.wait(3)
            return [(0, 1, "discard on stop")]
        finally:
            in_model.release()

    def final(_audio):
        assert in_model.acquire(blocking=False)
        try:
            final_called.set()
            return [(0, 1, "final")]
        finally:
            in_model.release()

    live = LiveTranscript(recording, final, preview=preview)
    live.display_segments()
    append(recording, 1)
    worker = threading.Thread(target=live.step)
    worker.start()
    assert entered.wait(2)

    def stop():
        live.finish()
        finished.set()

    stopper = threading.Thread(target=stop)
    stopper.start()
    assert live._stop.wait(2)
    assert not final_called.is_set()
    release.set()
    stopper.join(3)
    worker.join(3)
    assert finished.is_set() and live.healthy
    assert live.preview_segments() == []
    assert [segment.text for segment in live.segments()] == ["final"]


def test_cancel_clears_drafts_and_prevents_later_preview_requests(recording, clock):
    calls = []

    def preview(_audio):
        calls.append(True)
        return [(0, 1, "draft")]

    live = LiveTranscript(recording, lambda _audio: [], preview=preview)
    live.display_segments()
    append(recording, 1)
    live.step()
    assert live.preview_segments()
    live.cancel()
    append(recording, 1)
    clock[0] = 5
    live.step()
    assert live.preview_segments() == [] and len(calls) == 1


def test_preview_requires_a_polling_display_lease(recording, clock):
    calls = []

    def preview(_audio):
        calls.append(True)
        return [(0, 1, "draft")]

    live = LiveTranscript(recording, lambda _audio: [], preview=preview)
    append(recording, 1)
    live.step()
    assert calls == []  # opening a meeting or an MCP reader does not spend preview compute
    assert live.preview_status()["display_active"] is False
    live.display_segments()
    live.step()
    assert len(calls) == 1
    append(recording, 1)
    clock[0] = 6
    live.step()
    assert len(calls) == 1 and live.preview_segments() == []
    live.display_segments()
    live.step()
    assert len(calls) == 2


def test_final_failure_does_not_leave_a_provisional_transcript(recording, clock):
    def broken(_audio):
        raise RuntimeError("final failed")

    live = LiveTranscript(recording, broken, preview=lambda _audio: [(0, 1, "provisional only")])
    live.display_segments()
    append(recording, 1)
    live.step()
    assert live.preview_segments()
    assert live.finish() == []
    assert not live.healthy and live.preview_segments() == [] and live.text == ""


def test_meeting_final_chunks_are_independent_of_poll_and_stop_timing(recording, clock):
    import hashlib

    # A changing signal makes even small shifts in cut time observable.
    signal = np.random.default_rng(1).integers(-10000, 10000, 29 * RATE, dtype=np.int16)
    header = recording.read_bytes()

    def decode(step, display):
        boundaries = []

        def final(samples):
            boundaries.append((len(samples), hashlib.sha256(samples.tobytes()).digest()))
            return [(0, len(samples) / RATE, "final")]

        recording.write_bytes(header)
        live = LiveTranscript(recording, final, preview=lambda _: [(0, 1, "draft")])
        for i in range(0, len(signal), step):
            if display:
                live.display_segments()
            with recording.open("ab") as f:
                f.write(signal[i : i + step].tobytes())
            if i + step < len(signal):
                live.step()
        live.finish()
        assert sum(size for size, _ in boundaries) == len(signal)
        return boundaries

    assert decode(8000, True) == decode(30111, False) == decode(len(signal), True)


def test_uninterrupted_speech_gets_updates_without_waiting_for_sentence_end(recording, clock):
    finished = []
    emitted = []

    def preview(audio):
        emitted.append((clock[0], len(audio)))
        clock[0] += 0.12
        return [(0, len(audio) / RATE, "unfinished phrase without punctuation")]

    live = LiveTranscript(recording, lambda _: finished.append(True) or [], preview=preview)
    displayed = []
    for _ in range(round(8 / PREVIEW_POLL_SECONDS)):
        append(recording, PREVIEW_POLL_SECONDS)
        clock[0] += PREVIEW_POLL_SECONDS
        live.display_segments()
        live.step()
        draft = live.preview_segments()
        if draft:
            displayed.append((clock[0], draft[-1].end))

    assert not finished and live.text == "" and live.pending_seconds() == 8
    assert displayed[0][0] < 1.0
    assert len(emitted) >= 9
    assert max(b[0] - a[0] for a, b in zip(emitted, emitted[1:], strict=False)) <= 1.2
    assert 8 - displayed[-1][1] < 1
    assert all(s.text == "unfinished phrase without punctuation" for s in live.preview_segments())


def test_fast_final_chunk_cannot_inherit_slow_preview_cooldown_forever(recording, clock):
    calls = []

    def preview(audio):
        calls.append(clock[0])
        clock[0] += 1
        return [(0, len(audio) / RATE, "draft")]

    live = LiveTranscript(recording, lambda _: [(0, 1, "final")], preview=preview)
    live.display_segments()
    append(recording, 1)
    live.step()
    append(recording, 12)
    clock[0] = 12
    live.display_segments()
    live.step()
    assert live.segments() and live.preview_segments() == []
    append(recording, 1)
    clock[0] = 13
    live.display_segments()
    live.step()
    assert len(calls) == 2 and live.preview_segments()


def test_meeting_refreshes_spoken_tail_when_final_replaces_a_longer_draft(recording, clock):
    calls = []

    def preview(audio):
        calls.append(len(audio))
        return [(0, len(audio) / RATE, "pending")]

    live = LiveTranscript(
        recording, lambda x: [(0, len(x) / RATE, "committed")], meeting=True, preview=preview
    )
    live.display_segments()
    append(recording, 9)
    append(recording, 1, quiet=True)
    append(recording, 1.7)
    live.step()
    assert calls == [round(11.7 * RATE)]
    # Just 300 ms of new audio pushes a final chunk across its threshold. The
    # old draft included ~2 seconds AFTER the break which must stay visible.
    clock[0] = 1.0
    append(recording, 0.3)
    live.step()
    final, draft = live.display_segments()
    assert [s.text for s in final] == ["committed"]
    assert [s.text for s in draft] == ["pending"]
    assert draft[0].start == pytest.approx(final[0].end)
    assert draft[0].end == pytest.approx(12)
    assert calls[1] == round(live.pending_seconds() * RATE)
    clock[0] = 2.0
    live.step()
    assert len(calls) == 2
    live.finish()
    assert len(calls) == 2
