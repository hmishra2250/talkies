"""A call whose side goes silent, or is from its start: the recording goes on, and nobody's words
are put in the user's mouth. Made-up calls, lines and sound only."""

from __future__ import annotations

import io
import json
import wave
from types import SimpleNamespace

import numpy as np
import pytest
from test_callwatch import Desk

from talkies import (
    chat,
    companion,
    diarize,
    joining,
    live_speakers,
    mcp,
    meeting_recall,
    outcomes,
    proof,
)
from talkies.call_signs import CallSigns, View
from talkies.daemon import _carry_voices
from talkies.live import LiveTranscript, speaker_label
from talkies.live_speakers import LiveSpeakers, Recording
from talkies.meetings import MeetingWatcher, MicUser

RATE = 16000

ZOOM = MicUser(1, "us.zoom.xos")
MUTED = MicUser(1, "us.zoom.xos", muted=True)  # how a Mac shows Zoom without the microphone


# ---- the recording goes on -------------------------------------------------------------------


def zoom_desk(tmp_path, monkeypatch, mode: str) -> Desk:
    """In a Zoom call and recording it, the others heard so far."""

    desk = Desk(tmp_path, monkeypatch, mode)
    desk.quiet = False
    signs = CallSigns(
        users=lambda: desk.users,
        view=lambda _call: desk.view,
        quiet=lambda: desk.quiet if desk.service.active else None,
        clock=lambda: desk.now,
    )
    desk.service.meeting_watcher = MeetingWatcher.with_signs(signs, clock=lambda: desk.now)
    monkeypatch.setattr(
        "talkies.meetings.still_recording", lambda _call: any(not u.muted for u in desk.users)
    )
    desk.view = View(window=True, playing=True)
    desk.call(ZOOM)
    if mode == "notify":
        assert desk.ask("record_meeting")["ok"]
    desk.run(60)
    return desk


@pytest.mark.parametrize("mode", ["notify", "auto"])
@pytest.mark.parametrize("playing", [True, False])
@pytest.mark.parametrize("users", [[MUTED], []])
def test_muted_in_a_silent_call_the_recording_goes_on_until_the_call_ends(
    tmp_path, monkeypatch, mode, playing, users
) -> None:
    """It stopped after 15 s, or 2 minutes, and was offered or begun again every 17 s."""

    desk = zoom_desk(tmp_path, monkeypatch, mode)
    recording, offers = desk.service.active, len(desk.offers())
    desk.users, desk.view, desk.quiet = users, View(window=True, playing=playing), True
    desk.run(900)
    assert desk.service.active is recording
    assert desk.meetings() == [] and len(desk.offers()) == offers
    # Its window closes: that is the end, and at once.
    desk.users, desk.view = [], View(window=False, playing=playing)
    desk.run(6)
    assert desk.service.active is None and len(desk.meetings()) == 1
    desk.run(60)
    assert len(desk.offers()) == offers


def test_a_silent_call_whose_app_quits_is_over_at_once(tmp_path, monkeypatch) -> None:
    desk = zoom_desk(tmp_path, monkeypatch, "auto")
    desk.users, desk.view, desk.quiet = [], View(window=True, playing=True), True
    desk.run(300)
    desk.view = View(alive=False)
    desk.run(3)
    assert desk.service.active is None and len(desk.meetings()) == 1


# ---- a call silent from its start ------------------------------------------------------------


def sound(*parts: tuple[float, bool, bool]) -> np.ndarray:
    """(seconds, whether the microphone hears speech, whether the call does) as stereo frames.
    A silent microphone still hears the room; a silent call is exact zeros."""

    rng = np.random.default_rng(1)
    frames = []
    for seconds, mic, call in parts:
        count = int(seconds * RATE)
        left = rng.normal(0, 0.1 if mic else 0.0003, count)
        right = rng.normal(0, 0.1, count) if call else np.zeros(count)
        frames.append(np.stack([left, right], axis=1))
    return (np.clip(np.concatenate(frames), -1, 1) * 32767).astype("<i2")


