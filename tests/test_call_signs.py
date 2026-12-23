"""When a call is over, and when it only looks like it (call_signs.py)."""

from __future__ import annotations

import json
import os
import struct
import time
import wave

import pytest

from talkies import call_signs, meetings
from talkies.call_signs import CallSigns, View
from talkies.meetings import MeetingSignal, MeetingWatcher, MicUser

ZOOM = MicUser(77, "zoom")
MEET = MicUser(11, "chrome", ("Meet - Weekly sync - Google Chrome",))
OTHER_TAB = MicUser(11, "chrome", ("Inbox (3) - Mail - Google Chrome",), plays=True)


class Desk:
    """A computer with one app on it, whose microphone and looks the test sets."""

    def __init__(self, monkeypatch, *users: MicUser, macos: bool = False) -> None:
        self.now = 0.0
        self.users = list(users)
        self.view = View(window=None, playing=True)
        self.quiet: bool | None = False
        monkeypatch.setattr(call_signs, "IS_MACOS", macos)
        # The cheap look between whole ones: the same microphone.
        monkeypatch.setattr(
            meetings,
            "still_recording",
            lambda call: any(u.pid == call.pid and not u.muted for u in self.users),
        )
        self.signs = CallSigns(
            users=lambda: self.users,
            view=lambda _call: self.view,
            quiet=lambda: self.quiet,
            clock=lambda: self.now,
        )
        self.watcher = MeetingWatcher.with_signs(self.signs, clock=lambda: self.now)
        self.events: list[tuple[float, str, str]] = []

    def run(self, seconds: float) -> None:
        """Poll as the service does, for ``seconds``."""

        until = self.now + seconds
        while self.now < until:
            event = self.watcher.poll()
            if event is not None:
                self.events.append((self.now, event.kind, event.evidence))
            self.now += self.watcher.interval

    def ended_after(self, since: float) -> tuple[float, str]:
        at, kind, evidence = self.events[-1]
        assert kind == "ended", self.events
        return at - since, evidence


def in_call(monkeypatch, user: MicUser, **kw) -> Desk:
    desk = Desk(monkeypatch, user, **kw)
    desk.run(12)
    assert [kind for _at, kind, _why in desk.events] == ["started"]
    return desk


@pytest.mark.parametrize(
    ("view", "evidence"),
    [
        (View(alive=False), "closed"),
        (View(page="ended"), "left"),
        (View(page="prejoin"), "left"),
        (View(window=False, playing=True), "window"),
        (View(window=None, playing=False), "sound"),
    ],
)
def test_a_sure_sign_ends_the_call_within_about_three_seconds(monkeypatch, view, evidence) -> None:
    desk = Desk(monkeypatch, ZOOM)
    desk.view = View(window=True, playing=True)
    desk.run(12)
    hung_up = desk.now
    desk.users, desk.view = [], view
    desk.quiet = None if view.playing else False  # a title counts when nothing is heard
    desk.run(10)
    seconds, why = desk.ended_after(hung_up)
    assert why == evidence and seconds <= 4.0  # the 2 s it must hold, and one look a second


def test_the_microphone_let_go_alone_keeps_the_long_wait(monkeypatch) -> None:
    desk = in_call(monkeypatch, ZOOM)
    since = desk.now
    desk.users, desk.view = [], View()  # nothing else can be told
    desk.run(25)
    seconds, why = desk.ended_after(since)
    assert why == "microphone" and 15.0 <= seconds <= 17.0


def test_a_muted_call_goes_on_while_the_others_are_heard(monkeypatch) -> None:
    """An app that lets go of the microphone on mute looked like a call that ended."""

    desk = in_call(monkeypatch, ZOOM)
    desk.users = []  # muted: no microphone, and the call still plays
    desk.run(900)
    assert len(desk.events) == 1
    desk.users = [ZOOM]
    desk.run(30)
    assert len(desk.events) == 1


def _sharing_muted(monkeypatch) -> Desk:
    """Zoom, muted (it let the microphone go), its "Zoom Meeting" title gone while a screen is
    shared, and the others still talking."""

    desk = Desk(monkeypatch, ZOOM)
    desk.view = View(window=True, playing=True)
    desk.run(12)
    desk.users, desk.view, desk.quiet = [], View(window=False, playing=True), False
    return desk


