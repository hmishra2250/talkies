"""Pausing a meeting or voice note: what the service, its transcript and its clocks do."""

from __future__ import annotations

import json
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np
import pytest
from mac_keyboard import eventually
from test_hearing import BUILT_IN, HEADSET
from test_live import tone
from test_overlapping import Engine
from test_service import LiveTranscriber, Sense, _all_speech, service

from talkies import edges, pauses
from talkies.audio import AudioError, AudioRecorder
from talkies.capture import wav_header
from talkies.config import AudioConfig
from talkies.live import LiveTranscript, Segment, copy_text, format_segments
from talkies.meetings import MeetingWatcher
from talkies.overlay import pill_content
from talkies.pauses import Pauses
from talkies.seams import after_pauses, joined
from talkies.store import _wav_seconds
from talkies.wavparts import JOIN_SECONDS

RATE = 16000
NOW = datetime(2026, 12, 1, 10, 0, 0).astimezone()


def _minutes(count: float) -> timedelta:
    return timedelta(minutes=count)


# ---- the bookkeeping ----------------------------------------------------------------------------


def test_a_clock_leaves_the_pauses_out() -> None:
    kept = Pauses()
    assert kept.recorded(NOW, NOW + _minutes(10)) == 600
    kept.begin(600.0, NOW + _minutes(10))
    # It stands still while paused, however long that is.
    assert kept.recorded(NOW, NOW + _minutes(10)) == 600
    assert kept.recorded(NOW, NOW + _minutes(25)) == 600
    kept.end(NOW + _minutes(25))
    kept.end(NOW + _minutes(26))  # nothing to end: no second gap
    assert kept.recorded(NOW, NOW + _minutes(30)) == 900
    assert [(gap["at"], gap["seconds"]) for gap in kept.gaps] == [(600.0, 900.0)]
    assert kept.gaps[0]["from"] == (NOW + _minutes(10)).isoformat(timespec="seconds")
    assert kept.gaps[0]["to"] == (NOW + _minutes(25)).isoformat(timespec="seconds")


@pytest.mark.parametrize(
    ("seconds", "said"),
    [
        (0.2, "1 second"),
        (42, "42 seconds"),
        (59.7, "1 minute"),
        (301, "5 minutes"),
        (3600, "1 hour"),
        (7500, "2 hours 5 minutes"),
    ],
)
def test_how_long_it_was(seconds, said) -> None:
    assert pauses.spoken_length(seconds) == said


def _line(start: float, text: str, speaker: str = "you") -> dict:
    return {"start": start, "end": start + 2, "text": text, "speaker": speaker}


def test_a_pause_shows_between_the_lines_it_falls_between() -> None:
    lines = [_line(0, "Before."), _line(4, "Also before."), _line(7.2, "After.")]
    gaps = [{"at": 6.0, "seconds": 300.0}]
    marked = pauses.marked(lines, gaps)
    assert [line.get("after_pause") for line in marked] == [None, None, 300.0]
    assert all("after_pause" not in line for line in lines)  # what is saved isn't changed
    assert format_segments(marked) == (
        "[00:00] You: Before. Also before.\n"
        "[Recording paused for 5 minutes]\n"
        "[00:07] You: After."  # a new line, though the same person goes on
    )
    # Copying the last minutes keeps it, and one line's copy is only that line.
    assert "[Recording paused" in copy_text(marked, minutes=5)
    assert copy_text(marked, span=(7.2, 9.2)) == "You: After."


def test_a_call_that_dropped_is_not_called_a_pause() -> None:
    lines = [_line(0, "Before."), _line(7.2, "After.")]
    dropped = {"at": 5.0, "seconds": 40.0, "why": "call"}
    marked = pauses.marked(lines, [dropped])
    assert marked[1]["after_pause_why"] == "call"
    assert "[The call dropped for 40 seconds]" in format_segments(marked)
    # With a pause the user asked for in the same place, it is one pause.
    both = pauses.marked(lines, [dropped, {"at": 6.0, "seconds": 20.0}])
    assert "after_pause_why" not in both[1]
    assert "[Recording paused for 1 minute]" in format_segments(both)


def test_a_pause_with_nothing_said_after_it_or_before_it() -> None:
    lines = [_line(0, "Before."), _line(9, "After.")]
    assert pauses.marked(lines, [{"at": 20.0, "seconds": 5}]) == lines  # stopped while paused
    assert pauses.marked(lines, [{"at": 0.0, "seconds": 5}]) == lines  # paused at once
    for nothing in (None, [], "?", ["?"], [{}]):
        assert pauses.marked(lines, nothing) == lines
    # Two pauses with nothing said between them are one gap to a reader.
    both = pauses.marked(lines, [{"at": 3.0, "seconds": 60}, {"at": 5.0, "seconds": 30}])
    assert [line.get("after_pause") for line in both] == [None, 90.0]