def write(path, frames: np.ndarray) -> None:
    with wave.open(str(path), "wb") as out:
        out.setnchannels(2)
        out.setsampwidth(2)
        out.setframerate(RATE)
        out.writeframes(frames.tobytes())


def words(mono) -> list[tuple]:
    """Two words for each second with speech in it."""

    seconds = [mono[at : at + RATE] for at in range(0, len(mono) - RATE + 1, RATE)]
    loud = [at for at, one in enumerate(seconds) if float((one**2).mean()) ** 0.5 > 0.01]
    return [(float(at), at + 1.0, "two words", [float(at), at + 0.5]) for at in loud]


def follow(path) -> LiveTranscript:
    return LiveTranscript(path, words, read_seconds=2.0)


def finished(live: LiveTranscript) -> list:
    while live.unread():
        live.step()
    return live.finish()


def test_a_call_silent_from_its_start_is_not_the_user_talking(tmp_path) -> None:
    write(tmp_path / "call.wav", sound((60, True, False)))
    live = follow(tmp_path / "call.wav")
    live.call_began(0.0)
    lines = finished(live)
    assert {line.speaker for line in lines if line.start < 11} == {"you"}
    assert {line.speaker for line in lines if line.start >= 12} == {"mic"}
    assert live.remote_silent() and live.remote_silent_seconds() == pytest.approx(60)


def test_a_meeting_in_a_room_stays_the_users(tmp_path) -> None:
    write(tmp_path / "room.wav", sound((60, True, False)))
    live = follow(tmp_path / "room.wav")
    assert {line.speaker for line in finished(live)} == {"you"}
    assert not live.remote_silent() and live.remote_silent_seconds() == 0


def test_a_call_that_begins_later_says_nothing_of_the_time_before_it(tmp_path) -> None:
    write(tmp_path / "late.wav", sound((60, True, False)))
    live = follow(tmp_path / "late.wav")
    live.step()  # two seconds in, the silence has begun
    live.call_began(30.0)
    lines = finished(live)
    assert {line.speaker for line in lines if line.start < 41} == {"you"}
    assert {line.speaker for line in lines if line.start >= 42} == {"mic"}


def test_waiting_alone_for_the_others_is_no_warning(tmp_path) -> None:
    write(tmp_path / "early.wav", sound((30, False, False), (10, True, False), (5, False, False)))
    live = follow(tmp_path / "early.wav")
    live.call_began(0.0)
    finished(live)
    assert not live.remote_silent()  # the user said a few words to somebody at home


@pytest.mark.parametrize("known", [None, 0.0, 9.0])
def test_the_voices_are_listened_for_where_the_lines_say_mic(tmp_path, known) -> None:
    """Both processes follow the same recording, across a pause (a second of silence)."""

    path = tmp_path / "both.wav"
    heard = (5, False, True) if known is None else (5, True, False)
    write(path, sound(heard, (8, True, False), (1, False, False), (20, True, False), (3, 1, 1)))
    live, recording = follow(path), Recording(path, 1)
    if known is not None:
        live.call_began(known)
        recording.call_began(known)
    live.end_part(13.0)
    lines = finished(live)
    recording.new()
    gaps = [[round(at * RATE) for at in gap] for gap in live._remote_gaps]
    assert recording._swapped == gaps and len(gaps) == 1
    begin = gaps[0][0] / RATE
    assert {ln.speaker for ln in lines if begin <= ln.start < 34} == {"mic"}
    assert {ln.speaker for ln in lines if 5 <= ln.start < begin} == {"you"}
    assert np.abs(recording[gaps[0][0] : gaps[0][1]]).max() > 0.1  # the microphone's