def test_a_call_that_is_heard_goes_on_whatever_its_window_says(monkeypatch) -> None:
    """The missing title won over the sound, and the recording stopped in the middle."""

    desk = _sharing_muted(monkeypatch)
    desk.run(3600)
    assert [kind for _at, kind, _why in desk.events] == ["started"]
    desk.view = View(window=True, playing=True)
    desk.users = [ZOOM]
    desk.run(30)
    assert len(desk.events) == 1


def test_a_missing_window_ends_the_call_once_nothing_is_heard(monkeypatch) -> None:
    desk = _sharing_muted(monkeypatch)
    desk.run(600)
    silent, desk.quiet = desk.now, True
    desk.run(10)
    seconds, why = desk.ended_after(silent)
    assert why == "window" and 0 < seconds <= 4.0


def test_a_heard_call_that_really_ends_does_so_within_about_three_seconds(monkeypatch) -> None:
    """The recording's last seconds still hold the others' words: the app plays no more."""

    desk = _sharing_muted(monkeypatch)
    desk.run(600)
    hung_up, desk.view = desk.now, View(window=False, playing=False)
    desk.run(10)
    seconds, why = desk.ended_after(hung_up)
    assert why == "window" and 0 < seconds <= 4.0


def test_a_title_ends_nothing_heard_when_the_app_cannot_be_asked(monkeypatch) -> None:
    """Whether it plays is unknown: then it is the microphone's long wait, not the title's."""

    desk = _sharing_muted(monkeypatch)
    since, desk.view = desk.now, View(window=False, playing=None)
    desk.run(30)
    seconds, why = desk.ended_after(since)
    assert why == "microphone" and seconds >= 15.0


def test_an_app_that_keeps_the_speakers_after_a_call_does_not_keep_it_going(monkeypatch) -> None:
    desk = in_call(monkeypatch, ZOOM)
    since = desk.now
    desk.users, desk.quiet = [], True
    desk.run(200)
    seconds, _why = desk.ended_after(since)
    assert 120 <= seconds <= 140


def test_alone_and_muted_in_an_open_meeting_window_is_still_a_call(monkeypatch) -> None:
    desk = Desk(monkeypatch, ZOOM)
    desk.view = View(window=True, playing=True)
    desk.run(12)
    desk.users, desk.view = [], View(window=True, playing=False)
    assert "sound" not in desk.signs.over(desk.watcher.current)


def test_a_headset_connecting_does_not_end_the_call(monkeypatch) -> None:
    """The microphone and the sound both stop for a moment while the devices change."""

    desk = in_call(monkeypatch, ZOOM)
    desk.users, desk.view = [], View(playing=False)
    desk.run(1.5)
    desk.users, desk.view = [ZOOM], View(playing=True)
    desk.run(30)
    assert len(desk.events) == 1


def test_a_call_back_moments_after_it_seemed_over_is_recorded_at_once(monkeypatch) -> None:
    desk = in_call(monkeypatch, ZOOM)
    desk.users, desk.view = [], View(playing=False)
    desk.run(5)
    assert desk.events[-1][1] == "ended"
    desk.users, desk.view = [ZOOM], View(playing=True)
    back = desk.now
    desk.run(5)
    at, kind, _why = desk.events[-1]
    assert kind == "started" and at - back <= 4.0  # against 6 s and more for a new call


def test_a_meet_tab_sent_to_the_back_before_it_counts_is_still_the_call(monkeypatch) -> None:
    desk = Desk(monkeypatch, MEET)
    desk.run(3)
    desk.users = [OTHER_TAB]  # another tab in front: the title is the mail's
    desk.run(10)
    assert desk.watcher.current is not None and desk.watcher.current.app == "Google Meet"
    assert desk.events[0][0] <= 9.0


def test_a_lobby_closed_with_music_on_is_not_a_call(monkeypatch) -> None:
    desk = Desk(monkeypatch, MEET)
    desk.run(3)
    desk.users, desk.view = [], View(playing=True)  # the tab is closed; another one plays
    desk.run(30)
    assert desk.events == []