def test_new_lines_alone_dont_repeat_a_pause_already_shown() -> None:
    whole = [Segment(0, 2, "Before."), Segment(8, 9, "After."), Segment(12, 13, "Later.")]
    gaps = [{"at": 6.0, "seconds": 300.0}]
    assert pauses.marked([_line(12, "Later.")], gaps, whole=whole) == [_line(12, "Later.")]
    assert pauses.marked([_line(8, "After.")], gaps, whole=whole)[0]["after_pause"] == 300.0


# ---- live transcription --------------------------------------------------------------------------


def _pcm(samples) -> bytes:
    return (np.asarray(samples) * 32767).astype("<i2").tobytes()


def _heard(calls: list[float]):
    def transcribe(mono):
        calls.append(round(len(mono) / RATE, 2))
        return [(0.0, len(mono) / RATE, f"part {len(calls)}")]

    return transcribe


def test_what_was_said_before_a_pause_is_written_during_it(tmp_path) -> None:
    path = tmp_path / "meeting.wav"
    path.write_bytes(wav_header(RATE, 1) + _pcm(tone(3)))
    calls: list[float] = []
    live = LiveTranscript(path, _heard(calls), chunk_seconds=12)
    live.step()
    assert calls == []  # too little for a chunk yet
    with path.open("ab") as handle:
        handle.write(_pcm(np.zeros(RATE)))  # the silence that joins two parts
    live.end_part(3.0)
    live.step()
    assert calls == [3.0]
    live.step()
    assert calls == [3.0]  # the silence is nobody's words
    with path.open("ab") as handle:
        handle.write(_pcm(tone(5)))
    live.finish()
    assert [(segment.start, segment.text) for segment in live.segments()] == [
        (0.0, "part 1"),
        (3.0, "part 2"),
    ]


def test_transcribing_it_again_keeps_the_parts_apart(tmp_path) -> None:
    path = tmp_path / "meeting.wav"
    path.write_bytes(wav_header(RATE, 1) + _pcm(np.concatenate([tone(3), tone(4), tone(2)])))
    calls: list[float] = []
    LiveTranscript(path, _heard(calls), parts=[3.0, 7.0]).finish()
    assert calls == [3.0, 4.0, 2.0]


# ---- the service ---------------------------------------------------------------------------------


class PartRecorder(AudioRecorder):
    """Records a tone a part, two seconds each: the user's side, then (after a pause) theirs."""

    def __init__(self) -> None:
        super().__init__(AudioConfig(microphone="desk"))
        self.opened: list[str] = []
        self.fails: Exception | None = None
        self.mute = False

    def _begin(self, destination: Path, sink=None) -> None:
        if self.fails:
            raise self.fails
        self.opened.append(self.config.microphone)
        if self.mute:  # opened, and no sound yet: a headset takes seconds
            self.process, self.destination = object(), destination
            return
        loud, quiet = tone(2), tone(2, level=0.02)
        channels = 2 if self._call_too else 1
        sides = (loud, quiet) if sink is None else (quiet, loud)
        audio = np.stack(sides, axis=1) if channels == 2 else loud
        if sink is None:
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(wav_header(RATE, channels) + _pcm(audio))
        else:
            sink.write(_pcm(audio))
        self.process, self.destination = object(), destination

    def _end(self) -> str:
        self.process = None
        return ""

    def speaker_problem(self, *, every: float = 10.0) -> str | None:
        return None


@pytest.fixture
def recording(tmp_path, monkeypatch):
    """A service recording a meeting, its live transcription stepped by hand."""

    shown: list = []
    told: list = []
    monkeypatch.setattr("talkies.daemon.publish", shown.append)
    monkeypatch.setattr("talkies.live.find_speech", _all_speech)
    monkeypatch.setattr("talkies.hearing.input_devices", lambda: [HEADSET, BUILT_IN])
    instance = service(tmp_path, monkeypatch)
    monkeypatch.setattr("talkies.daemon.notify", lambda *args, **_: told.append(args))
    instance.config.audio.microphone = "desk"
    instance.recorder = PartRecorder()
    instance.transcriber = LiveTranscriber()
    instance.shown, instance.told = shown, told
    assert instance.handle({"command": "start", "mode": "meeting"})["ok"]
    instance.active.live.cancel()
    return instance


def _went_by(instance, minutes: float) -> None:
    """The time passes: everything so far happened ``minutes`` earlier."""

    active = instance.active
    active.started_at -= _minutes(minutes)
    if active.pauses.since is not None:
        active.pauses.since -= _minutes(minutes)