def test_the_process_is_told_of_the_call(monkeypatch, tmp_path) -> None:
    written = io.StringIO()
    speakers = LiveSpeakers(tmp_path / "call.wav")
    speakers.call_began(0.0)  # not started: nothing to tell
    speakers._child = SimpleNamespace(stdin=written)
    speakers.call_began(0.0)
    speakers.call_began(12.5)
    told = []

    def listen(_path, _channel, _say, stopped, *, calls, **_more) -> None:
        assert stopped.wait(5)  # its input has ended
        told.extend(calls)

    monkeypatch.setattr(live_speakers, "listen", listen)
    monkeypatch.setattr("sys.stdin", io.StringIO(written.getvalue()))
    assert live_speakers.main([str(tmp_path / "call.wav")]) == 0
    assert told == [0.0, 12.5]
    written.close()
    speakers.call_began(1.0)  # its process has ended: no error


class Following:
    def __init__(self) -> None:
        self.calls: list[float] = []

    def call_began(self, at: float) -> None:
        self.calls.append(at)

    def __getattr__(self, name):
        raise AttributeError(name)


def test_what_follows_a_recording_hears_of_its_call(tmp_path, monkeypatch) -> None:
    desk = Desk(tmp_path, monkeypatch)
    following = Following()
    began = desk.calls.began

    def with_live(active, call) -> None:
        active.live = following
        began(active, call)
        active.live = None

    monkeypatch.setattr(desk.calls, "began", with_live)
    desk.call(ZOOM)
    assert desk.ask("record_meeting")["ok"]
    assert len(following.calls) == 1


def test_a_call_that_begins_during_the_recording_is_told_too(tmp_path, monkeypatch) -> None:
    desk = Desk(tmp_path, monkeypatch, "auto")
    assert desk.ask("record_meeting")["ok"]
    active, following = desk.service.active, Following()
    desk.calls.on_during(
        SimpleNamespace(mode="note", path=active.path, live=following), SimpleNamespace(guess=False)
    )
    desk.calls.on_during(
        SimpleNamespace(mode="meeting", path=active.path, live=following),
        SimpleNamespace(guess=True),
    )
    assert following.calls == []  # a voice note, and a browser that only may be in a call
    seen = []
    monkeypatch.setattr(desk.calls, "on_during", lambda one, call: seen.append((one, call.app)))
    desk.call(ZOOM)
    assert seen == [(active, "Zoom")]


# ---- transcribed again -------------------------------------------------------------------------


def line(start: float, end: float, speaker: str, **more) -> dict:
    return {"start": start, "end": end, "text": "said", "speaker": speaker, **more}


@pytest.mark.parametrize("now", ["mic", "you"])
def test_transcribed_again_the_microphones_lines_keep_who_said_them(now) -> None:
    """``now``: as the new transcript has them, "you" where it can't know that a call was on."""

    before = [
        line(0, 8, "them", voice="them-1"),
        line(20, 28, "you", voice="room-1", heard="mic"),
        line(30, 38, "you", heard="mic"),  # the user
        line(40, 48, "them", voice="them-1", heard="mic"),
        line(50, 58, "mic"),
    ]
    again = [line(0, 8, "them"), *(line(at, at + 8, now) for at in (20, 30, 40, 50))]
    assert _carry_voices(again, before) == before


def test_a_line_over_two_people_on_the_microphone_is_nobodys() -> None:
    before = [line(0, 4, "you", heard="mic"), line(4, 8, "you", voice="room-1", heard="mic")]
    assert _carry_voices([line(0, 8, "you")], before) == [line(0, 8, "mic")]
    # The user's own lines, heard while the call was too, are nobody else's.
    assert _carry_voices([line(0, 8, "you")], [line(0, 8, "you")]) == [line(0, 8, "you")]


def test_voices_are_told_apart_where_only_the_microphone_heard_them(tmp_path, monkeypatch) -> None:
    service = Desk(tmp_path, monkeypatch).service
    monkeypatch.setattr("talkies.diarize.available", lambda **_how: True)
    monkeypatch.setattr(service, "_your_voice_known", lambda: False)
    assert service._can_separate_voices([line(0, 8, "you"), line(20, 28, "mic")])
    assert service._can_separate_voices([line(20, 28, "you", voice="room-1", heard="mic")])
    assert not service._can_separate_voices([line(0, 8, "you")])


