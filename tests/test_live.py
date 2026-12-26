import struct
from pathlib import Path

import numpy as np
import pytest

from talkies.live import (
    ECHO_SECONDS,
    HOLE_PAD_SECONDS,
    LiveTranscript,
    LiveWords,
    Segment,
    drop_echoes,
    format_segments,
    heard_spans,
    read_tail,
    speaker_label,
    speech_holes,
    split_segment,
    wav_data_offset,
    with_neighbours,
)

RATE = 16000


def wav_header(channels: int, *, with_list: bool = True) -> bytes:
    # Like ffmpeg while recording: placeholder sizes and a LIST chunk before "data".
    fmt = struct.pack("<HHIIHH", 1, channels, RATE, RATE * 2 * channels, 2 * channels, 16)
    header = b"RIFF" + struct.pack("<I", 0xFFFFFFFF) + b"WAVE"
    header += b"fmt " + struct.pack("<I", len(fmt)) + fmt
    if with_list:
        info = b"INFOISFT\x0e\x00\x00\x00Lavf61.7.100\x00\x00"
        header += b"LIST" + struct.pack("<I", len(info)) + info
    return header + b"data" + struct.pack("<I", 0xFFFFFFFF)


def tone(seconds: float, level: float = 0.3) -> np.ndarray:
    t = np.arange(int(seconds * RATE)) / RATE
    return (np.sin(2 * np.pi * 220 * t) * level).astype(np.float32)


def silence(seconds: float) -> np.ndarray:
    return np.zeros(int(seconds * RATE), dtype=np.float32)


def append(path: Path, left: np.ndarray, right: np.ndarray | None = None) -> None:
    frames = left[:, None] if right is None else np.stack((left, right), axis=1)
    with path.open("ab") as handle:
        handle.write((frames * 32767).astype("<i2").tobytes())


class Recorder:
    """A fake transcriber: one segment per chunk, covering its loud part."""

    def __init__(self) -> None:
        self.lengths: list[float] = []

    def __call__(self, mono: np.ndarray) -> list[tuple[float, float, str]]:
        self.lengths.append(len(mono) / RATE)
        loud = np.flatnonzero(np.abs(mono) > 0.05)
        if not len(loud):
            return []
        return [(loud[0] / RATE, loud[-1] / RATE, f"chunk {len(self.lengths)}")]


def test_wav_header_with_list_chunk_and_placeholder_sizes() -> None:
    header = wav_header(2)
    assert wav_data_offset(header) == (len(header), 2, RATE)
    assert wav_data_offset(header[:20]) is None
    assert wav_data_offset(b"not a wav file") is None


def test_chunks_are_cut_in_a_pause_and_the_tail_is_finished(tmp_path) -> None:
    path = tmp_path / "meeting.wav"
    path.write_bytes(wav_header(1))
    fake = Recorder()
    live = LiveTranscript(path, fake, chunk_seconds=10, max_chunk_seconds=20)
    append(path, np.concatenate((tone(8), silence(1), tone(3))))  # 12 s, a pause at 8-9 s
    live.step()
    assert len(fake.lengths) == 1
    assert 8.0 <= fake.lengths[0] <= 9.0  # cut inside the pause, not mid-word
    assert 3.0 <= live.pending_seconds() <= 4.0
    append(path, tone(2))
    segments = live.finish()
    assert [segment.text for segment in segments] == ["chunk 1", "chunk 2"]
    second = segments[1]
    assert 8.0 <= second.start <= 9.5  # timed from the start of the recording
    assert live.pending_seconds() == 0


def test_silent_audio_is_not_transcribed(tmp_path) -> None:
    path = tmp_path / "note.wav"
    path.write_bytes(wav_header(1, with_list=False))
    fake = Recorder()
    live = LiveTranscript(path, fake, chunk_seconds=5)
    append(path, silence(6))
    live.step()
    assert live.finish() == [] and fake.lengths == []


def test_a_quiet_short_reply_on_one_side_is_transcribed(tmp_path) -> None:
    path = tmp_path / "meeting.wav"
    path.write_bytes(wav_header(2))
    heard: list[float] = []

    def transcribe(mono: np.ndarray) -> list[tuple[float, float, str]]:
        heard.append(len(mono) / RATE)
        return [(0.0, len(mono) / RATE, "yes")]

    live = LiveTranscript(path, transcribe, chunk_seconds=10)
    # Half a second peaking at 4% on the call's side of a 10 s chunk: averaged over both
    # channels and the whole chunk it is below the silence threshold.
    append(path, silence(10), np.concatenate((silence(5), tone(0.5, level=0.04), silence(4.5))))
    assert [segment.text for segment in live.finish()] == ["yes"] and heard == [10.0]


def test_a_failing_last_chunk_hands_over_to_the_whole_file(tmp_path) -> None:
    path = tmp_path / "meeting.wav"
    path.write_bytes(wav_header(1))
    calls: list[int] = []

    def transcribe(mono: np.ndarray) -> list[tuple[float, float, str]]:
        calls.append(len(calls))
        if len(calls) > 1:
            raise RuntimeError("model fell over")
        return [(0.0, 1.0, "first")]

    live = LiveTranscript(path, transcribe, chunk_seconds=4)
    append(path, np.concatenate((tone(3), silence(1), tone(1))))
    live.step()
    append(path, tone(2))
    live.finish()  # does not raise
    assert not live.healthy and "fell over" in live.error


def test_stereo_meetings_label_you_and_them(tmp_path) -> None:
    path = tmp_path / "meeting.wav"
    path.write_bytes(wav_header(2))
    fake = Recorder()
    live = LiveTranscript(path, fake, chunk_seconds=4)
    # Microphone (left) speaks, then a pause, then the speakers (right) answer.
    append(path, tone(3), tone(3, level=0.02))
    append(path, silence(1), silence(1))
    live.step()
    append(path, tone(3, level=0.02), tone(3))
    segments = live.finish()
    assert [segment.speaker for segment in segments] == ["you", "them"]