def test_a_meeting_is_paused_and_goes_on(recording) -> None:
    _went_by(recording, 10)
    status = recording.handle({"command": "pause"})
    assert status["ok"] and status["paused"] and status["state"] == "recording"
    assert recording.recorder.paused
    size = recording.active.path.stat().st_size
    pill = recording.shown[-1]
    assert (pill["kind"], pill["message"], pill["side"]) == ("paused", "Paused", "resume")
    assert pill["detail"] == "10:00"
    # What was said just before is written while it is paused, and no more is.
    recording.active.live.step()
    during = recording.handle({"command": "live_transcript"})
    assert during["paused"] and [s["text"] for s in during["segments"]] == ["hello"]
    _went_by(recording, 5)
    assert recording.active.path.stat().st_size == size
    assert recording.handle({"command": "status"})["recorded"] == pytest.approx(600, abs=2)

    status = recording.handle({"command": "resume"})
    assert status["ok"] and not status["paused"]
    assert status["away"] == pytest.approx(300, abs=2)
    assert status["recorded"] == pytest.approx(600, abs=2)
    pill = recording.shown[-1]
    assert (pill["kind"], pill["side"]) == ("handsfree", "pause")
    # Its clock goes on from ten minutes, not fifteen.
    assert time.time() - pill["started_at"] == pytest.approx(600, abs=2)

    done = recording.handle({"command": "stop"})
    assert done["ok"], done
    row = recording.store.search(limit=1)[0]
    assert row["duration_seconds"] == pytest.approx(600, abs=3)
    metadata = json.loads(row["metadata_json"])
    [gap] = metadata["pauses"]
    assert gap["at"] == 2.0 and gap["seconds"] == pytest.approx(300, abs=2)
    you, them = metadata["segments"]
    assert you["speaker"] == "you" and you["end"] <= 2.0
    # Times are places in the file: the other side speaks after the two joined parts' silence.
    assert them["speaker"] == "them"
    assert them["start"] == pytest.approx(2.0 + JOIN_SECONDS, abs=0.1)
    note = Path(row["note_path"]).read_text()
    assert note.index("You: hello") < note.index("[Recording paused for 5 minutes]")
    assert note.index("[Recording paused for 5 minutes]") < note.index("Them: hello")


def test_a_voice_note_can_be_paused_and_a_dictation_with_its_key_held_cannot(
    tmp_path, monkeypatch
) -> None:
    monkeypatch.setattr("talkies.daemon.publish", lambda _state: None)
    instance = service(tmp_path, monkeypatch)
    instance.recorder = PartRecorder()
    assert "Nothing is being recorded" in instance.handle({"command": "pause"})["error"]
    instance.handle({"command": "start", "mode": "dictation"})
    assert instance._recording_state()["side"] == ""
    assert not pauses.can_pause(instance.active)
    refused = instance.handle({"command": "pause"})
    assert not refused["ok"] and "Letting go of the key" in refused["error"]
    assert not instance.recorder.paused  # it is still listening
    instance.handle({"command": "stop"})
    instance.handle({"command": "start", "mode": "note"})
    assert instance.handle({"command": "pause"})["paused"]
    assert instance.handle({"command": "cancel"})["ok"]  # and can be given up while paused
    assert instance.active is None and not instance.recorder.paused


# ---- a dictation ---------------------------------------------------------------------------------


@pytest.fixture
def dictation(tmp_path, monkeypatch):
    """A hands-free dictation under way, with what the pill was sent and the user was told."""

    pills: list[dict] = []
    monkeypatch.setattr("talkies.daemon.publish", pills.append)
    instance = service(tmp_path, monkeypatch)
    instance.told = []
    monkeypatch.setattr("talkies.daemon.notify", lambda *said, **_: instance.told.append(said))
    instance.recorder = PartRecorder()
    instance.pills = pills
    started = instance.handle({"command": "start", "mode": "dictation", "hands_free": True})
    assert started["ok"], started
    return instance


def test_a_hands_free_dictation_pauses_with_the_microphone_closed_and_goes_on(dictation) -> None:
    assert dictation._recording_state()["side"] == "pause"
    assert dictation.handle({"command": "toggle_pause", "source": "hotkey"})["paused"]
    assert dictation.recorder.paused and dictation.recorder.process is None  # really closed
    pill = pill_content(dictation.pills[-1])
    assert (pill.shape, pill.text, pill.detail) == ("resting", "Paused", "0:00")
    assert (pill.control_text, pill.action) == ("Go on", "resume")
    assert (pill.second_text, pill.second) == ("Finish", "stop")
    assert not pill.live  # nothing moves

    parts = len(dictation.recorder.opened)
    assert dictation.handle({"command": "toggle_pause", "source": "hotkey"})["paused"] is False
    assert len(dictation.recorder.opened) == parts + 1
    done = dictation.handle({"command": "stop"})
    assert done["ok"], done
    assert dictation.injector.value == "hello\nworld"  # one text, pasted once
    [row] = dictation.store.search(limit=5)
    assert len(json.loads(row["metadata_json"])["pauses"]) == 1