# ---- "Mic" may be the user ---------------------------------------------------------------------

TASK = "I'll send the migration runbook to finance on Friday."


def meeting(*lines: tuple[str, str], summary: str = "") -> dict:
    segments = [
        {"start": at * 10.0, "end": at * 10.0 + 6, "text": text, "speaker": speaker}
        for at, (speaker, text) in enumerate(lines)
    ]
    metadata = {"segments": segments, **({"summary": summary} if summary else {})}
    return {
        "id": 1,
        "mode": "meeting",
        "text": "x",
        "edited_at": None,
        "metadata_json": json.dumps(metadata),
    }


def proved(*lines: tuple[str, str]) -> proof.Proof:
    summary = "## Next steps\n- [ ] You: send the migration runbook to finance on Friday\n"
    return proof.of_meeting(meeting(("them", "Good morning."), *lines, summary=summary))[0].proof


def test_a_promise_into_the_microphone_alone_may_be_the_users() -> None:
    sure, unsure = proved(("you", TASK)), proved(("mic", TASK))
    assert sure.places and sure.sure
    assert unsure.places and not unsure.sure  # shown, as one to check
    assert unsure.places[0].speaker == "Mic"


def test_a_promise_of_the_others_is_still_not_the_users() -> None:
    assert not proved(("them", TASK)).places
    assert not proved(("mic", "I'll be right back."), ("them", TASK)).places


def test_a_to_do_of_mic_is_not_somebody_elses() -> None:
    assert meeting_recall.whose("Mic: send the deck", set(), set()) == meeting_recall.NOBODY
    assert meeting_recall.whose("Priya: send the deck", set(), set()) == meeting_recall.OTHERS
    assert meeting_recall.whose("Mic and Priya: send it", set(), set()) == meeting_recall.OTHERS
    for speaker, yours in (("you", True), ("mic", True), ("them", False)):
        row = meeting((speaker, TASK))
        found = outcomes.find(row, outcomes.load_metadata(row), {}, outcomes.ACTIONS)
        assert [mcp._is_yours(item, set(), set()) for item in found.items] == [yours]


def test_assistants_are_told_who_mic_is() -> None:
    def told(speaker: str) -> tuple[str, str]:
        lines = json.loads(meeting(("them", "Hello."), (speaker, TASK))["metadata_json"])[
            "segments"
        ]
        view = chat.MeetingView(title="Sync", started_at=None, live=False, segments=lines)
        return companion.build_context(lines, started_at=None).text, chat._header(view)

    for text in told("mic"):
        assert '"Mic" is whoever' in text and "perhaps somebody else" in text
    for text in told("you"):
        assert "Mic" not in text and "Speaker unclear" not in text
    lines = [{"start": 0, "end": 4, "text": TASK, "speaker": "them", "attribution": "overlap"}]
    view = chat.MeetingView(title="Sync", started_at=None, live=False, segments=lines)
    for text in (companion.build_context(lines, started_at=None).text, chat._header(view)):
        assert '"Overlapping voices" and "Speaker unclear" are not names' in text


# ---- who the microphone heard ------------------------------------------------------------------

ANA, PRIYA, USER = [1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]


def voices_of(*prints: list[float]) -> dict:
    """What ``separate`` finds: each voice speaking eight seconds, from 20 s on."""

    return {
        "turns": [[20 + at * 10, 28 + at * 10, at + 1] for at in range(len(prints))],
        "voices": {str(at + 1): {"seconds": 8, "embedding": one} for at, one in enumerate(prints)},
    }


def test_one_caller_alone_on_the_microphone_is_known_by_voice() -> None:
    call = {"them-1": {"name": "Priya", "embedding": PRIYA}}
    lines, new = diarize.label_only_mic([line(20, 28, "mic")], voices_of(PRIYA), None, call)
    assert lines == [line(20, 28, "them", voice="them-1", heard="mic")] and new == {}
    lines, new = diarize.label_only_mic([line(20, 28, "mic")], voices_of(ANA), None, call)
    assert lines == [line(20, 28, "mic")] and new == {}  # anybody, the user too