@pytest.mark.parametrize("quiet", [True, None])
def test_a_mac_browser_playing_unheard_does_not_keep_the_call_going(monkeypatch, quiet) -> None:
    """All tabs play through one process there, so another tab would."""

    tab = MicUser(11, "com.google.Chrome", ("Meet - abc-defg-hij",))
    desk = in_call(monkeypatch, tab, macos=True)
    since = desk.now
    desk.users, desk.view, desk.quiet = [], View(page=None, playing=True), quiet
    desk.run(30)
    assert desk.ended_after(since)[0] <= 17
    # The page itself says when a muted call is on.
    desk = in_call(monkeypatch, tab, macos=True)
    desk.users, desk.view, desk.quiet = [], View(page="active", playing=True), quiet
    desk.run(300)
    assert len(desk.events) == 1


def _tab(macos: bool) -> MicUser:
    return MicUser(11, "com.google.Chrome" if macos else "chrome", ("Meet - abc-defg-hij",))


@pytest.mark.parametrize("macos", [True, False])
def test_a_video_after_a_closed_call_tab_is_not_recorded_to_its_end(monkeypatch, macos) -> None:
    """A browser's sound can be another tab's. One that let go of the microphone has most
    probably left the call: browsers keep it while a page is muted."""

    desk = in_call(monkeypatch, _tab(macos), macos=macos)
    closed = desk.now
    desk.users, desk.view = [], View(page=None, playing=True)  # and the video is heard
    desk.run(call_signs.UNSEEN_SECONDS - 30)
    assert len(desk.events) == 1  # it may be the call, muted by a page that let go
    desk.run(3600)
    seconds, why = desk.ended_after(closed)
    # The limit, and then the microphone's own wait, which a headset changing needs.
    assert why == "microphone" and seconds <= call_signs.UNSEEN_SECONDS + 17


@pytest.mark.parametrize("macos", [True, False])
def test_a_hidden_call_tab_with_the_microphone_held_goes_on_however_long(
    monkeypatch, macos
) -> None:
    desk = in_call(monkeypatch, _tab(macos), macos=macos)
    desk.view = View(page=None, playing=True)
    desk.run(3 * 3600)
    assert len(desk.events) == 1
    # Then it lets go, no title having shown the call for hours: over, whatever plays.
    left, desk.users = desk.now, []
    desk.run(60)
    assert 0 < desk.ended_after(left)[0] <= 17


@pytest.mark.parametrize("macos", [True, False])
def test_a_title_that_shows_the_call_starts_the_limit_again(monkeypatch, macos) -> None:
    """Asked of the computer's own looks: the window's title, whoever has the microphone."""

    titles = ["Meet - abc-defg-hij"]
    desk = in_call(monkeypatch, _tab(macos), macos=macos)
    monkeypatch.setattr(desk.signs, "_view_of", None)
    monkeypatch.setattr(call_signs, "_alive", lambda _pid: True)
    monkeypatch.setattr(meetings, "_ax_window_titles", lambda _pid: tuple(titles))
    monkeypatch.setattr(meetings, "_ax_meet_state", lambda _pid: None)
    monkeypatch.setattr(meetings, "_macos_plays", lambda _pids: True)
    monkeypatch.setattr(meetings, "_linux_window_titles", lambda _pids: tuple(titles))
    monkeypatch.setattr(meetings, "_linux_playing", lambda _pid: {5: "Playback"})
    desk.users = []
    desk.run(2 * call_signs.UNSEEN_SECONDS)
    assert len(desk.events) == 1  # in front, and heard
    hidden, titles[:] = desk.now, ["A video"]
    desk.run(call_signs.UNSEEN_SECONDS - 30)
    assert len(desk.events) == 1
    desk.run(60)
    seconds, _why = desk.ended_after(hidden)
    assert call_signs.UNSEEN_SECONDS <= seconds <= call_signs.UNSEEN_SECONDS + 20


@pytest.mark.parametrize("macos", [True, False])
def test_the_page_saying_the_call_is_over_ends_it_whatever_plays(monkeypatch, macos) -> None:
    desk = in_call(monkeypatch, _tab(macos), macos=macos)
    desk.users, desk.view = [], View(page=None, playing=True)
    desk.run(60)
    left, desk.view = desk.now, View(page="ended", playing=True)
    desk.run(10)
    seconds, why = desk.ended_after(left)
    assert why == "left" and 0 <= seconds <= 4.0


