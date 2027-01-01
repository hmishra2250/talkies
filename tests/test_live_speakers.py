import base64
import json
import threading
import wave
from pathlib import Path

import numpy as np
import pytest

from talkies import diarize, live_speakers
from talkies.live_speakers import LiveSpeakers, Recording, carry_live_names


def _wav(path: Path, call: np.ndarray, *, channels: int = 2, finished: bool = True) -> None:
    """A stereo recording: silence on the microphone, ``call`` on the right."""

    frames = np.zeros((len(call), channels), np.float32)
    frames[:, channels - 1] = call
    with wave.open(str(path), "wb") as out:
        out.setnchannels(channels)
        out.setsampwidth(2)
        out.setframerate(16000)
        out.writeframes((frames * 32767).astype("<i2").tobytes())


def test_a_recording_is_read_as_it_grows_and_again_in_parts(tmp_path: Path) -> None:
    path = tmp_path / "meeting.wav"
    call = np.linspace(-0.5, 0.5, 16000 * 2).astype(np.float32)
    _wav(path, call[:16000])
    recording = Recording(path, 1)
    first = recording.new()
    assert len(first) == 16000 and abs(first[100] - call[100]) < 1e-4
    assert len(recording.new()) == 0
    _wav(path, call)  # more written since
    assert len(recording.new()) == 16000 and len(recording) == 32000
    part = recording[8000:24000]
    assert len(part) == 16000 and abs(part[0] - call[8000]) < 1e-4
    assert len(recording[30000:40000]) == 2000  # never past what was read


