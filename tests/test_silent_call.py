"""A call whose side goes silent, or is from its start: the recording goes on, and nobody's words
are put in the user's mouth. Made-up calls, lines and sound only."""

from __future__ import annotations

import pytest
from test_callwatch import Desk

from talkies.call_signs import CallSigns, View
from talkies.meetings import MeetingWatcher, MicUser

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
