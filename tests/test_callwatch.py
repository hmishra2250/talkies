"""The service and the calls detection sees: an offer nobody saw stays in reach, "Always
record", and a call that dropped and came back (callwatch.py). No real call or audio."""

from __future__ import annotations

import json
import threading
import time
import wave
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from test_service import FakeRecorder, service

from talkies import callwatch, joining, mic
from talkies.audio import AudioError, FfmpegMissing
from talkies.call_signs import CallSigns, View
from talkies.meetings import MeetingWatcher, MicUser

ZOOM = MicUser(1, "us.zoom.xos")
MEET = MicUser(2, "chrome", ("Meet - Weekly sync",))


class WavRecorder(FakeRecorder):
    def start(self, path: Path, *, include_system_audio: bool = False) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        with wave.open(str(path), "wb") as out:
            out.setnchannels(2)
            out.setsampwidth(2)
            out.setframerate(16000)
            out.writeframes(b"\1\0" * 32000)
        self.path = path


class Desk:
    def __init__(self, tmp_path, monkeypatch, mode="notify", **behavior) -> None:
        self.now = 0.0
        self.users: list[MicUser] = []
        self.view = View(playing=False)
        self.shown: list[dict] = []
        self.said: list[str] = []
        self.service = service(tmp_path, monkeypatch)
        monkeypatch.setattr("talkies.daemon.publish", self.shown.append)
        monkeypatch.setattr(
            "talkies.daemon.notify", lambda title, *_a, **_k: self.said.append(title)
        )
        monkeypatch.setattr("talkies.audio.default_monitor_source", lambda: "speakers.monitor")
        monkeypatch.setattr("talkies.meetings.still_recording", lambda _call: bool(self.users))
        self.service.recorder = WavRecorder()
        self.service.config.behavior.meeting_detection = mode
        self.service.config.behavior.live_transcription = False
        for key, value in behavior.items():
            setattr(self.service.config.behavior, key, value)
        self.watch()
        self.calls = self.service.calls
        self.calls.clock = lambda: self.now

    def watch(self) -> None:
        signs = CallSigns(
            users=lambda: self.users, view=lambda _call: self.view, clock=lambda: self.now
        )
        self.service.meeting_watcher = MeetingWatcher.with_signs(signs, clock=lambda: self.now)

    def run(self, seconds: float, *, busy: bool = False) -> None:
        """Look for calls for this long. ``busy``: something else keeps Talkies from saving."""

        until = self.now + seconds
        while self.now < until:
            self.service.check_meetings()
            if not busy:
                self.settle()
            self.now += self.service.meeting_watcher.interval

    def settle(self) -> None:
        """Until what was recorded is saved, which is another thread's work."""

        until = time.monotonic() + 60
        while self.service._finishing and time.monotonic() < until:
            time.sleep(0.005)
        assert not self.service._finishing

    def call(self, user: MicUser = ZOOM, seconds: float = 10) -> None:
        self.users = [user]
        self.run(seconds)

    def hang_up(self, seconds: float = 6, *, busy: bool = False) -> None:
        self.users = []
        self.run(seconds, busy=busy)

    def ask(self, command: str, **request) -> dict:
        return self.service.handle({"command": command, **request})

    def offers(self, action: str = "record_meeting") -> list[dict]:
        return [state for state in self.shown if state.get("action") == action]

    def meetings(self) -> list[dict]:
        return self.service.store.search(mode="meeting")

    def recent(self) -> list[str]:
        return [entry["text"].split(": ", 1)[1] for entry in self.calls.log.recent()]


@pytest.fixture
def desk(tmp_path, monkeypatch) -> Desk:
    return Desk(tmp_path, monkeypatch)


def test_an_offer_nobody_took_stays_in_reach_until_the_call_ends(desk) -> None:
    desk.call()
    assert len(desk.offers()) == 1
    assert desk.ask("status")["call_unrecorded"] == {"app": "Zoom"}
    desk.run(callwatch.REMIND_AFTER)
    assert len(desk.offers()) == 2 and desk.offers()[-1]["detail"] == "Still not recorded"
    desk.run(1200)
    assert len(desk.offers()) == 2  # once more, not every two minutes
    assert desk.ask("status")["call_unrecorded"] == {"app": "Zoom"}
    desk.hang_up()
    assert desk.ask("status")["call_unrecorded"] is None
    assert desk.recent() == ["offered, not recorded"]
    assert desk.meetings() == []  # nothing is recorded that the user didn't choose


