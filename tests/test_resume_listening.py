"""Returning to retained long audio is explicit, session-only and checked against the source."""

from pathlib import Path

import pytest
from test_web_app import MEETING, run_page
from test_web_meeting import TALK

PLAYER = (
    MEETING
    + TALK
    + """
loadPlayer = async (item) => {
  S.playerFor = item.id;
  nodes.player.duration = item.duration_seconds;
};
const leaveAt = async (item, seconds) => {
  await togglePlay(item);
  nodes.player.currentTime = seconds;
  soundTick();
  stopAudio();
  paintListening();
};
"""
)


def test_resume_is_explicit_after_visiting_another_recording(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        PLAYER
        + """
const item = talk({}, { duration_seconds: 900 });
await open(item);
await leaveAt(item, 154);
const offered = listenPlayer(item);
await playFrom({ ...item, id: 8 }, 20);
stopAudio();
await open(item);
const before = S.playing;
await resumeListening(item);
return { offered, before, playing: S.playing, at: nodes.player.currentTime,
  persisted: [...H.storage.keys(), ...H.kept.keys()]
    .filter(k => /resume|listening-place/.test(k)) };
""",
    )
    assert "Resume at 2:34" in result["offered"]
    assert "Kept while this window is open" in result["offered"]
    assert result["before"] is None
    assert result["playing"] == 7
    assert result["at"] == 154
    assert result["persisted"] == []


@pytest.mark.parametrize(
    "extra,metadata",
    [
        ({"duration_seconds": 90}, {}),
        ({"mode": "dictation"}, {}),
        ({"status": "discarded"}, {}),
        ({"audio_path": None}, {}),
        ({}, {"private": True}),
        ({}, {"guard": True}),
        ({}, {"transform": {"fallback": True, "guard": {"reason": "held"}}}),
    ],
)
def test_resume_excludes_ineligible_recordings(tmp_path: Path, extra: dict, metadata: dict) -> None:
    import json

    result = run_page(
        tmp_path,
        PLAYER
        + f"""
const item = talk({json.dumps(metadata)}, {{ duration_seconds: 900, ...{json.dumps(extra)} }});
await open(item);
await leaveAt(item, 35);
return {{ mark: listeningPlace(item), offered: resumeListeningButton(item) }};
""",
    )
    assert result == {"mark": None, "offered": ""}


def test_completed_clips_and_passage_playback_leave_no_resume_prompt(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        PLAYER
        + """
const item = talk({}, { duration_seconds: 900 });
await open(item);
await leaveAt(item, 200);
await togglePlay(item);
nodes.player.currentTime = 890;
soundTick();
stopAudio();
const nearEnd = listeningPlace(item);
await playPassage(item, 40, 50);
nodes.player.currentTime = 51;
soundTick();
stopAudio();
return { nearEnd, passage: listeningPlace(item) };
""",
    )
    assert result == {"nearEnd": None, "passage": None}


@pytest.mark.parametrize(
    "change",
    [
        "current.metadata.private = true;",
        "current.metadata.guard = true;",
        'current.status = "discarded";',
        'current.audio_path = "replacement.wav";',
        "current.duration_seconds = 600;",
        'current.text = "Changed source text";',
    ],
)
def test_resume_checks_the_current_saved_source(tmp_path: Path, change: str) -> None:
    result = run_page(
        tmp_path,
        PLAYER
        + """
const item = talk({}, { duration_seconds: 900 });
await open(item);
await leaveAt(item, 200);
const current = { ...item, metadata: { ...item.metadata } };
"""
        + change
        + """
H.routes["/api/transcripts/7"] = () => ({ ok: true, item: current });
await resumeListening(item);
return { playing: S.playing, mark: listeningPlace(item) };
""",
    )
    assert result == {"playing": None, "mark": None}


def test_title_folder_and_voice_metadata_preserve_resume(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        PLAYER
        + """
const item = talk({}, { duration_seconds: 900 });
await open(item);
await leaveAt(item, 200);
const current = { ...item, edited_at: "new", folder_id: 4,
 metadata: { ...item.metadata, title: "A new title", pinned: true,
  voices: {}, shadow: { guard: true } } };
H.routes["/api/transcripts/7"] = () => ({ ok: true, item: current });
await resumeListening(item);
return { playing: S.playing, at: nodes.player.currentTime };
""",
    )
    assert result == {"playing": 7, "at": 200}


def test_deleted_recording_and_late_pause_cannot_recreate_a_place(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        PLAYER
        + """
const item = talk({}, { duration_seconds: 900 });
await open(item);
await leaveAt(item, 200);
H.routes["/api/transcripts/7"] = () => ({ ok: false, error: "Not found" });
await resumeListening(item);
rememberListeningPlace();
return { playing: S.playing, mark: listeningPlace(item) };
""",
    )
    assert result == {"playing": None, "mark": None}


def test_stale_resume_response_cannot_start_after_navigation(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        PLAYER
        + """
const item = talk({}, { duration_seconds: 900 });
await open(item);
await leaveAt(item, 200);
let finish;
H.routes["/api/transcripts/7"] = () => new Promise(resolve => { finish = resolve; });
const pending = resumeListening(item);
await H.settle();
go("home");
stopAudio();
finish({ ok: true, item });
await pending;
return S.playing;
""",
    )
    assert result is None


def test_resume_memory_is_bounded_and_redaction_invalidates_it(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        PLAYER
        + """
for (let id = 1; id <= 25; id++) {
 const item = talk({}, { id, duration_seconds: 900 });
 listening.item = item;
 S.playerFor = id;
 S.playing = id;
 nodes.player.currentTime = 100;
 nodes.player.duration = 900;
 rememberListeningPlace();
}
const count = listeningPlaces.size;
const first = listeningPlaces.has(1);
savedContentRevision++;
const item = talk({}, { id: 25, duration_seconds: 900 });
return { count, first, redacted: listeningPlace(item) };
""",
    )
    assert result == {"count": 20, "first": False, "redacted": None}


def test_an_explicit_seek_cancels_a_pending_resume(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        PLAYER
        + """
const item = talk({}, { duration_seconds: 900 });
await open(item);
await leaveAt(item, 200);
let finish;
H.routes["/api/transcripts/7"] = () => new Promise(resolve => { finish = resolve; });
const pending = resumeListening(item);
await H.settle();
await seekTo(item, () => 30);
finish({ ok: true, item });
await pending;
return { playing: S.playing, at: nodes.player.currentTime };
""",
    )
    assert result == {"playing": None, "at": 30}


@pytest.mark.parametrize("come_back", [False, True])
def test_leaving_note_cancels_pending_resume_even_if_selected_again(
    tmp_path: Path, come_back: bool
):
    result = run_page(
        tmp_path,
        PLAYER
        + """
const item = serve(talk({}, {mode:"note",duration_seconds:900}));
go("notes");
await H.advance(0);
await leaveAt(item, 200);
let finish;
H.routes["/api/transcripts/7"] = () => new Promise(resolve => { finish = resolve; });
const pending = resumeListening(item);
await H.settle();
go("home"); await H.advance(0);
"""
        + ('go("notes"); await H.advance(0);' if come_back else "")
        + """
finish({ ok: true, item });
await pending;
return {playing:S.playing,paused:nodes.player.paused};
""",
    )
    assert result == {"playing": None, "paused": True}