def test_since_seconds_keeps_only_recent_segments(tmp_path) -> None:
    live = LiveTranscript(tmp_path / "x.wav", Recorder())
    live._segments = [Segment(0, 5, "a"), Segment(60, 65, "b"), Segment(120, 125, "c")]
    assert [s.text for s in live.segments(since_seconds=70)] == ["b", "c"]
    assert len(live.segments()) == 3


def test_format_segments_merges_a_speakers_consecutive_lines() -> None:
    text = format_segments(
        [
            Segment(0, 2, "Hi.", "you"),
            Segment(2, 4, "How are you?", "you"),
            Segment(65, 70, "Good, thanks.", "them"),
            {"start": 3700, "end": 3702, "text": "Bye.", "speaker": None},
        ]
    )
    assert text.splitlines() == [
        "[00:00] You: Hi. How are you?",
        "[01:05] Them: Good, thanks.",
        "[1:01:40] Bye.",
    ]


def test_a_failing_transcriber_stops_live_transcription_quietly(tmp_path) -> None:
    path = tmp_path / "meeting.wav"
    path.write_bytes(wav_header(1))

    def broken(_mono):
        raise RuntimeError("model fell over")

    live = LiveTranscript(path, broken, chunk_seconds=1, poll_seconds=0.01)
    append(path, tone(2))
    live.start()
    live._thread.join(timeout=5)
    assert not live.healthy and "fell over" in live.error
    assert live.finish() == []  # the daemon then transcribes the whole file instead


def test_a_long_pause_or_a_long_line_starts_a_new_line() -> None:
    text = format_segments(
        [
            Segment(0, 2, "First thought.", "you"),
            Segment(40, 42, "After a long pause.", "you"),
            *[Segment(50 + i, 51 + i, "word " * 40, "you") for i in range(4)],
        ]
    )
    lines = text.splitlines()
    assert lines[0] == "[00:00] You: First thought."
    assert lines[1].startswith("[00:40] You: After a long pause.")
    assert len(lines) >= 3  # a monologue still gets a timestamp now and then


def test_voices_on_the_call_are_named_or_numbered() -> None:
    voices = {"them-1": {"name": "Priya"}, "them-2": {"name": None}}
    assert speaker_label({"speaker": "them", "voice": "them-1"}, voices) == "Priya"
    assert speaker_label({"speaker": "them", "voice": "them-2"}, voices) == "Speaker 2"
    assert speaker_label({"speaker": "you"}, voices) == "You"
    # One voice on the call, not named: still "Them".
    assert speaker_label({"speaker": "them", "voice": "them-1"}, {"them-1": {}}) == "Them"
    assert speaker_label({"speaker": "them", "voice": "them-1"}, None) == "Them"
    text = format_segments(
        [
            {"start": 0, "end": 2, "text": "Hi.", "speaker": "them", "voice": "them-1"},
            {"start": 2, "end": 4, "text": "Hello.", "speaker": "them", "voice": "them-2"},
            {"start": 4, "end": 6, "text": "Agreed.", "speaker": "them", "voice": "them-2"},
            {"start": 6, "end": 8, "text": "Good.", "speaker": "you"},
        ],
        voices,
    )
    assert text.splitlines() == [
        "[00:00] Priya: Hi.",
        "[00:02] Speaker 2: Hello. Agreed.",
        "[00:06] You: Good.",
    ]


def test_a_line_where_the_speaker_changes_is_split_there() -> None:
    text = "so we agreed on Friday right yes Friday works for the whole team"
    words = text.split(" ")
    segment = {
        "start": 0.0,
        "end": 13.0,
        "text": " ".join(words),
        "words": [float(i) for i in range(13)],
    }
    labels = ["a"] * 6 + ["b", None] + ["b"] * 5
    pieces = split_segment(segment, labels)
    assert [(p["text"], label) for p, label in pieces] == [
        ("so we agreed on Friday right", "a"),
        ("yes Friday works for the whole team", "b"),  # "Friday", unheard, goes with its own
    ]
    assert [(p["start"], p["end"], p["words"][0]) for p, _ in pieces] == [
        (0.0, 6.0, 0.0),
        (6.0, 13.0, 6.0),
    ]


def test_a_word_or_two_from_someone_else_does_not_split_a_line() -> None:
    words = ["I", "think", "we", "should", "ship", "it", "this", "week", "if", "QA", "agrees"]
    segment = {
        "start": 2.0,
        "end": 9.0,
        "text": " ".join(words),
        "words": [2 + i * 0.6 for i in range(11)],
    }
    labels = ["a"] * 5 + ["b", "b"] + ["a"] * 4  # two words: bleed, not a turn
    assert split_segment(segment, labels) == [(segment, "a")]
    # Without word times (or with times that don't match the words): whole, most heard label.
    bare = {"start": 0.0, "end": 3.0, "text": "one two three"}
    assert split_segment(bare, ["b", "a", "b"]) == [(bare, "b")]
    assert split_segment({**bare, "words": [0.0, 1.0]}, ["a", "a", "a"])[0][1] == "a"


def test_meeting_words_keep_their_times_and_split_between_you_and_them(tmp_path) -> None:
    path = tmp_path / "meeting.wav"
    path.write_bytes(wav_header(2))
    # 6 s of the microphone, then 6 s of the call, heard as one sentence with word times.
    append(path, tone(6), tone(6, level=0.02))
    append(path, tone(6, level=0.02), tone(6))
    text = " ".join(f"w{i}" for i in range(12))

    def transcribe(mono):
        return [(0.0, 12.0, text, [float(i) for i in range(12)])]

    live = LiveTranscript(path, transcribe, chunk_seconds=30)
    segments = live.finish()
    assert [(s.speaker, s.text.split()[0], s.start, s.end) for s in segments] == [
        ("you", "w0", 0.0, 6.0),
        ("them", "w6", 6.0, 12.0),
    ]
    assert segments[1].words == tuple(float(i) for i in range(6, 12))
    assert segments[1].as_dict()["words"] == [6.0, 7.0, 8.0, 9.0, 10.0, 11.0]
    assert "words" not in Segment(0, 1, "x").as_dict()