def test_a_call_behind_a_paused_dictation_is_said_not_to_be_recorded(desk) -> None:
    """Paused to take the call, the dictation kept it from being recorded, and nothing said so."""

    told = []
    desk.calls.notify = lambda *words, **_more: told.append(words)
    desk.ask("start", mode="dictation", hands_free=True)
    desk.call()
    assert not told and desk.ask("status")["call_unrecorded"] is None  # it ends in a moment
    desk.service.active.pauses.since = datetime.now().astimezone()
    desk.run(600)
    assert [title for title, _text in told] == ["The Zoom call isn’t being recorded"]  # once
    assert "dictation" in told[0][1]
    assert desk.ask("status")["call_unrecorded"] == {"app": "Zoom", "behind": "dictation"}
    assert not desk.offers()


def test_a_recording_the_user_stopped_mid_call_is_not_offered_again(desk) -> None:
    desk.call()
    desk.ask("record_meeting")
    desk.run(30)
    desk.ask("stop")
    desk.run(600)
    assert len(desk.offers()) == 1 and desk.ask("status")["call_unrecorded"] is None


def test_a_call_that_starts_during_a_dictation_is_offered_when_it_ends(desk) -> None:
    """It never was: the offer was dropped because something was recording."""

    desk.ask("start", mode="dictation")
    desk.call()
    assert desk.offers() == []
    desk.ask("stop")
    desk.run(3)
    assert len(desk.offers()) == 1


def test_quitting_the_app_ends_the_recording_while_a_write_up_runs(desk) -> None:
    desk.call()
    desk.ask("record_meeting")
    desk.service._writing_up.add(99)  # an earlier meeting's
    desk.run(30)
    desk.users, desk.view = [], View(alive=False)
    desk.run(3)
    assert desk.service.active is None and len(desk.meetings()) == 1


def test_a_call_that_ends_while_talkies_is_busy_ends_its_recording_at_once(desk) -> None:
    """While an earlier recording is transcribed again, say. It is saved when it is its turn."""

    desk.call()
    desk.ask("record_meeting")
    with desk.service._operation_lock:
        desk.hang_up(busy=True)
        assert desk.service.active is None and desk.meetings() == []
    desk.settle()
    assert len(desk.meetings()) == 1


def test_a_stop_that_went_wrong_is_done_even_with_detection_off(desk, monkeypatch) -> None:
    """With detection turned off meanwhile the stop was forgotten, and the recording went on
    without a call."""

    desk.call()
    desk.ask("record_meeting")
    with monkeypatch.context() as patch:
        patch.setattr(desk.service, "begin", lambda _request: {"ok": False, "error": "no"})
        desk.hang_up()
    assert desk.service.active is not None
    desk.service.config.behavior.meeting_detection = "off"
    desk.run(3)
    assert desk.service.active is None and len(desk.meetings()) == 1


class Refusing(WavRecorder):
    """A recorder that can't start, or stop, for as long as there is an error to raise."""

    process = None  # as the real ones: something while it records, and after a stop that failed

    def __init__(self, clock, error=None) -> None:
        super().__init__()
        self.clock, self.error, self.stuck = clock, error, None
        self.tried: list[float] = []

    def start(self, path: Path, *, include_system_audio: bool = False) -> None:
        self.tried.append(self.clock())
        if self.error is not None:
            raise self.error.with_traceback(None)  # or it grows with each time it is raised
        super().start(path, include_system_audio=include_system_audio)
        self.process = self

    def stop(self) -> Path:
        if self.stuck is not None:
            self.tried.append(self.clock())
            raise self.stuck.with_traceback(None)
        self.process = None
        return super().stop()


REFUSED = mic.MicrophoneRefused(mic.REFUSALS["denied"])
NO_MICROPHONE = "Talkies can’t use the microphone"
CANT = {"kind": "error", "message": "Can’t record", "detail": "Allow microphone"}


@pytest.fixture
def refusing(tmp_path, monkeypatch) -> Desk:
    """Zoom calls are recorded by themselves, and the microphone is refused."""

    desk = Desk(tmp_path, monkeypatch, mode="zoom_meet")
    desk.service.recorder = Refusing(lambda: desk.now, REFUSED)
    return desk


def _tracebacks(caplog) -> int:
    return sum(record.exc_info is not None for record in caplog.records)