def test_a_paused_dictation_can_be_finished_without_going_on(dictation) -> None:
    dictation.handle({"command": "pause"})
    done = dictation.handle({"command": "stop"})
    assert done["ok"], done
    assert dictation.injector.value == "hello\nworld"
    assert not dictation.recorder.paused


def test_a_dictation_left_paused_says_that_its_words_are_safe_and_keeps_them(dictation) -> None:
    dictation.handle({"command": "pause"})
    since = dictation.active.pauses.since.timestamp()
    dictation.pills.clear()
    dictation.check_recording(now=since + 299)
    assert dictation.pills == []
    dictation.check_recording(now=since + 301)
    dictation.check_recording(now=since + 3600)  # past any time limit, and still there
    [said] = dictation.pills
    assert said["message"] == "Still paused. Your words are safe."
    assert (said["action"], said["second_action"]) == ("resume", "stop")
    assert dictation.active is not None and dictation.recorder.paused
    dictation.handle({"command": "resume"})
    dictation.handle({"command": "pause"})
    assert dictation._recording_state()["message"] == "Paused"  # the next pause starts anew


@pytest.mark.parametrize(
    ("went_on", "seconds"), [(False, 2 + JOIN_SECONDS), (True, 2 + JOIN_SECONDS + 2)]
)
def test_a_dictation_cut_off_while_paused_or_after_it_is_kept(dictation, went_on, seconds) -> None:
    dictation.handle({"command": "pause"})
    if went_on:
        dictation.handle({"command": "resume"})
    path = dictation.active.path
    # The service is gone; the next one finds the file as the recorder left it, to transcribe.
    [key] = dictation.store.recover_orphaned_audio(path.parent)
    row = dictation.store.get(key)
    assert (row["mode"], row["status"]) == ("dictation", "failed")
    assert row["duration_seconds"] == pytest.approx(seconds, abs=0.01)


def _parts(*texts: str, at: float = 10.0) -> list[Segment]:
    first, second = texts
    after = at + JOIN_SECONDS
    return [Segment(0, at, first), Segment(after, after + 5, second)]


@pytest.mark.parametrize(
    ("first", "second", "said"),
    [
        # A sentence left in the middle goes on.
        ("I think we should", "Move it to Friday.", "I think we should move it to Friday."),
        ("Ask Sam about the.", "The new plan.", "Ask Sam about the the new plan."),
        ("We need more time because.", "It rained.", "We need more time because it rained."),
        ("First the budget,", "Then the rest.", "First the budget, then the rest."),
        # One that was finished stays so, and so does the next.
        ("That is all.", "Then we left.", "That is all. Then we left."),
        ("Is that all?", "Yes.", "Is that all? Yes."),
        # A name keeps its capital, the user's own words too, and so does "I".
        ("I talked to", "Priya about it.", "I talked to Priya about it."),
        ("I opened", "Linear again.", "I opened Linear again."),
        ("I said that", "I would.", "I said that I would."),
        ("We use the", "API there.", "We use the API there."),
        # The model went on by itself.
        ("We moved it.", "because Sam is away.", "We moved it because Sam is away."),
    ],
)
def test_the_parts_of_a_paused_dictation_read_as_one(first, second, said) -> None:
    segments = _parts(first, second)
    texts = after_pauses(segments, [{"at": 10.0, "seconds": 60}], ["Linear"])
    assert joined(texts, [1], ["Linear"]) == said


def test_only_the_place_of_the_pause_is_changed() -> None:
    whole = [Segment(0, 14, "I went to the shop"), Segment(14, 20, "Then home.")]
    gaps = [{"at": 10.0, "seconds": 60}]  # inside the first: it was transcribed in one go
    assert after_pauses(whole, gaps) == ["I went to the shop", "Then home."]
    two = [Segment(0, 4, "I went to"), Segment(4, 9, "The shop"), Segment(11, 12, "Then home.")]
    assert after_pauses(two, gaps) == ["I went to", "The shop", "then home."]
    for nothing in (None, [], [{"at": 0.0}], [{"at": 50.0}]):
        assert after_pauses(two, nothing) == [segment.text for segment in two]