class _Session:
    """Nemotron stand-in: speaker 0 talks wherever the call is loud, speaker 1 elsewhere."""

    def run(self, _outputs, feeds):
        mel, cached = feeds["input_features"][0], feeds["cached_embeds"]
        n_enc = -(-len(mel) // 8)
        loud = np.zeros(n_enc * 8, np.float32)
        loud[: len(mel)] = mel[:, 40] > -5
        logits = np.full((1, (cached.shape[1] + n_enc) * 8, 8), -20.0, np.float32)
        logits[0, cached.shape[1] * 8 :, 0] = np.where(loud, 20.0, -20.0)
        return logits, np.zeros((1, n_enc, 512), np.float32), np.zeros(512, np.float32)


class _Extractor:
    dim = 3

    def create_stream(self):
        class Stream:
            samples = np.zeros(0)

            def accept_waveform(self, _rate, samples):
                self.samples = samples

            def input_finished(self):
                pass

        return Stream()

    def is_ready(self, stream):
        return len(stream.samples) > 0

    def compute(self, stream):
        return [1.0, 0.0, 0.0]


def test_listening_says_each_step_and_the_voices_heard_long_enough(tmp_path: Path) -> None:
    path = tmp_path / "meeting.wav"
    rng = np.random.default_rng(0)
    call = (0.3 * rng.standard_normal(16000 * 70)).astype(np.float32)  # 70 s of one voice
    _wav(path, call)
    said: list[dict] = []
    stopped = threading.Event()
    stopped.set()  # the recording has ended: hear it all, then stop
    live_speakers.listen(
        path, 1, said.append, stopped, session=_Session(), extractor=_Extractor(), poll=0
    )
    steps = [m for m in said if "probs" in m]
    probs = np.concatenate(
        [np.frombuffer(base64.b64decode(m["probs"]), np.float16).reshape(-1, 8) for m in steps]
    )
    assert len(probs) == 16000 * 70 // 160 == steps[-1]["frames"]
    assert (probs[:, 0] > 0.5).mean() > 0.9 and (probs[:, 1:] < 0.5).all()
    prints = [m for m in said if "prints" in m]
    assert prints and prints[-1]["prints"]["1"] == [1.0, 0.0, 0.0]
    assert prints[-1]["seconds"]["1"] >= diarize.RECOGNISE_SECONDS


def test_a_mono_recording_has_no_call_to_tell_apart(tmp_path: Path) -> None:
    path = tmp_path / "note.wav"
    _wav(path, np.zeros(16000, np.float32), channels=1)
    said: list[dict] = []
    stopped = threading.Event()
    stopped.set()
    live_speakers.listen(path, 1, said.append, stopped, session=_Session(), poll=0)
    assert said == [{"error": "The call isn't recorded on a channel of its own"}]


def _speakers(tmp_path: Path, runs: list[tuple[int, float, float]], heard: float) -> LiveSpeakers:
    """Live speakers as the process would have left them: ``runs`` of (column, start, end)."""

    speakers = LiveSpeakers(tmp_path / "meeting.wav")
    frames = int(heard * 100)
    probs = np.zeros((frames, 8), np.float32)
    for column, start, end in runs:
        probs[int(start * 100) : int(end * 100), column] = 0.9
    speakers._probs, speakers._frames, speakers.steps = [probs], frames, 1
    return speakers


def _line(start: float, end: float, speaker: str = "them", **extra) -> dict:
    return {"start": start, "end": end, "text": f"line at {start}", "speaker": speaker, **extra}


def test_lines_take_the_voices_numbered_by_first_line_and_kept(tmp_path: Path) -> None:
    # Nemotron heard column 3 first (a cough), but the first line is column 5's.
    speakers = _speakers(tmp_path, [(2, 0.0, 0.5), (4, 1.0, 6.0), (2, 7.0, 12.0)], 20.0)
    lines = [_line(0.0, 0.8, "you"), _line(1.2, 5.8), _line(7.2, 11.5), _line(19.0, 21.0)]
    labelled, voices = speakers.label(lines)
    assert [s.get("voice") for s in labelled] == [None, "them-1", "them-2", None]
    assert voices["them-1"]["seconds"] == 5.2 and voices["them-1"]["live"]
    # More heard: the numbers stay with their voices, and the last line is now decided.
    speakers._probs[0] = np.concatenate([speakers._probs[0], np.zeros((300, 8), np.float32)])
    speakers._probs[0][1900:2150, 4] = 0.9
    speakers._frames += 300
    speakers.name("them-2", "  Priya   Raman ")
    labelled, voices = speakers.label(lines)
    assert [s.get("voice") for s in labelled] == [None, "them-1", "them-2", "them-1"]
    assert voices["them-2"]["name"] == "Priya Raman"


def test_a_remembered_voice_is_suggested_during_the_call(tmp_path: Path) -> None:
    speakers = _speakers(tmp_path, [(0, 0.0, 70.0), (1, 71.0, 140.0)], 150.0)
    speakers.prints = {1: [1.0, 0.0, 0.0], 2: [0.0, 1.0, 0.0]}
    known = {
        "ana": {"name": "Ana", "embedding": [0.6, 0.8, 0.0]},  # 0.6: a suggestion
        "ben": {"name": "Ben", "embedding": [0.0, 1.0, 0.0]},  # 1.0: named
    }
    lines = [_line(1.0, 60.0), _line(72.0, 130.0)]
    _labelled, voices = speakers.label(lines, known)
    assert voices["them-1"]["suggestion"] == {"name": "Ana", "match": 0.6}
    assert voices["them-2"]["name"] == "Ben" and voices["them-2"]["named_by"] == "voice"
    speakers.name("them-1", "Anna")  # the user's word settles it
    _labelled, voices = speakers.label(lines, known)
    assert voices["them-1"]["name"] == "Anna" and "suggestion" not in voices["them-1"]


def test_the_end_of_the_meeting_labels_every_line(tmp_path: Path) -> None:
    speakers = _speakers(tmp_path, [(0, 0.0, 5.0)], 5.0)
    # Ended early (killed, or it failed): what it didn't hear is left for after the meeting.
    labelled, _voices = speakers.label([_line(1.0, 5.5)], final=True)
    assert "voice" not in labelled[0]
    speakers.complete = True  # it heard the whole recording and ended well
    labelled, _voices = speakers.label([_line(1.0, 5.5)], final=True)
    assert labelled[0]["voice"] == "them-1"


def test_names_typed_during_the_call_go_to_the_voices_told_apart_after() -> None:
    live_lines = [_line(0, 10, voice="them-1"), _line(10, 20, voice="them-2")]
    live = {
        "them-1": {"name": "Priya", "live": True},
        "them-2": {"name": "Ben", "live": True, "named_by": "voice"},  # left to recognise
    }
    after_lines = [_line(0, 4, voice="them-2"), _line(4, 10, voice="them-1")]
    after = {"them-1": {"name": None}, "them-2": {"name": None}}
    voices, carried = carry_live_names(after_lines, after, live_lines, live)
    assert voices == {"them-1": {"name": "Priya"}, "them-2": {"name": None}}
    assert carried == {"them-1"}
    # A voice the user named after the call keeps its own name.
    # A voice the user named after the call keeps its own name, and Priya's isn't put on a
    # voice she barely overlaps (it would be learned as hers).
    voices, carried = carry_live_names(
        after_lines, {**after, "them-1": {"name": "P. Raman"}}, live_lines, live
    )
    assert voices["them-1"]["name"] == "P. Raman" and voices["them-2"]["name"] is None
    assert carried == set()


def test_two_names_on_one_voice_after_leave_the_lesser_untold() -> None:
    live_lines = [_line(0, 30, voice="them-1"), _line(30, 31, voice="them-2")]
    live = {"them-1": {"name": "Ana", "live": True}, "them-2": {"name": "Ben", "live": True}}
    after_lines = [_line(0, 30.9, voice="them-1"), _line(30.9, 31, voice="them-2")]
    after = {"them-1": {"name": None}, "them-2": {"name": None}}
    voices, carried = carry_live_names(after_lines, after, live_lines, live)
    assert voices == {"them-1": {"name": "Ana"}, "them-2": {"name": None}}
    assert carried == {"them-1"}


def test_the_process_is_stopped_by_closing_its_input(tmp_path: Path, monkeypatch) -> None:
    seen = {}
    lines = [
        json.dumps(
            {
                "frames": 200,
                "probs": base64.b64encode(np.full((200, 8), 0.2, np.float16).tobytes()).decode(),
                "step_seconds": 0.1,
            }
        )
    ]

    class Child:
        def __init__(self, command, **kwargs):
            seen["command"], seen["env"] = command, kwargs["env"]
            self.stdin = type(
                "In", (), {"closed": False, "close": lambda s: seen.setdefault("closed", True)}
            )()
            self.stdout = iter(line + "\n" for line in lines)
            self.returncode = 0

        def wait(self, timeout=None):
            return 0

        def kill(self):
            seen["killed"] = True

    monkeypatch.setattr(live_speakers.subprocess, "Popen", Child)
    speakers = LiveSpeakers(tmp_path / "meeting.wav")
    speakers.start()
    speakers._reader.join(timeout=5)
    assert speakers.steps == 1 and speakers.heard_until == 2.0 and speakers.healthy
    assert seen["command"][2:4] == ["-m", "talkies.live_speakers"]
    assert seen["env"]["OPENBLAS_NUM_THREADS"] == "1"
    speakers.stop()
    assert seen["closed"] and "killed" not in seen
    speakers.stop(wait=0)
    assert seen["killed"]


def test_names_go_only_to_voices_heard_and_not_once_the_meeting_is_saved(tmp_path: Path) -> None:
    speakers = _speakers(tmp_path, [(0, 0.0, 5.0)], 30.0)
    assert not speakers.name("them-1", "Priya")  # no line has that voice yet
    speakers.label([_line(1.0, 4.0)])
    assert speakers.name("them-1", "Priya") and speakers.names == {"them-1": "Priya"}
    speakers.seal()
    assert not speakers.name("them-1", "Someone else")
    assert speakers.names == {"them-1": "Priya"}


def test_a_name_taken_away_or_forgotten_is_not_given_back_by_voice(tmp_path: Path) -> None:
    speakers = _speakers(tmp_path, [(0, 0.0, 5.0)], 30.0)
    speakers.label([_line(1.0, 4.0)])
    speakers.recognised["them-1"] = {"name": "Ana", "named_by": "voice", "match": 0.8}
    speakers.forget("ana")
    assert "them-1" not in speakers.recognised and "them-1" in speakers.cleared
    speakers.cleared.clear()
    speakers.recognised["them-1"] = {"name": "Ana", "named_by": "voice", "match": 0.8}
    assert speakers.name("them-1", "")
    assert "them-1" in speakers.cleared and "them-1" not in speakers.recognised


def test_a_garbled_message_is_said_and_the_rest_still_read(tmp_path: Path, monkeypatch) -> None:
    good = {
        "frames": 200,
        "probs": base64.b64encode(np.full((200, 8), 0.2, np.float16).tobytes()).decode(),
    }
    lines = [json.dumps({"frames": 3, "probs": "YWJj"}), json.dumps(good)]  # 3 bytes

    class Child:
        def __init__(self, command, **kwargs):
            self.stdin = type("In", (), {"closed": False, "close": lambda s: None})()
            self.stdout = iter(line + "\n" for line in lines)
            self.returncode = 0

        def wait(self, timeout=None):
            return 0

    monkeypatch.setattr(live_speakers.subprocess, "Popen", Child)
    speakers = LiveSpeakers(tmp_path / "x.wav")
    speakers.start()
    speakers.stop()
    assert speakers.error and speakers.steps == 1 and speakers.heard_until == 2.0
    assert not speakers.complete  # it said something it couldn't read


def test_voiceprints_read_back_at_most_half_a_minute_of_each_turn(monkeypatch) -> None:
    probs = np.zeros((20000, 8), np.float32)
    probs[100:19000, 0] = 0.9  # one person for three minutes
    seen = []
    monkeypatch.setattr(diarize, "_voiceprint", lambda _x, _rec, turns: seen.extend(turns))
    live_speakers._prints(probs, object(), 1, extractor=object())
    assert seen and all(t.end - t.start <= diarize.VOICEPRINT_SECONDS for t in seen)


@pytest.mark.parametrize(
    "live_lines,after_lines",
    [
        ([_line(0, 10, voice="them-1")], [_line(9.99, 11, voice="them-2")]),
        (
            [_line(0, 10, voice="them-1")],
            [_line(0, 10, voice="them-2"), _line(0, 10, voice="them-3")],
        ),
        (
            [_line(0, 10, voice="them-1")],
            [_line(0, 5.1, voice="them-2"), _line(5.1, 10, voice="them-3")],
        ),
        (
            [_line(0, 10, voice="them-1"), _line(10, 20, voice="them-4")],
            [_line(0, 20, voice="them-2")],
        ),
        # A competing overlapping transcription prevents an otherwise adequate match.
        (
            [_line(0, 10, voice="them-1")],
            [_line(0, 7, voice="them-2"), _line(4, 10, voice="them-3")],
        ),
        # Unnamed live voices count as competitors too.
        (
            [_line(0, 10, voice="them-1"), _line(0, 10, voice="them-4")],
            [_line(0, 10, voice="them-2")],
        ),
        # Repeated transcript spans must not turn a 0.2-second match into a second.
        ([_line(0, 0.2, voice="them-1")] * 10, [_line(0, 0.2, voice="them-2")] * 10),
    ],
)
def test_names_are_not_carried_on_tiny_or_ambiguous_evidence(live_lines, after_lines) -> None:
    original = {key: {"name": None} for key in ("them-2", "them-3")}
    voices, carried = carry_live_names(
        after_lines, original, live_lines, {"them-1": {"name": "Ana", "live": True}}
    )
    assert voices == original
    assert carried == set()  # These voices must never enter the name-learning set.


def test_the_microphone_is_heard_while_the_call_is_silent(tmp_path: Path) -> None:
    """The same stretches live.py calls "mic": after 12 s of exact silence, once the call was
    heard, and only until it is heard again."""

    rate, path = 16000, tmp_path / "meeting.wav"
    call = np.concatenate([np.full(rate * 2, 0.2), np.zeros(rate * 20), np.full(rate * 3, 0.2)])
    frames = np.stack([np.full(len(call), 0.1), call], axis=1).astype(np.float32)

    def write(seconds: float) -> None:
        with wave.open(str(path), "wb") as out:
            out.setnchannels(2)
            out.setsampwidth(2)
            out.setframerate(rate)
            out.writeframes((frames[: int(seconds * rate)] * 32767).astype("<i2").tobytes())

    recording, parts = Recording(path, 1), []
    for seconds in (1.5, 9, 13.5, 17, 25):  # read as it grows, whatever the steps
        write(seconds)
        parts.append(recording.new())
    heard = np.concatenate(parts)
    assert len(heard) == len(call)
    levels = [round(float(heard[int(t * rate)]), 1) for t in (1, 3, 13.9, 14.1, 21.9, 22.1, 24)]
    assert levels == [0.2, 0.0, 0.0, 0.1, 0.1, 0.2, 0.2]
    # Read back for a voiceprint: the same.
    assert np.array_equal(recording[rate * 13 : rate * 23], heard[rate * 13 : rate * 23])
    # A microphone side of its own is read as it is.
    assert abs(float(Recording(path, 0).new()[rate * 5]) - 0.1) < 1e-3


def test_lines_from_the_microphone_alone_are_told_apart_live(tmp_path: Path) -> None:
    speakers = _speakers(tmp_path, [(0, 0, 10), (1, 30, 40), (2, 40, 50), (0, 50, 60)], 70)
    lines = [_line(1, 9), _line(31, 39, "mic"), _line(41, 49, "mic"), _line(51, 59, "mic")]
    labelled, voices = speakers.label(lines)
    assert [(s["speaker"], s.get("voice")) for s in labelled] == [
        ("them", "them-1"),
        ("them", "them-2"),
        ("them", "them-3"),
        ("them", "them-1"),  # heard on the call before: the same person
    ]
    assert set(voices) == {"them-1", "them-2", "them-3"}
    assert speakers.name("them-3", "Priya")
    # The user's voice is known, and enough of it was heard by now.
    speakers.you, speakers.prints = [1.0, 0.0], {2: [0.9, 0.436], 3: [0.0, 1.0]}
    labelled, voices = speakers.label(lines)
    assert [(s["speaker"], s.get("voice")) for s in labelled[1:3]] == [
        ("you", None),
        ("them", "them-3"),
    ]
    assert voices["them-3"]["name"] == "Priya" and "them-2" not in voices


def test_one_voice_on_the_microphone_alone_stays_mic(tmp_path: Path) -> None:
    speakers = _speakers(tmp_path, [(1, 0, 20)], 30)
    labelled, voices = speakers.label([_line(1, 9, "mic")])
    assert labelled == [_line(1, 9, "mic")] and voices == {}


def test_live_labels_abstain_when_two_voices_overlap_equally(tmp_path: Path) -> None:
    speakers = _speakers(tmp_path, [(0, 0, 10), (1, 0, 10)], 12)
    labelled, voices = speakers.label([_line(1, 9)])
    assert "voice" not in labelled[0]
    assert voices == {}


def test_a_typed_name_forgotten_during_the_call_stays_but_is_not_learned(tmp_path: Path) -> None:
    speakers = _speakers(tmp_path, [(0, 0.0, 70.0)], 80.0)
    lines = [_line(1.0, 60.0)]
    speakers.label(lines)
    speakers.name("them-1", "Priya")
    speakers.forget("priya")
    labelled, live = speakers.label(lines)
    assert live["them-1"]["name"] == "Priya" and live["them-1"]["forgotten"]
    after = {"them-1": {"name": None}}
    voices, carried = carry_live_names(labelled, after, labelled, live)
    assert voices["them-1"]["name"] == "Priya" and carried == set()
    speakers.name("them-1", "Priya")  # named again: known again
    labelled, live = speakers.label(lines)
    assert "forgotten" not in live["them-1"]
    assert carry_live_names(labelled, after, labelled, live)[1] == {"them-1"}