def test_a_microphone_refused_for_a_whole_call_is_told_once(refusing, caplog) -> None:
    """Each look, every 1 to 3 s, was another critical notification and another traceback."""

    caplog.set_level("INFO", logger="talkies")
    refusing.call(seconds=1800)
    tried = refusing.service.recorder.tried
    gaps = [after - before for before, after in zip(tried, tried[1:], strict=False)]
    assert len(refusing.said) == 1
    assert refusing.said == [NO_MICROPHONE] and refusing.shown == [CANT]
    assert _tracebacks(caplog) == 1
    assert max(gaps[:2]) <= 3 and max(gaps) <= 15  # soon at first, and never given up
    assert len(tried) < 200 and min(gaps[10:]) >= 12
    lines = [record.getMessage() for record in caplog.records]
    assert sum("ecord" in line for line in lines) <= len(tried) + 10  # one line for each try
    assert refusing.recent() == [f"not recorded: {NO_MICROPHONE}"]
    assert refusing.ask("status")["call_unrecorded"] == {"app": "Zoom"}


def test_a_microphone_that_works_at_the_fifth_try_records_the_call(refusing) -> None:
    recorder = refusing.service.recorder
    refusing.users = [ZOOM]
    while len(recorder.tried) < 4:
        refusing.run(1)
    assert refusing.service.active is None
    recorder.error = None  # plugged in again
    refusing.run(15)
    assert len(recorder.tried) == 5 and refusing.service.active.mode == "meeting"
    assert refusing.said.count(NO_MICROPHONE) == 1
    refusing.hang_up()
    assert refusing.service.active is None and len(refusing.meetings()) == 1


def test_another_reason_is_told_once_too(refusing) -> None:
    refusing.call(seconds=60)
    refusing.service.recorder.error = FfmpegMissing()
    refusing.run(60)
    refusing.service.recorder.error = REFUSED
    refusing.run(60)
    assert refusing.said == [NO_MICROPHONE, FfmpegMissing.title]
    assert [state["detail"] for state in refusing.shown] == ["Allow microphone", "Install ffmpeg"]


def test_an_error_worded_anew_each_time_is_one_reason(refusing) -> None:
    """ffmpeg's names an address in memory and the file, whose name is the time."""

    recorder = refusing.service.recorder
    for turn in range(20):
        recorder.error = AudioError(f"[in#0 @ 0x55d0a{turn:02x}] 2026-12-23_20-{turn}.wav: no")
        refusing.call(seconds=15)
    assert len(refusing.said) == 1
    for word in ("one", "two", "three", "four", "five"):
        recorder.error = AudioError(word)
        refusing.run(30)
    assert len(refusing.said) == callwatch.REASONS_TOLD


def test_the_next_call_is_told_again_and_tried_at_once(refusing) -> None:
    refusing.call(seconds=300)
    refusing.hang_up(30)
    before = len(refusing.service.recorder.tried)
    began = refusing.now
    refusing.call(seconds=30)
    assert refusing.said == [NO_MICROPHONE] * 2
    third = refusing.service.recorder.tried[before + 2]
    assert third - began <= 20


def test_waiting_for_a_dictation_or_an_update_is_silent_and_quick(refusing) -> None:
    refusing.service.recorder.error = None
    refusing.ask("start", mode="dictation")
    refusing.call(seconds=300)
    refusing.shown.clear()
    refusing.ask("stop")
    refusing.settle()
    refusing.service._held_until = time.monotonic() + 3600  # an update is about to restart it
    refusing.shown.clear()
    refusing.run(60)
    assert refusing.service.active is None
    assert refusing.shown == [] and "Something went wrong" not in refusing.said
    refusing.service._held_until = 0.0
    refusing.run(refusing.service.meeting_watcher.interval)  # the very next look
    assert refusing.service.active.mode == "meeting"


def test_a_recording_that_does_not_stop_is_told_once_and_tried_again(refusing, caplog) -> None:
    recorder = refusing.service.recorder
    recorder.error = None
    refusing.call()
    recorder.tried.clear()
    recorder.stuck = OSError("the device is stuck")
    refusing.hang_up(120)
    assert refusing.service.active is not None and len(recorder.tried) > 8
    assert refusing.said.count("Something went wrong") == 1 and _tracebacks(caplog) == 1
    recorder.stuck = None
    refusing.run(15)
    assert refusing.service.active is None and len(refusing.meetings()) == 1