def test_the_microphone_is_off_and_says_so_though_the_file_could_not_be_finished(
    recording, monkeypatch
) -> None:
    def full(*_args, **_options):
        raise OSError("No space left on device")

    monkeypatch.setattr("talkies.audio.wavparts.end_part", full)
    status = recording.handle({"command": "pause"})
    assert status["ok"] and status["paused"] and recording.recorder.process is None
    assert recording.shown[-1]["kind"] == "paused"
    assert recording.active.pauses.at == 2.0
    monkeypatch.undo()


def test_a_recorder_that_goes_on_is_not_called_paused(recording, monkeypatch) -> None:
    clock = recording.active.clock = Clock()

    def refuse():
        raise AudioError("It didn't stop")

    monkeypatch.setattr(recording.recorder, "pause", refuse)
    assert recording.handle({"command": "pause"})["ok"] is False
    assert recording.active.pauses.since is None
    assert clock.said == ["pause", "resume"]  # it counts on


class Clock:
    def __init__(self) -> None:
        self.said: list[str] = []
        self.seconds: float | None = 4.0

    def pause(self) -> None:
        self.said.append("pause")

    def resume(self) -> None:
        self.said.append("resume")

    def stop(self) -> None:
        self.said.append("stop")


@pytest.mark.parametrize(("captured", "short"), [(4.0, None), (4.9, 0.9)])
def test_missing_sound_is_not_hidden_by_the_silence_between_the_parts(
    recording, captured, short
) -> None:
    """Two parts of 2 s, and a second of silence that nobody recorded: 5 s in the file."""

    clock = recording.active.clock = Clock()
    clock.seconds = captured
    recording.handle({"command": "pause"})
    recording.handle({"command": "resume"})
    recording.handle({"command": "stop"})
    assert clock.said == ["pause", "resume", "stop"]
    row = recording.store.recent(1)[0]
    kept = json.loads(row["metadata_json"]).get("audio_missing")
    assert (kept and kept["missing_seconds"]) == short


def test_a_stop_as_it_resumes_waits_for_the_microphone_and_ends_the_clock_last(
    recording, monkeypatch
) -> None:
    clock = recording.active.clock = Clock()
    active, resume = recording.active, recording.recorder.resume
    opening, on = threading.Event(), threading.Event()

    def slow() -> None:
        opening.set()
        assert on.wait(60)
        resume()

    monkeypatch.setattr(recording.recorder, "resume", slow)
    recording.handle({"command": "pause"})
    resuming = threading.Thread(target=recording.handle, args=({"command": "resume"},))
    resuming.start()
    assert opening.wait(60)
    stopping = threading.Thread(target=recording.handle, args=({"command": "stop"},))
    stopping.start()
    on.set()
    resuming.join(60)
    stopping.join(60)
    assert recording.active is None and recording.recorder.process is None
    assert clock.said == ["pause", "resume", "stop"]
    assert len(active.pauses.gaps) == 1


def test_a_pause_that_comes_after_the_stop_does_nothing(recording) -> None:
    active = recording.active
    active.pauses.finish(active.started_at)  # being stopped, and not yet over
    for command in ("pause", "resume"):
        answer = recording.handle({"command": command})
        assert answer["ok"] is False and answer["error"] == "Nothing is being recorded"
    assert recording.recorder.process is not None and not recording.recorder.paused


def test_pausing_and_resuming_twice_is_harmless(recording) -> None:
    for _ in range(2):
        assert recording.handle({"command": "pause"})["paused"]
    for _ in range(2):
        assert recording.handle({"command": "resume"})["paused"] is False
    assert len(recording.active.pauses.gaps) == 1
    assert recording.recorder.opened == ["desk", "desk"]


def test_a_pause_does_not_wait_for_history(recording) -> None:
    """A recording being transcribed again holds the operation lock for as long as it takes."""

    with recording._operation_lock:
        assert recording.handle({"command": "undo"})["error"] == "Talkies is busy"
        assert recording.handle({"command": "pause"})["paused"]


@pytest.fixture
def note(recording):
    """The same with a voice note, whose first sound has come."""

    recording.handle({"command": "stop"})
    assert eventually(lambda: recording.idle, 60)
    recording.cues = []
    recording.speakers.play = recording.cues.append
    recording.config.behavior.sound_cues = True
    assert recording.handle({"command": "start", "mode": "note"})["ok"]
    assert recording.cues == ["start"] and recording.shown[-1]["kind"] == "handsfree"
    return recording


def _sound(instance) -> None:
    with instance.active.path.open("ab") as wav:
        wav.write(_pcm(tone(0.5)))