def test_a_microphone_that_could_not_be_told_apart_puts_no_words_in_a_callers_mouth(
    tmp_path, monkeypatch
) -> None:
    service = Desk(tmp_path, monkeypatch).service
    kept = [
        line(0, 8, "them", voice="them-1"),
        line(20, 28, "them", voice="them-1", heard="mic"),
        line(30, 38, "you", voice="room-1", heard="mic"),
        line(40, 48, "you", heard="mic"),
    ]
    voices = {"them-1": {"name": "Priya", "embedding": PRIYA}, "room-1": {"name": "Ana"}}
    item = service.store.save(
        mode="meeting",
        text="x",
        audio_path=None,
        note_path=None,
        metadata={"segments": kept, "voices": voices},
    )
    found = {"turns": [[0, 8, 1]], "voices": {"1": {"seconds": 8, "embedding": PRIYA}}}
    assert service._label_voices(item, found, None, USER, 0.0)["ok"]
    saved = json.loads(service.store.get(item)["metadata_json"])
    assert saved["segments"] == [kept[0], line(20, 28, "mic"), *kept[2:]]
    assert {key: value["name"] for key, value in saved["voices"].items()} == {
        "them-1": "Priya",
        "room-1": "Ana",
    }


def live_lines(speakers: LiveSpeakers, *columns: int) -> list[str | None]:
    lines = [
        line(at * 10, at * 10 + 8, "mic", voice=f"mic-{one}") for at, one in enumerate(columns)
    ]
    talk = dict.fromkeys(columns, 8.0)
    return [one.get("voice") for one in speakers._only_mic(lines, talk)]


def test_a_name_typed_live_never_passes_to_somebody_else(tmp_path) -> None:
    speakers = LiveSpeakers(tmp_path / "call.wav")
    assert live_lines(speakers, 1, 2) == ["them-1", "them-2"]
    assert speakers.name("them-2", "Me")
    speakers.you, speakers.prints = USER, {2: USER}  # heard enough of: it is the user
    assert live_lines(speakers, 1, 2, 3) == ["them-1", None, "them-3"]
    assert speakers.name("them-3", "Priya")
    # The call is heard again, and Priya on it: the same voice, with its name.
    speakers._probs = [np.zeros((1000, 8), np.float32)]
    speakers._probs[0][:, 2], speakers._frames, speakers.steps = 0.9, 1000, 1
    lines, voices = speakers.label([line(1, 9, "them")])
    assert lines[0]["voice"] == "them-3" and voices["them-3"]["name"] == "Priya"


def test_a_name_typed_for_the_microphones_voice_is_kept_when_it_is_a_caller() -> None:
    live = [line(20, 28, "you", voice="room-1", heard="mic")]
    after = [line(20, 28, "them", voice="them-1", heard="mic")]
    typed = {"room-1": {"name": "Priya", "live": True}}
    voices, carried = live_speakers.carry_live_names(after, {"them-1": {"name": None}}, live, typed)
    assert voices["them-1"]["name"] == "Priya" and carried == {"them-1"}
    # Another side at the same time is still another person.
    over = [line(20, 28, "them", voice="them-1")]
    assert not live_speakers.carry_live_names(over, {"them-1": {"name": None}}, live, typed)[1]


# ---- pauses, and two parts joined --------------------------------------------------------------


@pytest.mark.parametrize("paused", [False, True])
def test_a_word_after_a_pause_is_not_given_to_who_spoke_before_it(tmp_path, paused) -> None:
    path = tmp_path / "pause.wav"
    write(path, sound((6, True, False), (4, True, True)))  # the user, then both at once

    def heard(mono) -> list[tuple]:
        if len(mono) > 5 * RATE:
            return [(0.0, 5.9, "one two three four five six", [0.0, 1.0, 2.0, 3.0, 4.0, 5.0])]
        return [(0.5, 1.0, "yes", [0.5])]

    live = LiveTranscript(path, heard, chunk_seconds=6, max_chunk_seconds=6)
    if paused:
        live.end_part(6.0)
    live._cut_point = lambda _mono: 6 * RATE
    lines = [(one.text, one.speaker) for one in finished(live)]
    assert lines[0][1] == "you" and lines[1] == ("yes", None if paused else "you")