@pytest.mark.parametrize(
    "request_",
    [
        {"command": "start", "mode": "dictation", "source": "hotkey"},
        {"command": "record_note", "mode": "note", "source": "hotkey"},
        {"command": "record_meeting"},  # the pill's Record
        {"command": "toggle"},
    ],
)
def test_a_recording_the_user_asked_for_that_cannot_start_shows_on_the_pill(
    refusing, request_
) -> None:
    """With notifications off nothing said so, and they spoke to nobody."""

    for _press in range(2):  # each time: they are waiting for it
        refusing.service._last_toggle_request = 0.0
        assert not refusing.service.handle(request_)["ok"]
    assert refusing.shown == [CANT] * 2 and refusing.said == [NO_MICROPHONE] * 2


def test_the_pill_does_not_say_cant_record_while_something_is_recorded(desk, monkeypatch) -> None:
    """An error after the recording began: it goes on, and the notification says what failed."""

    def broken(*_args, **_kwargs) -> None:
        raise OSError("the list of calls can't be written")

    desk.call()
    monkeypatch.setattr(desk.calls, "recording", broken)
    assert not desk.ask("record_meeting")["ok"]
    assert desk.service.active is not None and "Something went wrong" in desk.said
    assert "Can’t record" not in [state.get("message") for state in desk.shown]


def test_a_stop_that_waited_does_not_end_the_next_recording(desk, monkeypatch) -> None:
    desk.call()
    desk.ask("record_meeting")
    with monkeypatch.context() as patch:
        patch.setattr(desk.service, "begin", lambda _request: {"ok": False, "error": "no"})
        desk.hang_up()
    desk.ask("stop")  # the user was quicker, and records something else at once
    desk.ask("record_meeting")
    desk.run(30)
    assert desk.service.active is not None and len(desk.meetings()) == 1


def test_the_call_is_heard_from_the_recording_itself(desk) -> None:
    """Also with the live transcript off, which nothing measured before."""

    quiet = desk.service._call_is_quiet
    assert quiet() is None
    desk.ask("start", mode="dictation")
    assert quiet() is None
    desk.ask("stop")
    desk.ask("record_meeting")
    active = desk.service.active
    assert active.live is None and quiet() is False
    active.call_lost_noticed = True  # another output carries the call: its silence says nothing
    assert quiet() is None


def test_always_is_offered_after_the_second_offer_taken_and_then_records(desk) -> None:
    for taken in (1, 2):
        desk.call()
        assert desk.ask("record_meeting")["ok"]
        desk.run(20)
        desk.hang_up()
        assert desk.service.active is None  # it stops with the call
        desk.run(400)
        assert len(desk.offers("always_record")) == (taken == 2)
    assert desk.offers("always_record")[0]["message"] == "Zoom calls"
    assert desk.said.count("Always record Zoom calls?") == 1
    offers = len(desk.offers())
    desk.call()  # asked, not answered: still only offered
    assert desk.service.active is None and len(desk.offers()) == offers + 1
    desk.hang_up()
    assert desk.ask("always_record")["ok"]
    assert desk.service.config.behavior.always_record == "Zoom"
    desk.run(400)
    desk.call()
    assert desk.service.active and desk.service.active.mode == "meeting"
    desk.hang_up()
    desk.run(400)
    assert len(desk.offers("always_record")) == 1
    desk.call(MicUser(3, "com.tinyspeck.slackmacgap"))  # the others are still offered
    assert desk.service.active is None


def test_the_always_button_does_nothing_that_was_not_asked(desk) -> None:
    assert desk.ask("always_record")["ok"] is False
    assert desk.service.config.behavior.always_record == ""


def test_the_always_setting_takes_the_names_people_write(desk) -> None:
    done = desk.service._set_value("always_record", "zoom,  meet, Zoom")
    assert done["value"] == "Zoom, Google Meet"
    for wrong in ("FaceTime", "Zoomer"):
        with pytest.raises(ValueError):
            desk.service._set_value("always_record", wrong)
    assert desk.service._set_value("always_record", "")["value"] == ""


def test_off_is_off_whatever_is_always_recorded(tmp_path, monkeypatch) -> None:
    desk = Desk(tmp_path, monkeypatch, mode="off", always_record="Zoom")
    desk.call(seconds=60)
    assert desk.service.active is None and desk.shown == []
    assert desk.ask("status")["call_unrecorded"] is None


def test_a_browser_that_may_be_in_a_call_is_offered_and_never_recorded(
    tmp_path, monkeypatch
) -> None:
    desk = Desk(tmp_path, monkeypatch, mode="auto")
    desk.call(MicUser(2, "chrome", ("Inbox",), plays=True), seconds=60)
    assert desk.service.active is None
    assert [offer["message"] for offer in desk.offers()] == ["Chrome call"]