def test_a_browser_in_an_unnamed_call_is_a_guess_that_takes_longer(monkeypatch) -> None:
    desk = Desk(monkeypatch, OTHER_TAB)
    desk.run(40)
    assert desk.events == []
    desk.run(10)
    assert desk.watcher.current.guess and desk.watcher.current.app == "Chrome"
    # Its tab comes to the front: now it has a name.
    desk.users = [MEET]
    desk.run(5)
    assert desk.watcher.current.app == "Google Meet" and not desk.watcher.current.guess


def test_dictating_into_a_page_is_no_call(monkeypatch) -> None:
    desk = Desk(monkeypatch, MicUser(11, "chrome", ("Inbox - Mail",)))
    desk.run(120)
    assert desk.events == []
    assert [user.pid for user in desk.signs.strangers()] == [11]


def test_a_look_that_fails_leaves_the_long_wait(monkeypatch) -> None:
    desk = in_call(monkeypatch, ZOOM)

    def broken(_call: MeetingSignal) -> View:
        raise OSError("no window server")

    monkeypatch.setattr(desk.signs, "_view_of", broken)
    since = desk.now
    desk.users = []
    desk.run(25)
    assert desk.ended_after(since)[1] == "microphone"


# ---- Linux: what the streams say. Shapes as PulseAudio 16 gave them for real browsers playing
# an invented call page (Chromium names every stream "Playback", Firefox after the tab).


def _stream(index: int, pid: int, binary: str, name: str, corked: bool = False) -> dict:
    return {
        "index": index,
        "corked": corked,
        "properties": {
            "application.process.id": str(pid),
            "application.process.binary": binary,
            "media.name": name,
        },
    }


def _linux(monkeypatch, *, mic: list[dict], out: list[dict], titles: tuple[str, ...] = ()) -> None:
    lists = {"source-outputs": mic, "sink-inputs": out}
    monkeypatch.setattr(meetings, "_pactl", lambda kind: json.dumps(lists[kind]))
    monkeypatch.setattr(meetings, "_linux_window_titles", lambda _pids: titles)
    monkeypatch.setattr(meetings, "_linux_owner", lambda pid, _binary: pid)
    monkeypatch.setattr(meetings, "_process_ancestors", lambda _pid: [])
    monkeypatch.setattr(meetings, "_parent_pid", lambda _pid: 1)
    monkeypatch.setattr(call_signs, "_alive", lambda _pid: True)
    monkeypatch.setattr(call_signs, "IS_MACOS", False)


@pytest.mark.parametrize(
    ("binary", "stream", "title"),
    [
        ("chromium", "RecordStream", "Meet - Weekly sync - Chromium"),
        ("firefox", "Meet - Weekly sync", "Meet - Weekly sync — Mozilla Firefox"),
        # Installed as an app: its name comes first, and such a call was only ever offered.
        ("chrome", "RecordStream", "Google Meet - Meet - Weekly sync"),
        ("chrome", "RecordStream", "Google Meet - Meet - abc-defg-hij"),
    ],
)
def test_a_named_meet_room_is_recognised_on_linux(monkeypatch, binary, stream, title) -> None:
    """Only rooms shown by their code were: a meeting from the calendar shows its name."""

    _linux(monkeypatch, mic=[_stream(1, 42, binary, stream)], out=[], titles=(title,))
    found = meetings.current_meeting(meetings._linux_microphone_users())
    assert found is not None and found.app == "Google Meet"


@pytest.mark.parametrize(
    "title",
    [
        "Meet - Google Search",
        "Meet - Home",
        "Meet - Help Center",
        "Google Meet",
        "Google Meet - Meet",
        "Google Meet - Meet - Home",
    ],
)
def test_pages_about_meet_are_no_rooms(monkeypatch, title) -> None:
    _linux(monkeypatch, mic=[_stream(1, 42, "chrome", "RecordStream")], out=[], titles=(title,))
    assert meetings.current_meeting(meetings._linux_microphone_users()) is None