def test_it_says_it_records_again_once_there_is_sound_again(note) -> None:
    """A headset takes seconds to open after a pause too, and what is said meanwhile is lost."""

    note.handle({"command": "pause"})
    note.recorder.mute = True
    assert note.handle({"command": "resume"})["paused"] is False
    assert note.shown[-1]["kind"] == "work" and "Opening" in note.shown[-1]["message"]
    _sound(note)
    assert eventually(lambda: note.shown[-1]["kind"] == "handsfree", 60)
    assert note.cues == ["start"]  # it was told that it began, once


def test_other_sound_comes_back_while_a_note_is_paused(note) -> None:
    note.speakers.hush = lambda how: note.cues.append(how)
    note.speakers.restore = lambda: note.cues.append("restore")
    note.config.behavior.other_sound = "lower"
    note.handle({"command": "pause"})
    assert note.cues == ["start", "restore"]
    note.recorder.mute = True
    note.handle({"command": "resume"})
    assert note.cues == ["start", "restore"]  # not before the microphone is open again
    _sound(note)
    assert eventually(lambda: note.shown[-1]["kind"] == "handsfree", 60)
    assert note.cues == ["start", "restore", "lower"]
    note.handle({"command": "stop"})
    assert note.cues[3:] == ["restore", "stop"]


def test_a_note_is_paused_though_other_sound_cannot_be_put_back(note) -> None:
    def no_thread() -> None:
        raise RuntimeError("can't start new thread")

    note.speakers.restore = no_thread
    assert note.handle({"command": "pause"})["paused"]
    assert note.shown[-1]["kind"] == "paused"
    assert note.active.hearing._kept is not None  # the file isn't begun again after Resume


def test_pausing_a_meeting_leaves_other_sound_alone(recording) -> None:
    changed: list[str] = []
    recording.speakers.hush = changed.append
    recording.speakers.restore = lambda: changed.append("restore")
    recording.config.behavior.other_sound = "mute"
    recording.handle({"command": "pause"})
    recording.handle({"command": "resume"})
    assert recording.shown[-1]["kind"] == "handsfree" and changed == []


def test_no_other_microphone_begins_the_file_again_after_a_pause(note, monkeypatch) -> None:
    monkeypatch.setattr(edges, "SLOW_SECONDS", 0.0)
    kept = note.active.path.read_bytes()[44:]
    note.handle({"command": "pause"})
    note.recorder.mute = True
    note.handle({"command": "resume"})
    answer = note.handle({"command": "use_builtin_mic"})
    assert not answer["ok"]
    monkeypatch.setattr(note, "_microphone_gone", lambda _microphone=None: True)
    note.recorder.endings.append({"input": "microphone", "at": "", "error": "unplugged"})
    assert eventually(lambda: note.shown[-1]["kind"] == "error", 60)
    assert not any(pill.get("action") for pill in note.shown)  # no button that would lose it
    assert note.active.path.read_bytes()[44:].startswith(kept)
    assert note.handle({"command": "stop"})["ok"]


def test_paused_before_the_microphone_opened_it_stays_paused(recording) -> None:
    recording.handle({"command": "stop"})
    assert eventually(lambda: recording.idle, 60)
    recording.recorder.mute = True
    recording.handle({"command": "start", "mode": "note"})
    assert recording.shown[-1]["kind"] == "work"
    recording.handle({"command": "pause"})
    assert recording.shown[-1]["kind"] == "paused"
    assert not recording.handle({"command": "use_builtin_mic"})["ok"]
    recording.active.hearing._opening._thread.join(60)  # nothing is waited for any more
    assert recording.shown[-1]["kind"] == "paused"
    recording.recorder.mute = False
    recording.handle({"command": "resume"})
    assert recording.shown[-1]["kind"] == "handsfree"


def test_stopped_while_paused_it_is_saved_as_recorded(recording) -> None:
    _went_by(recording, 3)
    recording.handle({"command": "pause"})
    _went_by(recording, 60)
    assert recording.handle({"command": "stop"})["text"] == "hello"
    row = recording.store.search(limit=1)[0]
    assert row["duration_seconds"] == pytest.approx(180, abs=3)
    metadata = json.loads(row["metadata_json"])
    assert metadata["pauses"][0]["seconds"] == pytest.approx(3600, abs=3)
    assert "Recording paused" not in Path(row["note_path"]).read_text()  # nothing was said after it


def test_a_microphone_that_is_gone_leaves_it_paused_and_says_so(recording, monkeypatch) -> None:
    recording.handle({"command": "pause"})
    recording.recorder.fails = AudioError("Input/output error")
    recording.told.clear()
    refused = recording.handle({"command": "resume"})
    assert not refused["ok"] and "Input/output error" in refused["error"]
    assert recording.handle({"command": "status"})["paused"]
    assert recording.told[0][0] == "Still paused"
    recording.recorder.fails = None
    assert recording.handle({"command": "resume"})["paused"] is False