# ---- one call, one meeting


def _drop_and_return(desk: Desk, user: MicUser, monkeypatch) -> None:
    desk.call(user, 30)
    assert desk.service.active
    desk.hang_up()
    assert desk.service.active is None and len(desk.meetings()) == 1
    desk.call(user, 30)
    assert desk.service.active
    desk.hang_up()


def _join_only_when_told(monkeypatch) -> None:
    """The service joins on a thread of its own, whenever it finds the time."""

    idle = SimpleNamespace(start=lambda: None)
    monkeypatch.setattr(
        callwatch,
        "threading",
        SimpleNamespace(Thread=lambda **_kw: idle, Lock=threading.Lock, RLock=threading.RLock),
    )


def _joined(desk: Desk) -> None:
    """As the service does on its own thread, once nothing works on either."""

    desk.calls.join_waiting()


def test_a_meet_room_left_and_entered_again_is_one_meeting(tmp_path, monkeypatch) -> None:
    desk = Desk(tmp_path, monkeypatch, mode="zoom_meet")
    _join_only_when_told(monkeypatch)
    _drop_and_return(desk, MEET, monkeypatch)
    assert len(desk.calls.joins) == 1
    first, second = desk.calls.joins[0]
    desk.service._separating.add(second)
    _joined(desk)
    assert len(desk.meetings()) == 2  # its voices are being told apart: not now
    desk.service._separating.clear()
    _joined(desk)
    (row,) = desk.meetings()
    assert row["id"] == first and row["text"].count("hello new line world") == 2
    metadata = json.loads(row["metadata_json"])
    assert metadata["pauses"][0]["why"] == "call"
    assert metadata["call_ended"]["evidence"] == "sound"
    note = Path(row["note_path"]).read_text()
    assert note.count("hello") == 2
    # One recording and one note are left.
    assert len(list(Path(row["note_path"]).parent.glob("*.md"))) == 1
    assert Path(row["audio_path"]).exists()
    assert len(list(Path(row["audio_path"]).parent.glob("*.wav*"))) == 1
    assert "Joined with the part before it dropped" in desk.recent()[0]


def test_two_zoom_calls_in_a_row_stay_two_and_can_be_joined_by_hand(tmp_path, monkeypatch) -> None:
    """Back-to-back meetings start seconds apart and look the same."""

    desk = Desk(tmp_path, monkeypatch, mode="zoom_meet")
    _join_only_when_told(monkeypatch)
    _drop_and_return(desk, ZOOM, monkeypatch)
    assert desk.calls.joins == [] and len(desk.meetings()) == 2
    second, first = desk.meetings()
    assert json.loads(second["metadata_json"])["follows"]["id"] == first["id"]
    assert "follows" not in json.loads(first["metadata_json"])
    assert desk.ask("join_parts", transcript_id=first["id"])["ok"] is False
    kept = Path(second["note_path"])
    done = desk.ask("join_parts", transcript_id=second["id"])
    assert done["ok"] and done["transcript_id"] == first["id"]
    assert len(desk.meetings()) == 1
    assert kept.exists()  # joined by hand: they may have written in it


def test_two_rooms_of_meet_as_an_app_are_two_meetings(tmp_path, monkeypatch) -> None:
    """Every room of it was the room "meet", so the second call was joined onto the first."""

    desk = Desk(tmp_path, monkeypatch, mode="zoom_meet")
    _join_only_when_told(monkeypatch)
    app = "com.google.Chrome"
    for room in ("Weekly sync", "Design review"):
        desk.call(MicUser(2, app, (f"Google Meet - Meet - {room}",), "active"), 30)
        desk.hang_up()
    assert len(desk.meetings()) == 2 and desk.calls.joins == []


def test_a_join_that_a_quit_came_before_is_done_after_the_restart(tmp_path, monkeypatch) -> None:
    desk = Desk(tmp_path, monkeypatch, mode="zoom_meet")
    _join_only_when_told(monkeypatch)
    _drop_and_return(desk, MEET, monkeypatch)
    again = service(tmp_path, monkeypatch)
    assert again.calls.joins == desk.calls.joins != []
    again.calls.join_waiting()
    assert len(again.store.search(mode="meeting")) == 1


