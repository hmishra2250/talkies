import struct
from pathlib import Path

import numpy as np

from talkies.live import (
    LiveTranscript,
    Segment,
    format_segments,
    speaker_label,
    split_segment,
    wav_data_offset,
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


def test_people_in_the_room_are_labelled_apart_from_the_call() -> None:
    one = {"room-1": {"name": None}, "them-1": {"name": None}}
    assert speaker_label({"speaker": "you", "voice": "room-1"}, one) == "In the room"
    two = {**one, "room-2": {"name": "Sam"}}
    assert speaker_label({"speaker": "you", "voice": "room-1"}, two) == "Room 1"
    assert speaker_label({"speaker": "you", "voice": "room-2"}, two) == "Sam"
    assert speaker_label({"speaker": "you"}, two) == "You"
    assert speaker_label({"speaker": "them", "voice": "them-1"}, two) == "Them"