def test_an_unplugged_microphone_is_replaced_by_the_systems(recording, monkeypatch) -> None:
    recording.handle({"command": "pause"})
    monkeypatch.setattr(recording, "_microphone_gone", lambda _microphone=None: True)
    begin = PartRecorder._begin

    def unplugged(self, destination, sink=None):
        if self.config.microphone == "desk":
            raise AudioError("no such device")
        begin(self, destination, sink)

    monkeypatch.setattr(PartRecorder, "_begin", unplugged)
    assert recording.handle({"command": "resume"})["paused"] is False
    assert recording.recorder.opened[-1] == "default"
    assert recording.recorder.config.microphone == "desk"  # the setting is the user's
    assert any("default microphone" in told[0] for told in recording.told)


def test_a_reminder_after_five_minutes_and_only_one(recording) -> None:
    recording.handle({"command": "pause"})
    recording.told.clear()
    since = recording.active.pauses.since.timestamp()
    recording.check_recording(now=since + 299)
    assert recording.told == []
    recording.check_recording(now=since + 301)
    recording.check_recording(now=since + 900)
    [(title, body)] = recording.told
    assert title == "Your meeting is still paused" and "5 minutes" in body
    # The next pause has a reminder of its own.
    recording.handle({"command": "resume"})
    recording.handle({"command": "pause"})
    recording.check_recording(now=recording.active.pauses.since.timestamp() + 400)
    assert len(recording.told) == 2


def test_nothing_is_called_silent_while_paused_or_because_of_it(recording) -> None:
    recording.told.clear()
    _went_by(recording, 0.03)
    recording.handle({"command": "pause"})
    recording.check_recording(now=time.time() + 60)
    assert recording.active.warning is None and recording.told == []
    _went_by(recording, 60)  # an hour away writes no audio, and that is no fault
    recording.handle({"command": "resume"})
    recording.check_recording()
    assert recording.active.warning is None and recording.told == []


def test_a_meeting_whose_call_ends_while_paused_is_saved(recording) -> None:
    sense = Sense()
    recording.meeting_watcher = MeetingWatcher(
        sense=sense, holds=lambda _call: False, clock=lambda: 0.0, start_after=0, end_after=0
    )
    assert recording.check_meetings().kind == "started"
    recording.handle({"command": "pause"})
    recording.check_meetings()
    assert recording.active is not None  # the call goes on, and so does the pause
    sense.on = False
    recording.check_meetings()  # gone: noticed
    recording.check_meetings()
    assert recording.active is None and eventually(lambda: recording.idle, 60)
    row = recording.store.search(limit=1)[0]
    assert row["status"] == "saved" and row["duration_seconds"] < 60
    assert len(json.loads(row["metadata_json"])["pauses"]) == 1


def test_a_crash_after_a_pause_loses_neither_part(recording) -> None:
    recording.handle({"command": "pause"})
    recording.handle({"command": "resume"})
    path = recording.active.path
    # The service is gone; the next one finds the file as the recorder left it.
    [key] = recording.store.recover_orphaned_audio(path.parent)
    row = recording.store.get(key)
    assert row["duration_seconds"] == pytest.approx(2 + JOIN_SECONDS + 2, abs=0.01)
    assert json.loads(row["metadata_json"])["pauses"][0]["at"] == 2.0


def test_an_assistant_is_told_where_it_was_paused(recording) -> None:
    recording.handle({"command": "pause"})
    recording.active.live.step()
    first = recording.handle({"command": "live_transcript"})
    recording.active.pauses.since -= _minutes(5)
    recording.handle({"command": "resume"})
    recording.active.live.step(final=True)
    new = recording.handle({"command": "live_transcript", "after_segment": first["segment_count"]})
    assert new["text"].startswith("[Recording paused for 5 minutes]\n[00:03] Them: hello")
    context = recording.handle({"command": "meeting_context"})["text"]
    assert "[Recording paused for 5 minutes]" in context


def test_transcribing_again_keeps_the_pause(recording) -> None:
    recording.handle({"command": "pause"})
    recording.active.pauses.since -= _minutes(5)
    recording.handle({"command": "resume"})
    recording.handle({"command": "stop"})
    key = recording.store.search(limit=1)[0]["id"]
    before = json.loads(recording.store.get(key)["metadata_json"])["pauses"]
    again = recording.handle({"command": "retry_transcript", "transcript_id": key})
    assert again["ok"], again
    row = recording.store.get(key)
    assert json.loads(row["metadata_json"])["pauses"] == before
    assert "[Recording paused for 5 minutes]" in Path(row["note_path"]).read_text()


# ---- while the recording before is still being finished ------------------------------------------


