"""A call can pause between words just beyond the usual live chunk deadline."""

import numpy as np
import pytest
from test_live import RATE, append, silence, tone, wav_header

from talkies.live import LiveTranscript


def _listener(tmp_path, channels=1, **kwargs):
    path = tmp_path / "meeting.wav"
    path.write_bytes(wav_header(channels))
    heard = []

    def final(audio):
        heard.append(audio.copy())
        return [(0, len(audio) / RATE, "Final.")]

    return LiveTranscript(path, final, meeting=True, **kwargs), heard


def test_wait_for_a_real_break_and_keep_showing_the_full_draft(tmp_path):
    drafts = []

    def preview(audio):
        drafts.append(len(audio))
        return [(0, len(audio) / RATE, "Still speaking")]

    live, heard = _listener(tmp_path, preview=preview)
    live.display_segments()
    append(live.path, tone(13))
    live.step()
    assert not heard
    assert drafts == [13 * RATE]
    assert live.preview_segments()[0].start == 0
    append(live.path, np.concatenate((tone(1), silence(0.7), tone(0.3))))
    live.step()
    assert len(heard) == 1
    assert 14.1 < len(heard[0]) / RATE < 14.6
    assert not live.preview_segments()
    live.finish()
    assert sum(map(len, heard)) == 15 * RATE


@pytest.mark.parametrize("track", ["same", "opposite", "background"])
def test_quiet_on_both_tracks_beats_a_short_dip_or_phase_cancellation(tmp_path, track):
    live, _ = _listener(tmp_path, channels=2)
    signal = tone(12)
    signal[8 * RATE : 8 * RATE + RATE // 10] = 0
    signal[10 * RATE : 11 * RATE] = 0
    rng = np.random.default_rng(42)
    other = {
        "same": signal,
        "opposite": -signal,
        "background": rng.normal(0, 0.03, len(signal)),
    }[track]
    append(live.path, signal, other)
    live.step()
    assert 1.1 < live.pending_seconds() < 1.9


def test_no_pause_has_a_hard_deadline_and_never_splits_a_short_final_tail(tmp_path):
    live, heard = _listener(tmp_path, max_chunk_seconds=14)
    append(live.path, tone(13))
    live.step()
    assert not heard
    append(live.path, tone(1))
    live.step()
    assert len(heard) == 1
    assert 13 <= len(heard[0]) / RATE <= 14
    append(live.path, tone(12))
    live.finish()
    assert len(heard) == 2
    assert sum(map(len, heard)) == 26 * RATE


def test_pause_and_stop_flush_before_the_deadline(tmp_path):
    live, heard = _listener(tmp_path)
    append(live.path, tone(13))
    live.end_part(13)
    append(live.path, tone(2))
    live.step()
    assert [len(x) for x in heard] == [13 * RATE]
    live.finish()
    assert [len(x) for x in heard] == [13 * RATE, 2 * RATE]


def test_audio_time_alone_controls_meeting_cuts(tmp_path):
    samples = tone(46)
    samples[int(13.2 * RATE) : int(13.8 * RATE)] = 0
    samples[26 * RATE : 27 * RATE] = 0

    def decode(step, visible):
        live, heard = _listener(tmp_path, preview=(lambda audio: []) if visible else None)
        for i in range(0, len(samples), step):
            append(live.path, samples[i : i + step])
            if i + step < len(samples):
                live.step()
        live.finish()
        assert np.array_equal(np.concatenate(heard), (samples * 32767).astype("<i2") / 32768)
        return list(map(len, heard))

    assert decode(4000, True) == decode(31234, False) == decode(len(samples), True)