def test_a_call_app_with_its_microphone_paused_is_in_a_call_when_it_plays(monkeypatch) -> None:
    paused = _stream(1, 5, "slack", "RecordStream", corked=True)
    _linux(monkeypatch, mic=[paused], out=[_stream(9, 5, "slack", "Playback")])
    found = meetings.current_meeting(meetings._linux_microphone_users())
    assert found is not None and found.app == "Slack" and found.muted
    _linux(monkeypatch, mic=[paused], out=[_stream(9, 5, "slack", "Playback", corked=True)])
    assert meetings.current_meeting(meetings._linux_microphone_users()) is None


def test_chromium_is_followed_by_the_streams_it_played_during_the_call(monkeypatch) -> None:
    title = ("Meet - Weekly sync - Chromium",)
    mic = [_stream(1, 42, "chromium", "RecordStream")]
    _linux(monkeypatch, mic=mic, out=[_stream(5, 42, "chromium", "Playback")], titles=title)
    signs = CallSigns(users=meetings._linux_microphone_users)
    call = signs.sense()
    assert call is not None and signs.holds(call)
    _linux(monkeypatch, mic=[], out=[_stream(5, 42, "chromium", "Playback")], titles=title)
    signs.sense()
    assert signs.holds(call)  # muted
    _linux(monkeypatch, mic=[], out=[_stream(8, 42, "chromium", "Playback")], titles=title)
    signs.sense()
    assert not signs.holds(call) and "sound" in signs.over(call)  # another tab's, after it


def test_firefox_is_followed_by_the_tab_its_streams_are_named_after(monkeypatch) -> None:
    room = "Meet - Weekly sync"
    mic = [_stream(1, 42, "firefox", room)]
    _linux(monkeypatch, mic=mic, out=[_stream(1, 42, "firefox", room)])
    signs = CallSigns(users=meetings._linux_microphone_users)
    call = signs.sense()
    assert call is not None and signs.holds(call)
    _linux(monkeypatch, mic=[], out=[_stream(2, 42, "firefox", room)])  # muted: a new stream
    signs.sense()
    assert signs.holds(call)
    _linux(monkeypatch, mic=[], out=[_stream(3, 42, "firefox", "A video")])
    signs.sense()
    assert not signs.holds(call) and "sound" in signs.over(call)


# ---- whether the recording hears the call's side


def _recording(path, *parts: tuple[int, int], channels: int = 2, rate: int = 1000):
    """A meeting's recording: (seconds, the call's side as one sample value), on and on. The
    microphone's side is never silent."""

    with wave.open(str(path), "wb") as out:
        out.setnchannels(channels)
        out.setsampwidth(2)
        out.setframerate(rate)
        for seconds, value in parts:
            frame = (500, value) if channels == 2 else (500,)
            out.writeframes(struct.pack(f"<{channels}h", *frame) * seconds * rate)
    return path


@pytest.mark.parametrize(
    ("parts", "quiet"),
    [
        ([(60, 900)], False),
        ([(60, 900), (5, 0)], False),  # a pause between two sentences
        ([(60, 900), (13, 0)], True),
        ([(60, 900), (13, 0), (1, 900)], False),
        ([(3, 900)], False),  # just begun
        ([(60, 0)], None),  # never heard: the call's sound may not be recorded at all
    ],
)
def test_the_recording_says_whether_the_call_is_heard(tmp_path, parts, quiet) -> None:
    assert call_signs.side_quiet(_recording(tmp_path / "m.wav", *parts)) is quiet


def test_a_recording_that_cannot_say_does_not(tmp_path) -> None:
    assert call_signs.side_quiet(tmp_path / "none.wav") is None
    (tmp_path / "junk.wav").write_bytes(b"RIFF")
    assert call_signs.side_quiet(tmp_path / "junk.wav") is None
    one = _recording(tmp_path / "one.wav", (60, 0), channels=1)
    assert call_signs.side_quiet(one) is None  # the microphone alone
    still = _recording(tmp_path / "still.wav", (60, 900))
    old = time.time() - 60
    os.utime(still, (old, old))
    assert call_signs.side_quiet(still) is None  # paused: its last seconds aren't now