def test_a_silent_call_joined_to_the_part_before_keeps_who_spoke() -> None:
    one = {
        "segments": [line(0, 8, "them", voice="them-1")],
        "voices": {"them-1": {"name": "Priya", "embedding": PRIYA, "seconds": 8}},
    }
    two = {
        "segments": [
            line(0, 8, "them", voice="them-2", heard="mic"),
            line(10, 18, "you", voice="room-1", heard="mic"),
            line(20, 28, "you", heard="mic"),
            line(30, 38, "mic"),
        ],
        "voices": {
            "them-2": {"name": None, "embedding": PRIYA, "seconds": 8},
            "room-1": {"name": "Ana", "embedding": ANA, "seconds": 8},
        },
    }
    whole = joining.merged(one, two, at=9.0, gap={"seconds": 5.0})
    said = [(speaker_label(each, whole["voices"]), each.get("heard")) for each in whole["segments"]]
    assert said == [
        ("Priya", None), ("Priya", "mic"), ("Ana", "mic"), ("You", "mic"), ("Mic", None)
    ]  # fmt: skip
    # Told apart again, or transcribed again, they can still be told from the call's own lines.
    again = diarize.as_heard(whole["segments"])
    assert [each["speaker"] for each in again] == ["them", "mic", "mic", "mic", "mic"]


def test_voices_known_from_a_silent_call_survive_a_microphone_that_fails(
    tmp_path, monkeypatch
) -> None:
    service = Desk(tmp_path, monkeypatch).service
    kept = [line(0, 8, "them", voice="them-1"), line(20, 28, "them", voice="them-2", heard="mic")]
    voices = {"them-1": {"name": "Priya", "embedding": PRIYA}, "them-2": {"name": "Ana"}}
    item = service.store.save(
        mode="meeting",
        text="x",
        audio_path=None,
        note_path=None,
        metadata={"segments": kept, "voices": voices},
    )
    monkeypatch.setattr(service, "_your_voice", lambda: USER)
    found = {1: {"turns": [[0, 8, 1]], "voices": {}}, 0: RuntimeError("no memory")}
    monkeypatch.setattr("talkies.diarize.run_channels", lambda *_a, **_k: found)
    assert not service._separate_voices(item, tmp_path / "call.wav")["ok"]
    saved = json.loads(service.store.get(item)["metadata_json"])
    assert (saved["segments"], saved["voices"]) == (kept, voices)
    assert saved["voices_status"] == "failed"


def test_a_name_typed_live_stays_with_most_of_that_person() -> None:
    """Priya on the call, then as long on the microphone alone, where her voice is told from the
    one on the call after the meeting: the name is on the first of the two."""

    live = [
        line(0, 40, "them", voice="them-1"),
        line(60, 100, "them", voice="them-1", heard="mic"),
    ]
    after = [live[0], {**live[1], "voice": "them-2"}]
    typed = {"them-1": {"name": "Priya", "live": True}}
    found = {"them-1": {"name": None}, "them-2": {"name": None}}
    voices, carried = live_speakers.carry_live_names(after, found, live, typed)
    assert voices["them-1"]["name"] == "Priya" and carried == {"them-1"}