@pytest.fixture
def waiting(tmp_path, monkeypatch):
    """A meeting being recorded, and the dictation before it still being transcribed."""

    monkeypatch.setattr("talkies.live.find_speech", _all_speech)
    instance = service(tmp_path, monkeypatch)
    instance.shown = []
    monkeypatch.setattr("talkies.daemon.publish", instance.shown.append)
    monkeypatch.setattr("talkies.daemon.notify", lambda *_args, **_how: None)
    instance.config.behavior.live_transcription = False
    instance.recorder, instance.transcriber = PartRecorder(), Engine()
    instance.handle({"command": "start", "mode": "dictation"})
    instance.begin({"command": "stop"})
    assert eventually(lambda: instance.transcriber.heard, 60)
    assert instance.handle({"command": "record_meeting"})["ok"]
    yield instance
    instance.transcriber.go.set()
    if instance.active:
        instance.begin({"command": "stop"})
    assert eventually(lambda: instance.idle, 60)


def test_a_meeting_is_paused_and_goes_on_while_the_dictation_before_is_finished(waiting) -> None:
    meeting = waiting.active
    assert waiting.handle({"command": "pause"})["paused"] and waiting._finishing
    assert waiting.handle({"command": "resume"})["paused"] is False and waiting._finishing
    assert waiting.handle({"command": "pause"})["paused"] and waiting._finishing
    assert waiting.shown[-1]["kind"] == "paused"
    waiting.transcriber.go.set()
    assert eventually(lambda: not waiting._finishing, 60)
    row = waiting.store.recent(1)[0]
    assert (row["mode"], row["status"]) == ("dictation", "pasted")
    # The pill goes on showing the meeting, which is paused; the paste changed nothing.
    assert waiting.shown[-1]["kind"] == "paused"
    assert waiting.active is meeting and waiting.recorder.paused
    assert waiting.handle({"command": "resume"})["paused"] is False
    assert waiting.shown[-1]["kind"] == "handsfree"


def test_a_failure_of_the_one_before_leaves_the_pill_paused(waiting, monkeypatch) -> None:
    monkeypatch.setattr("talkies.daemon.PILL_BACK_SECONDS", 0.01)
    waiting.transcriber.fails = {1}
    waiting.handle({"command": "pause"})
    waiting.transcriber.go.set()
    assert eventually(lambda: any(pill["kind"] == "error" for pill in waiting.shown), 60)
    assert eventually(lambda: waiting.shown[-1]["kind"] == "paused", 60)
    assert waiting.recorder.paused


def test_a_meeting_stopped_while_paused_is_saved_whole_after_the_one_before(waiting) -> None:
    waiting.handle({"command": "pause"})
    waiting.handle({"command": "resume"})
    waiting.handle({"command": "pause"})
    waiting.begin({"command": "stop"})
    assert waiting.active is None and len(waiting._finishing) == 2
    waiting.transcriber.go.set()
    assert eventually(lambda: waiting.idle, 60)
    meeting, dictation = waiting.store.recent(2)
    assert (dictation["mode"], meeting["mode"]) == ("dictation", "meeting")
    assert meeting["status"] == "saved" and meeting["text"]
    assert len(json.loads(meeting["metadata_json"])["pauses"]) == 2
    # Both parts, two seconds each, and the silence after each of them.
    assert _wav_seconds(Path(meeting["audio_path"])) == pytest.approx(4 + 2 * JOIN_SECONDS)


@pytest.mark.parametrize("jump", [-86_400, -3600, 7200])
def test_a_clock_set_during_a_recording_doesnt_change_its_length(monkeypatch, jump) -> None:
    """Six seconds of sound were 0 s, or 7,206 s, after the clock was set."""

    wall, steady = [1_800_000_000.0], [50.0]
    monkeypatch.setattr(pauses.time, "time", lambda: wall[0])
    monkeypatch.setattr(pauses.time, "monotonic", lambda: steady[0])

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime.fromtimestamp(wall[0], tz)

    monkeypatch.setattr(pauses, "datetime", Clock)

    def pass_by(seconds: float) -> None:
        wall[0] += seconds
        steady[0] += seconds

    started_at = Clock.now().astimezone()
    kept = Pauses()
    pass_by(3)
    wall[0] += jump
    assert kept.recorded(started_at) == pytest.approx(3)
    pass_by(3)
    kept.begin(kept.recorded(started_at))
    pass_by(100)
    assert kept.recorded(started_at) == pytest.approx(6)
    kept.end()
    pass_by(4)
    assert kept.finish(started_at) == pytest.approx(10)
    assert kept.gaps[0]["at"] == 6.0 and kept.gaps[0]["seconds"] == 100.0