def test_a_clear_short_reply_stands_and_an_unclear_word_goes_with_its_line(tmp_path) -> None:
    text = "we should ship today yes but check the review first"
    times = [float(i) for i in range(10)]
    live = LiveTranscript(tmp_path / "meeting.wav", lambda _: [(0, 10, text, times)])
    mic = tone(10)
    remote = tone(10, level=0.02)
    mic[4 * RATE : 5 * RATE] *= 0.05
    remote[4 * RATE : 5 * RATE] *= 15
    remote[5 * RATE : 6 * RATE] *= 15
    segments = live._mixed(np.stack((mic, remote), axis=1), 20)
    assert [(s.text, s.speaker) for s in segments] == [
        ("we should ship today", "you"),
        ("yes", "them"),
        ("but check the review first", "you"),  # "but", said over them, isn't a line of its own
    ]
    assert [s.start for s in segments] == [20, 24, 25]
    assert [s.end for s in segments] == [24, 25, 30]


def test_one_quiet_word_does_not_make_three_lines_of_a_sentence() -> None:
    text = "some of it depends on the release and we'll try to push those emails"
    words = [i * 0.35 for i in range(14)]
    segment = {"start": 0.0, "end": 4.9, "text": text, "words": words}
    labels = ["mic"] * 9 + [None] + ["mic"] * 4  # "try", too quiet to say whose it is
    assert split_segment(segment, labels, smooth=False) == [(segment, "mic")]
    # A stretch of it is another matter: both sides at once stays nobody's.
    long = [i * 1.0 for i in range(14)]
    labels = ["you"] * 4 + [None] * 6 + ["them"] * 4
    pieces = split_segment({**segment, "end": 14.0, "words": long}, labels, smooth=False)
    assert [label for _, label in pieces] == ["you", None, "them"]


def test_a_short_line_nobody_is_named_for_goes_to_the_nearest() -> None:
    def line(start, end, text, speaker=None):
        return Segment(start, end, text, speaker)

    before = line(0, 4, "and then we", "them")
    found = [
        line(4.2, 4.5, "like"),
        line(8.0, 9.0, "I would ask them first", "you"),
        line(9.1, 9.4, "know."),
        line(20.0, 21.0, "hm"),  # nobody near
        line(30.0, 34.0, "both of us talking at the same time here"),  # long: it stays open
        line(34.1, 36.0, "sorry go on", "them"),
    ]
    assert [s.speaker for s in with_neighbours(found, before)] == [
        "them", "you", "you", None, None, "them",
    ]  # fmt: skip
    assert with_neighbours([line(0, 1, "yes")]) == [line(0, 1, "yes")]


def test_only_the_microphone_is_said_until_the_call_is_heard_again(tmp_path) -> None:
    path = tmp_path / "meeting.wav"
    path.write_bytes(wav_header(2))
    live = LiveTranscript(path, Recorder(), chunk_seconds=60)
    append(path, tone(1), tone(1, level=0.2))
    append(path, tone(14), silence(14))
    live.step()
    assert live.remote_silent() and live.remote_silent_seconds() == pytest.approx(14, abs=0.1)
    append(path, silence(3), silence(3))  # a pause in the talk: still only the microphone
    live.step()
    assert live.remote_silent() and live.remote_silent_seconds() == pytest.approx(17, abs=0.1)
    append(path, silence(1), tone(1, level=0.2))
    live.step()
    assert not live.remote_silent() and live.remote_silent_seconds() == 0


def test_speaker_rejects_subthreshold_noise_and_constant_offset(tmp_path) -> None:
    live = LiveTranscript(tmp_path / "meeting.wav", Recorder())
    weak = np.stack((tone(1, level=0.001), silence(1)), axis=1)
    assert live._speaker(weak, 0, 1) is None
    offset = np.stack((np.full(RATE, 0.2), tone(1, level=0.04)), axis=1)
    assert live._speaker(offset, 0, 1) == "them"


def test_speaker_rejects_a_line_containing_both_sides_without_word_times(tmp_path) -> None:
    live = LiveTranscript(tmp_path / "meeting.wav", lambda _: [(0, 4, "two speakers")])
    left = np.concatenate((tone(2), tone(2, level=0.01)))
    right = np.concatenate((tone(2, level=0.01), tone(2, level=0.15)))
    assert live._mixed(np.stack((left, right), axis=1), 0)[0].speaker is None