def test_people_in_the_room_stay_when_the_users_voice_is_no_longer_known(
    tmp_path, monkeypatch
) -> None:
    service = Desk(tmp_path, monkeypatch).service
    service.config.behavior.remember_voices = True  # match the saved meeting’s voiceprints
    kept = [
        line(0, 8, "you"),
        line(10, 18, "you", voice="room-1"),
        line(20, 28, "them", voice="them-1"),
        line(40, 48, "mic"),
        line(50, 58, "mic"),
    ]
    voices = {
        "them-1": {"name": "Priya", "embedding": PRIYA},
        "room-1": {"name": "Ana", "embedding": ANA},
    }
    item = service.store.save(
        mode="meeting",
        text="x",
        audio_path=None,
        note_path=None,
        metadata={"segments": kept, "voices": voices},
    )
    call = {"turns": [[20, 28, 1]], "voices": {"1": {"seconds": 8, "embedding": PRIYA}}}
    room = {
        "turns": [[0, 8, 1], [10, 18, 2], [40, 48, 2], [50, 58, 1]],
        "voices": {
            "1": {"seconds": 16, "embedding": USER},
            "2": {"seconds": 16, "embedding": ANA},
        },
    }
    assert service._label_voices(item, call, room, None, 0.0)["ok"]
    saved = json.loads(service.store.get(item)["metadata_json"])
    said = [speaker_label(each, saved["voices"]) for each in saved["segments"]]
    assert said == ["You", "Ana", "Priya", "Ana", "Speaker 2"]


def test_a_part_of_the_meeting_does_not_make_somebody_else_the_user(tmp_path) -> None:
    speakers = LiveSpeakers(tmp_path / "call.wav")
    alike = [0.0, 0.84, 0.54]  # a little like the user
    speakers.you, speakers.prints = USER, {1: USER, 2: alike}
    assert live_lines(speakers, 1, 2) == [None, "them-1"]
    assert speakers.name("them-1", "Priya")
    assert live_lines(speakers, 2) == ["them-1"]  # "the last five minutes"
    assert speakers.names == {"them-1": "Priya"}


def test_a_cough_makes_no_second_person_live(tmp_path) -> None:
    speakers = LiveSpeakers(tmp_path / "call.wav")
    lines = [line(0, 60, "mic", voice="mic-1"), line(61, 62, "mic", voice="mic-2")]
    said = speakers._only_mic(lines, {1: 60.0, 2: 1.0})
    assert [(one["speaker"], one.get("voice")) for one in said] == [("mic", None)] * 2


@pytest.mark.parametrize(
    ("speaker", "more"),
    [
        ("them", {"voice": "them-1", "voice_corrected": True}),
        ("you", {"voice_corrected": True}),
        ("you", {"voice": "room-1", "voice_corrected": True}),
        ("them", {"attribution": "overlap"}),
        ("you", {"attribution": "uncertain"}),
    ],
)
def test_transcribed_again_a_line_keeps_what_the_user_or_nobody_could_say_of_it(speaker, more):
    before = [line(0, 8, speaker, **more), line(8, 12, speaker, voice="them-2")]
    [same] = _carry_voices([line(0, 8.5, speaker)], before)
    assert same == line(0, 8.5, speaker, **more)
    # Not where that line is only a small part of the new one.
    [other] = _carry_voices([line(6, 12, speaker)], before)
    assert other == line(6, 12, speaker, voice="them-2")


def test_transcribed_again_the_microphones_corrected_and_unclear_lines_stay_so() -> None:
    before = [
        line(0, 8, "you", heard="mic", voice_corrected=True),
        line(8, 16, "mic", attribution="overlap"),
    ]
    assert _carry_voices([line(0, 8, "you"), line(8, 16, "you")], before) == before


def test_a_speaker_chosen_by_the_user_outlasts_a_new_transcript_and_analysis() -> None:
    from talkies import diarize, passage_edit

    before = [line(0, 8, "them", voice="them-1", voice_corrected=True)]
    again = _carry_voices([line(0, 8, "them")], before)
    turns = {"turns": [[0, 8, 5]], "voices": {"5": {"seconds": 8, "embedding": [0, 1]}}}
    lines, voices = diarize.label(passage_edit.for_analysis(again), turns)
    previous = {"them-1": {"name": "Priya", "embedding": [1, 0]}}
    lines, voices, _named = passage_edit.keep_voices(again, lines, voices, previous)
    assert lines == before and voices == previous