def test_a_join_that_cannot_be_done_leaves_both(tmp_path, monkeypatch) -> None:
    desk = Desk(tmp_path, monkeypatch, mode="zoom_meet")
    _join_only_when_told(monkeypatch)
    _drop_and_return(desk, MEET, monkeypatch)
    second = desk.meetings()[0]
    desk.service.store.update_text(second["id"], "Corrected by hand")
    _joined(desk)
    assert len(desk.meetings()) == 2 and desk.calls.joins == []
    follows = json.loads(desk.service.store.get(second["id"])["metadata_json"])["follows"]
    assert "same" not in follows  # not tried again at every start


def test_a_call_back_before_its_first_part_is_saved_is_one_meeting(tmp_path, monkeypatch) -> None:
    """The first part's last words were still being transcribed as the call came back, and the
    two stayed two meetings."""

    desk = Desk(tmp_path, monkeypatch, mode="zoom_meet")
    _join_only_when_told(monkeypatch)
    desk.call(MEET, 30)
    with desk.service._operation_lock:  # the first part can't be saved while it is held
        desk.hang_up(busy=True)
        assert desk.service.active is None and desk.meetings() == []
        desk.users = [MEET]
        desk.run(6, busy=True)
        assert desk.service.active
    desk.hang_up()
    second, first = desk.meetings()
    assert desk.calls.joins == [(first["id"], second["id"])]


def _private(desk: Desk) -> bool:
    """Whether what is recorded now is kept from assistants."""

    assert desk.service.active
    return desk.service.active.private


@pytest.mark.parametrize("user", [MEET, ZOOM])
def test_a_private_call_that_comes_back_is_private_from_its_first_word(
    tmp_path, monkeypatch, user
) -> None:
    """Its second part was not: assistants could read it as it was spoken, and, where only the
    user can say that the two are one call, from then on."""

    desk = Desk(tmp_path, monkeypatch, mode="zoom_meet")
    _join_only_when_told(monkeypatch)
    desk.call(user, 30)
    assert not _private(desk) and desk.service.set_private(True)["ok"]
    desk.hang_up()
    desk.call(user, 30)
    assert _private(desk)
    desk.hang_up()
    assert [json.loads(row["metadata_json"])["private"] for row in desk.meetings()] == [True] * 2


def test_a_private_call_back_before_its_first_part_is_saved_is_private(
    tmp_path, monkeypatch
) -> None:
    desk = Desk(tmp_path, monkeypatch, mode="zoom_meet")
    desk.call(MEET, 30)
    desk.service.set_private(True)
    with desk.service._operation_lock:  # the first part can't be saved while it is held
        desk.hang_up(busy=True)
        desk.users = [MEET]
        desk.run(6, busy=True)
        assert _private(desk)
    desk.hang_up()


def test_another_call_after_a_private_one_is_not_private(tmp_path, monkeypatch) -> None:
    desk = Desk(tmp_path, monkeypatch, mode="zoom_meet")
    desk.call(MEET, 30)
    desk.service.set_private(True)
    desk.hang_up()
    desk.call(ZOOM, 30)  # in another app
    assert not _private(desk)
    desk.hang_up()
    desk.run(joining.SAME_WITHIN + 10)
    desk.call(MEET, 30)  # long after
    assert not _private(desk)
    desk.hang_up()


@pytest.mark.parametrize("mode", ["note", "command"])
def test_a_call_that_starts_during_a_note_is_recorded_when_it_ends(
    tmp_path, monkeypatch, mode
) -> None:
    """Only a dictation was waited for: after a voice note the call was neither recorded nor
    offered."""

    desk = Desk(tmp_path, monkeypatch, mode="zoom_meet")
    assert desk.ask("start", mode=mode)["ok"]
    desk.call(seconds=20)
    desk.ask("cancel")
    desk.settle()
    desk.run(6)
    assert desk.service.active is not None and desk.service.active.mode == "meeting"


def test_a_call_whose_recording_the_user_stopped_is_not_recorded_once_it_has_a_name(
    tmp_path, monkeypatch
) -> None:
    """A browser that may be in a call was offered and recorded, and stopped by the user. With
    the call's tab in front again Talkies recorded it by itself."""

    desk = Desk(tmp_path, monkeypatch, mode="zoom_meet")
    desk.call(MicUser(2, "chrome", ("Inbox",), plays=True), 60)
    assert len(desk.offers()) == 1 and desk.ask("record_meeting")["ok"]
    desk.run(10)
    desk.ask("stop")
    desk.settle()
    desk.call(MEET, 30)  # the call's tab comes to the front
    assert desk.service.active is None
    desk.hang_up()
    assert len(desk.meetings()) == 1 and desk.recent()[0].startswith("you recorded it")