def test_a_brief_loud_mic_noise_does_not_relabel_a_remote_sentence(tmp_path) -> None:
    live = LiveTranscript(tmp_path / "meeting.wav", Recorder())
    mic = tone(2, level=0.002)
    mic[: RATE // 10] = tone(0.1, level=0.9)
    remote = tone(2, level=0.04)
    assert live._speaker(np.stack((mic, remote), axis=1), 0, 2) == "them"


def test_word_source_ignores_the_pause_before_the_next_word(tmp_path) -> None:
    live = LiveTranscript(tmp_path / "meeting.wav", lambda _: [(0, 5, "yes agreed", [0.0, 4.0])])
    left = np.concatenate((tone(1, level=0.01), tone(4)))
    right = np.concatenate((tone(1, level=0.1), tone(4, level=0.01)))
    pieces = live._mixed(np.stack((left, right), axis=1), 0)
    assert [(s.text, s.speaker) for s in pieces] == [("yes", "them"), ("agreed", "you")]


@pytest.mark.parametrize("by_channel", [False, True])
def test_lost_remote_track_preserves_mic_source_in_finals_and_previews(
    tmp_path, by_channel
) -> None:
    path = tmp_path / "meeting.wav"
    path.write_bytes(wav_header(2))

    def transcribe(mono):
        if by_channel and np.abs(mono).max() < 0.25:
            return [(0, 2, "earlier remote", [0, 1])]
        return [(14, 15, "still heard", [14, 14.5])]

    def preview(mono):
        end = len(mono) / RATE
        return [(end - 1, end, "still heard")]

    live = LiveTranscript(
        path, transcribe, preview=preview, by_channel=by_channel, chunk_seconds=30
    )
    append(path, tone(2), tone(2, level=0.2))
    live.step()
    assert not live.remote_silent()
    append(path, tone(13), silence(13))
    live.display_segments()
    live.step()
    assert live.remote_silent()
    assert [(s.speaker, s.text) for s in live.preview_segments()] == [("mic", "still heard")]
    final = live.finish()
    assert final[-1].speaker == "mic"
    if by_channel:
        assert final[0].speaker == "them"  # a later outage never relabels earlier audio


def test_remote_zero_detection_is_incremental_and_recovers(tmp_path) -> None:
    path = tmp_path / "meeting.wav"
    path.write_bytes(wav_header(2))
    live = LiveTranscript(path, Recorder(), chunk_seconds=40)
    append(path, tone(13), silence(13))
    live.step()
    assert not live.remote_silent()  # never heard a remote signal
    append(path, tone(1), tone(1, level=0.2))
    live.step()
    for seconds in (5, 6):
        append(path, tone(seconds), silence(seconds))
        live.step()
        assert not live.remote_silent()
    append(path, tone(2), silence(2))
    live.step()
    assert live.remote_silent()
    assert live._source_label("you", 26) == "mic"
    append(path, tone(1), tone(1, level=0.2))
    live.step()
    assert not live.remote_silent()
    assert live._source_label("you", 27.5) == "you"
    assert live._source_label("you", 26) == "mic"


def test_people_in_the_room_are_labelled_apart_from_the_call() -> None:
    one = {"room-1": {"name": None}, "them-1": {"name": None}}
    assert speaker_label({"speaker": "you", "voice": "room-1"}, one) == "In the room"
    two = {**one, "room-2": {"name": "Sam"}}
    assert speaker_label({"speaker": "you", "voice": "room-1"}, two) == "Room 1"
    assert speaker_label({"speaker": "you", "voice": "room-2"}, two) == "Sam"
    assert speaker_label({"speaker": "you"}, two) == "You"
    assert speaker_label({"speaker": "them", "voice": "them-1"}, two) == "Them"


# ---- words as you speak -----------------------------------------------------------------------


class Words:
    """A fake transcriber for the words so far: says how much audio it got, can be held."""

    def __init__(self, *, hold: bool = False) -> None:
        import threading

        self.lengths: list[float] = []
        self.started = threading.Event()
        self.release = threading.Event()
        if not hold:
            self.release.set()

    def __call__(self, mono: np.ndarray) -> list[tuple[float, float, str]]:
        self.lengths.append(len(mono) / RATE)
        self.started.set()
        assert self.release.wait(5)
        return [(0.0, len(mono) / RATE, f"words {len(self.lengths)}")]


def dictation(tmp_path: Path, seconds: float = 2.0) -> Path:
    path = tmp_path / "dictation.wav"
    path.write_bytes(wav_header(1))
    append(path, tone(seconds))
    return path


def test_the_words_so_far_are_the_audio_so_far_or_its_last_twenty_seconds(tmp_path) -> None:
    path = dictation(tmp_path, 3.0)
    samples, written = read_tail(path, 20.0)
    assert written == 3.0 and len(samples) == 3 * RATE
    append(path, tone(25.0))
    samples, written = read_tail(path, 20.0)
    assert written == 28.0 and len(samples) == 20 * RATE
    assert read_tail(tmp_path / "missing.wav", 20.0) is None
    shown: list[str] = []
    words = Words()
    live = LiveWords(path, words, shown.append, window=20.0)
    assert live.tick() and shown == ["words 1"] and words.lengths == [20.0]


def test_a_partial_is_skipped_while_the_last_is_still_busy(tmp_path) -> None:
    import threading

    path = dictation(tmp_path)
    shown: list[str] = []
    words = Words(hold=True)
    live = LiveWords(path, words, shown.append)
    first = threading.Thread(target=live.tick)
    first.start()
    assert words.started.wait(5)
    append(path, tone(1.0))
    assert live.tick() is False and live.skipped == 1  # busy: skipped, not queued
    words.release.set()
    first.join(5)
    assert shown == ["words 1"] and len(words.lengths) == 1
    assert live.tick() and shown == ["words 1", "words 2"]  # the next one runs


def test_nothing_new_silence_or_a_cold_model_runs_no_partial(tmp_path) -> None:
    path = dictation(tmp_path)
    shown: list[str] = []
    words = Words()
    live = LiveWords(path, words, shown.append)
    assert live.tick()
    assert live.tick() is False  # no new audio since
    quiet = tmp_path / "quiet.wav"
    quiet.write_bytes(wav_header(1))
    append(quiet, silence(2.0))
    assert LiveWords(quiet, words, shown.append).tick() is False
    cold = LiveWords(path, words, shown.append, ready=lambda: False)
    assert cold.tick() is False  # it never loads the model itself
    assert words.lengths == [2.0] and shown == ["words 1"]


def test_partials_stop_before_the_final_and_none_is_shown_after_it(tmp_path) -> None:
    import threading

    path = dictation(tmp_path)
    shown: list[str] = []
    words = Words(hold=True)
    live = LiveWords(path, words, shown.append)
    under_way = threading.Thread(target=live.tick)
    under_way.start()
    assert words.started.wait(5)
    live.stop()  # the key is let go while a partial transcribes
    joined = threading.Event()
    joiner = threading.Thread(target=lambda: (live.join(), joined.set()))
    joiner.start()
    assert not joined.wait(0.1)  # the final waits for the partial under way...
    words.release.set()
    assert joined.wait(5)  # ...and only for it
    under_way.join(5)
    append(path, tone(1.0))
    assert live.tick() is False  # none starts after the stop
    assert shown == []  # and the one under way is never shown over the final text
    assert len(words.lengths) == 1


def test_a_key_let_go_while_the_audio_is_read_starts_no_partial(tmp_path, monkeypatch) -> None:
    import talkies.live as live_module

    path = dictation(tmp_path)
    shown: list[str] = []
    words = Words()
    live = LiveWords(path, words, shown.append)
    real_read_tail = live_module.read_tail

    def let_go_while_reading(*args):
        tail = real_read_tail(*args)
        live.stop()  # the key is let go after the check, while the audio is read
        return tail

    monkeypatch.setattr(live_module, "read_tail", let_go_while_reading)
    assert live.tick() is False
    assert words.lengths == [] and shown == []  # the final transcription has the model at once


def test_partials_run_on_their_own_thread_until_stopped(tmp_path) -> None:
    import time

    path = dictation(tmp_path)
    shown: list[str] = []
    live = LiveWords(path, Words(), shown.append, interval=0.01)
    live.start()
    deadline = time.time() + 5
    while not shown and time.time() < deadline:
        append(path, tone(0.1))
        time.sleep(0.02)
    live.join()
    count = len(shown)
    append(path, tone(1.0))
    time.sleep(0.05)
    assert count >= 1 and len(shown) == count


def test_a_failing_partial_stops_the_words_and_logs_no_text(tmp_path, caplog) -> None:
    path = dictation(tmp_path)

    def broken(_mono: np.ndarray) -> list:
        raise RuntimeError("model gone")

    live = LiveWords(path, broken, lambda _text: None)
    with caplog.at_level("DEBUG", logger="talkies.live"):
        assert live.tick() is False
    assert live.failed
    shown: list[str] = []
    said = LiveWords(path, lambda _mono: [(0.0, 1.0, "my secret words")], shown.append)
    with caplog.at_level("DEBUG", logger="talkies.live"):
        assert said.tick()
    assert shown == ["my secret words"]
    assert "secret" not in caplog.text


# ---- stretches of speech left without words ----------------------------------------------------


def test_heard_spans_last_a_word_at_most_a_second() -> None:
    results = [
        (0.0, 6.0, "one two three", [0.0, 0.4, 2.0]),  # "three" ends at 3.0, not at 6.0
        (7.0, 8.0, "no times"),
    ]
    assert heard_spans(results) == [(0.0, 0.4), (0.4, 1.4), (2.0, 3.0), (7.0, 8.0)]


def test_speech_holes_are_the_speech_no_word_covers() -> None:
    heard = [(0.0, 1.0), (1.0, 2.0), (5.0, 6.0)]
    assert speech_holes([(0.5, 8.0)], heard) == [(2.0, 5.0), (6.0, 8.0)]
    assert speech_holes([(0.5, 8.0)], heard, min_seconds=2.5) == [(2.0, 5.0)]
    assert speech_holes([(2.2, 2.9)], heard) == []  # a short pause is not a hole
    assert speech_holes([(0.0, 2.0)], heard) == []


class Careful:
    """A fake careful transcriber: what it hears, timed from the start of what it is given."""

    def __init__(self, *replies) -> None:
        self.replies = list(replies)
        self.heard: list[float] = []

    def __call__(self, mono):
        self.heard.append(round(len(mono) / RATE, 2))
        return self.replies.pop(0) if self.replies else []


def fill_meeting(tmp_path, first, careful, speech=None):
    """A 12 s stereo meeting, transcribed in one chunk by ``first`` and filled by ``careful``."""

    path = tmp_path / "meeting.wav"
    path.write_bytes(wav_header(2))
    append(path, tone(12), tone(12, level=0.02))  # all of it said on the microphone side
    detected: list[float] = []

    def detector(mono, rate):
        detected.append(round(len(mono) / rate, 2))
        return [(0.0, len(mono) / rate)] if speech is None else speech

    live = LiveTranscript(
        path, lambda mono: first, chunk_seconds=30, fill_holes=careful, speech=detector
    )
    return live, live.finish(), detected


def test_a_sentence_left_out_is_transcribed_again_and_goes_in_its_place(tmp_path) -> None:
    first = [
        (0.0, 3.0, "We should ship it", [0.0, 0.5, 1.0, 1.5]),
        (9.0, 12.0, "Then we can go", [9.0, 9.5, 10.0, 10.5]),
    ]
    # Heard from 2.2 s (the hole, 2.5 to 9 s, with its padding): the word before the hole
    # again, a sentence, and the word after it a little early, as two transcriptions time it.
    careful = Careful(
        [
            (0.0, 6.0, "it on Monday after the review.", [0.1, 0.6, 1.0, 1.6, 2.5, 3.0]),
            (6.3, 6.6, "Then", [6.4]),
        ]
    )
    live, segments, detected = fill_meeting(tmp_path, first, careful)
    assert detected == [6.5]  # the voice detector only listened where there were no words
    assert careful.heard == [round(6.5 + 2 * HOLE_PAD_SECONDS, 2)]
    assert [s.text for s in segments] == [
        "We should ship it",
        "on Monday after the review.",
        "Then we can go",
    ]
    assert segments[1].words == pytest.approx((2.8, 3.2, 3.8, 4.7, 5.2))
    assert segments[1].speaker == "you" and live.holes == 1


def test_nothing_is_transcribed_again_without_speech_in_the_gap(tmp_path) -> None:
    first = [(0.0, 3.0, "Ship it", [0.0, 0.5]), (9.0, 12.0, "Then go", [9.0, 9.5])]
    careful = Careful()
    _live, segments, _detected = fill_meeting(tmp_path, first, careful, speech=[])
    assert careful.heard == [] and [s.text for s in segments] == ["Ship it", "Then go"]


def test_a_laugh_or_words_outside_the_hole_are_not_added(tmp_path) -> None:
    first = [(0.0, 3.0, "Ship it", [0.0, 0.5]), (9.0, 12.0, "Then go", [9.0, 9.5])]
    careful = Careful([(0.0, 3.0, "Ha ha ha.", [1.0, 1.4, 1.8])])
    _live, segments, _detected = fill_meeting(tmp_path, first, careful)
    assert [s.text for s in segments] == ["Ship it", "Then go"]
    # Without word times a segment goes in only when its middle is inside the hole.
    for reply, kept in (((0.0, 6.0, "Right in the middle."), True), ((0.0, 0.4, "it"), False)):
        _live, segments, _detected = fill_meeting(tmp_path, first, Careful([reply]))
        assert ("Right in the middle." in [s.text for s in segments]) is kept


def test_words_found_inside_a_line_go_between_its_words(tmp_path) -> None:
    # Parakeet skipped from "before" at 0 s to "after" at 9 s within one line.
    first = [(0.0, 12.0, "We said before after", [0.0, 0.3, 0.6, 9.0])]
    careful = Careful([(0.0, 8.0, "the middle part", [3.0, 3.5, 4.0])])  # heard from 1.3 s
    _live, segments, _detected = fill_meeting(tmp_path, first, careful)
    assert " ".join(s.text for s in segments) == "We said before the middle part after"
    times = [(0.0, 0.3, 0.6), (4.3, 4.8, 5.3), (9.0,)]
    assert [s.words for s in segments] == [pytest.approx(line) for line in times]
    assert segments[0].end <= segments[1].start and segments[-1].end == 12.0
    # Words found before a line's first word go before it, though the line starts earlier.
    first = [(0.0, 12.0, "after", [9.0])]
    careful = Careful([(0.0, 9.3, "the middle part", [3.0, 3.5, 4.0])])
    _live, segments, _detected = fill_meeting(tmp_path, first, careful)
    assert " ".join(s.text for s in segments) == "the middle part after"


def test_a_word_said_twice_is_kept_twice_when_the_first_was_left_out(tmp_path) -> None:
    # "Go, go" half a second apart: the first pass heard only the second "go", at 6 s.
    first = [(0.0, 3.0, "We should", [0.0, 0.5]), (6.0, 12.0, "go now", [6.0, 6.5])]
    # Heard from 1.2 s: the hole (1.5 to 6 s), and the second "go" again in the padding.
    careful = Careful([(0.0, 5.0, "should leave, go, go", [0.0, 1.8, 4.4, 4.8])])
    _live, segments, _detected = fill_meeting(tmp_path, first, careful)
    assert [s.text for s in segments] == ["We should", "leave, go,", "go now"]


def test_a_failing_careful_pass_keeps_what_was_heard(tmp_path, caplog) -> None:
    first = [(0.0, 3.0, "Ship it", [0.0, 0.5])]

    def careful(mono):
        raise RuntimeError("beam fell over")

    live, segments, _detected = fill_meeting(tmp_path, first, careful)
    assert [s.text for s in segments] == ["Ship it"] and live.healthy
    assert "without words again" in caplog.text


# ---- each side of a meeting by itself ---------------------------------------------------------


class BySide:
    """A fake transcriber that tells the sides apart by how loud they are: what it hears at
    ``level`` (0.3 the microphone, 0.2 the call) becomes that side's words."""

    def __init__(self) -> None:
        self.heard: list[tuple[float, float]] = []  # (peak, seconds) of each call

    def __call__(self, mono: np.ndarray) -> list[tuple[float, float, str, list[float]]]:
        peak = round(float(np.abs(mono).max()), 1)
        self.heard.append((peak, round(len(mono) / RATE, 2)))
        loud = np.flatnonzero(np.abs(mono) > 0.15)
        if not len(loud):
            return []
        start, end = loud[0] / RATE, loud[-1] / RATE
        text = {0.3: "I think we should", 0.2: "Sorry go ahead"}.get(peak, "noise")
        return [(start, end, text, [start + 0.3 * i for i in range(len(text.split()))])]


def side_by_side(tmp_path, left, right, *, speech=None, **kwargs):
    path = tmp_path / "meeting.wav"
    path.write_bytes(wav_header(2))
    append(path, left, right)
    fake = BySide()
    detector = speech or (lambda mono, rate: [(0.0, len(mono) / rate)])
    kwargs.setdefault("chunk_seconds", 30)
    live = LiveTranscript(path, fake, speech=detector, by_channel=True, **kwargs)
    return live.finish(), fake


def test_a_meeting_has_each_side_transcribed_by_itself(tmp_path) -> None:
    # The user starts at 1 s; someone on the call talks over them from 2 s.
    left = np.concatenate((silence(1), tone(3), silence(2)))
    right = np.concatenate((silence(2), tone(3, level=0.2), silence(1)))
    segments, fake = side_by_side(tmp_path, left, right)
    assert fake.heard == [(0.3, 6.0), (0.2, 6.0)]  # each side whole, neither under the other
    assert [(s.speaker, s.text) for s in segments] == [
        ("you", "I think we should"),
        ("them", "Sorry go ahead"),
    ]
    assert segments[0].start == pytest.approx(1.0, abs=0.01)
    assert segments[1].words[0] == pytest.approx(2.0, abs=0.01)


def test_a_side_heard_only_through_the_other_is_not_transcribed(tmp_path) -> None:
    # The call, and the microphone hearing it from the laptop's speakers at a tenth.
    right = np.concatenate((tone(3, level=0.2), silence(1)))
    segments, fake = side_by_side(tmp_path, right * 0.1, right)
    assert [peak for peak, _seconds in fake.heard] == [0.2]
    assert [(s.speaker, s.text) for s in segments] == [("them", "Sorry go ahead")]


def test_a_side_is_transcribed_even_where_the_voice_detector_hears_no_speech(tmp_path) -> None:
    def detector(mono, rate):  # it hears nothing on the call side: a whisper, say
        return [(0.0, len(mono) / rate)] if np.abs(mono).max() > 0.25 else []

    segments, fake = side_by_side(
        tmp_path, tone(4), np.concatenate((silence(2), tone(2, level=0.2))), speech=detector
    )
    assert sorted(peak for peak, _seconds in fake.heard) == [0.2, 0.3]
    assert sorted(s.speaker for s in segments) == ["them", "you"]


def test_the_whole_file_transcribed_again_is_split_by_the_transcriber(tmp_path) -> None:
    asked: list[float] = []

    def detector(mono, rate):
        asked.append(len(mono) / rate)
        return [(0.0, len(mono) / rate)]

    # One piece longer than a chunk can be: the transcriber finds the speech in it itself.
    segments, fake = side_by_side(
        tmp_path, tone(12), silence(12), speech=detector, chunk_seconds=4, max_chunk_seconds=4
    )
    assert asked == [] and [peak for peak, _seconds in fake.heard] == [0.3]
    assert [s.speaker for s in segments] == ["you"]


def test_a_mono_recording_is_transcribed_mixed_as_before(tmp_path) -> None:
    path = tmp_path / "note.wav"
    path.write_bytes(wav_header(1))
    append(path, tone(3))
    fake = BySide()
    live = LiveTranscript(path, fake, chunk_seconds=30, by_channel=True)
    segments = live.finish()
    assert len(fake.heard) == 1 and [(s.speaker, s.text) for s in segments] == [
        (None, "I think we should")
    ]


def test_each_side_has_its_holes_filled_by_itself(tmp_path) -> None:
    path = tmp_path / "meeting.wav"
    path.write_bytes(wav_header(2))
    append(path, tone(12), silence(12))
    careful = Careful([(0.0, 6.0, "on Monday after the review", [0.3, 0.8, 1.3, 1.8, 2.3])])
    first = [(0.0, 2.0, "Ship it", [0.0, 0.5]), (9.0, 12.0, "Then go", [9.0, 9.5])]
    live = LiveTranscript(
        path,
        lambda mono: first,
        chunk_seconds=30,
        fill_holes=careful,
        speech=lambda mono, rate: [(0.0, len(mono) / rate)],
        by_channel=True,
    )
    segments = live.finish()
    # Two holes on the microphone side; the silent call side is not transcribed at all.
    assert careful.heard == [8.1, 1.8] and live.holes == 2
    assert [(s.speaker, s.text) for s in segments] == [
        ("you", "Ship it"),
        ("you", "on Monday after the review"),
        ("you", "Then go"),
    ]


def echo_audio(you_level: float, them_level: float) -> np.ndarray:
    waveform = np.random.default_rng(2026).normal(size=4 * RATE).astype(np.float32)
    return np.stack((waveform * you_level, waveform * them_level), axis=1)


def test_simultaneous_matching_words_from_independent_voices_survive() -> None:
    rng = np.random.default_rng(29)
    audio = rng.normal(size=(RATE, 2)).astype(np.float32) * [0.3, 0.02]
    you = [(0.0, 1.0, "yes", [0.1])]
    them = [(0.0, 1.0, "yes", [0.2])]
    assert drop_echoes(you, them, audio, RATE) == (you, them)


def test_delayed_attenuated_echo_is_removed_on_either_channel() -> None:
    rng = np.random.default_rng(31)
    original = rng.normal(0, 0.1, 2 * RATE).astype(np.float32)
    delay = int(0.225 * RATE)
    echo = np.concatenate((np.zeros(delay), original[:-delay])) * -0.1
    you = [(0.0, 1.8, "yes", [0.1])]
    them = [(0.225, 2.0, "yes", [0.325])]
    audio = np.stack((original, echo), axis=1)
    assert drop_echoes(you, them, audio, RATE) == (you, [])
    assert drop_echoes(them, you, audio[:, ::-1], RATE) == ([], you)


def test_silence_and_constant_offsets_cannot_establish_echo() -> None:
    you = [(0.0, 1.0, "yes")]
    them = [(0.0, 1.0, "yes")]
    for levels in ([0, 0], [0.3, 0.02], [0.3, 0]):
        audio = np.ones((RATE, 2), dtype=np.float32) * levels
        assert drop_echoes(you, them, audio, RATE) == (you, them)


def test_delays_outside_echo_bound_and_distorted_audio_are_preserved() -> None:
    rng = np.random.default_rng(32)
    original = rng.normal(0, 0.1, 2 * RATE).astype(np.float32)
    delay = int(0.5 * RATE)
    you = [(0.0, 2.0, "yes")]
    them = [(0.0, 2.0, "yes")]
    delayed = np.concatenate((np.zeros(delay), original[:-delay])) * 0.1
    clipped = np.sign(original) * 0.01
    for other in (delayed, clipped):
        assert drop_echoes(you, them, np.stack((original, other), axis=1), RATE) == (you, them)


def test_words_heard_on_both_sides_are_kept_once_on_the_louder_side() -> None:
    you = [(0.0, 3.0, "So we ship it Monday", [0.0, 0.5, 1.0, 1.5, 2.0])]
    echo = [(0.4, 2.5, "we ship it", [0.6, 1.1, 1.6])]
    # The user is louder: the call side's copy goes.
    assert drop_echoes(you, echo, echo_audio(0.3, 0.05), RATE) == (you, [])
    # The call is louder: the microphone keeps only what the call didn't say.
    kept_you, kept_them = drop_echoes(you, echo, echo_audio(0.05, 0.3), RATE)
    assert kept_them == echo
    assert kept_you == [(0.0, 3.0, "So Monday", [0.0, 2.0])]


def test_a_line_mostly_heard_on_the_louder_side_goes_whole() -> None:
    them = [(0.0, 3.0, "about seventeen pounds or so", [0.0, 0.5, 1.0, 1.5, 2.0])]
    # The microphone heard it too, and made "17" of one word: still the call's line.
    bleed = [(0.0, 3.0, "about 17 pounds or so", [0.1, 0.6, 1.1, 1.6, 2.1])]
    assert drop_echoes(bleed, them, echo_audio(0.02, 0.3), RATE) == ([], them)
    # Without word times the same, by the lines' words alone.
    untimed = [(0.0, 3.0, "about 17 pounds or so")]
    assert drop_echoes(untimed, them, echo_audio(0.02, 0.3), RATE) == ([], them)
    # A line without word times and only partly the other's stays whole: its words can't be
    # told apart.
    partly = [(0.0, 3.0, "yes about pounds I agree completely")]
    assert drop_echoes(partly, them, echo_audio(0.02, 0.3), RATE)[0] == partly


def test_the_same_words_said_apart_or_different_words_together_stay() -> None:
    you = [(0.0, 3.0, "we ship it", [0.0, 0.5, 1.0])]
    later = [(0.5, 4.0, "we ship it", [0.0 + 2 * ECHO_SECONDS, 2.6, 3.0])]
    assert drop_echoes(you, later, echo_audio(0.3, 0.05), RATE) == (you, later)
    other = [(0.0, 3.0, "sorry go ahead", [0.1, 0.6, 1.1])]
    assert drop_echoes(you, other, echo_audio(0.3, 0.2), RATE) == (you, other)
    apart = [(3.5, 4.0, "we ship it")]  # not said at the same time
    assert drop_echoes(you, apart, echo_audio(0.3, 0.05), RATE) == (you, apart)


def test_an_echo_takes_one_word_said_again_not_every_one_near_it() -> None:
    # The user says "go" three times; the call, louder, says one "go" the microphone hears.
    you = [(0.0, 3.0, "go, go, we go", [1.0, 1.4, 1.8, 2.2])]
    them = [(1.0, 2.0, "go", [1.5])]
    kept_you, kept_them = drop_echoes(you, them, echo_audio(0.05, 0.3), RATE)
    assert kept_them == them and [r[2] for r in kept_you] == ["go, we go"]


def _said(start: float, end: float, speaker: str, text: str, voice: str | None = None) -> dict:
    return {"start": start, "end": end, "speaker": speaker, "text": text, "voice": voice}


COPIED = [
    _said(10, 14, "them", "Where are we on the launch?", "them-1"),
    _said(15, 20, "you", "Docs are done."),
    _said(400, 405, "them", "Legal still has the pricing page.", "them-2"),
    _said(406, 409, "them", "I'll chase them today.", "them-2"),
    _said(560, 566, "you", "Thursday, then."),
]
COPIED_VOICES = {"them-1": {"name": "Priya"}, "them-2": {"name": "Sam"}}


def test_the_live_panel_copies_the_meeting_so_far_with_names() -> None:
    from talkies.live import copy_text

    assert copy_text(COPIED, COPIED_VOICES) == (
        "[00:10] Priya: Where are we on the launch?\n"
        "[00:15] You: Docs are done.\n"
        "[06:40] Sam: Legal still has the pricing page. I'll chase them today.\n"
        "[09:20] You: Thursday, then."
    )


def test_the_last_five_minutes_count_back_from_the_newest_line() -> None:
    from talkies.live import copy_text, within_last

    # The newest line ends at 566 s: the last 5 minutes are the lines ending at 266 s or later.
    assert copy_text(COPIED, COPIED_VOICES, minutes=5) == (
        "[06:40] Sam: Legal still has the pricing page. I'll chase them today.\n"
        "[09:20] You: Thursday, then."
    )
    assert copy_text(COPIED, COPIED_VOICES, minutes=0.1) == "[09:20] You: Thursday, then."
    assert copy_text(COPIED, COPIED_VOICES, minutes=60) == copy_text(COPIED, COPIED_VOICES)
    assert copy_text([], COPIED_VOICES, minutes=5) == ""
    assert within_last([], 5) == []
    # The same lines an assistant is handed as the last 5 minutes (companion.build_context).
    from talkies.companion import build_context

    context = build_context(COPIED, started_at=None, minutes=5, voices=COPIED_VOICES)
    assert context.segments == 3


def test_one_line_is_copied_as_the_window_shows_it() -> None:
    from talkies.live import copy_text

    # Sam's two segments are one line in the window, from 400 s to 409 s.
    assert copy_text(COPIED, COPIED_VOICES, span=(400, 409)) == (
        "Sam: Legal still has the pricing page. I'll chase them today."
    )
    assert copy_text(COPIED, COPIED_VOICES, span=(15, 20)) == "You: Docs are done."
    # Words said over it on the other channel are not part of that line.
    talking_over = [*COPIED, _said(401, 403, "you", "Mm-hm.")]
    assert copy_text(talking_over, COPIED_VOICES, span=(400, 409)) == (
        "Sam: Legal still has the pricing page. I'll chase them today."
    )
    assert copy_text(COPIED, COPIED_VOICES, span=(700, 710)) == ""
