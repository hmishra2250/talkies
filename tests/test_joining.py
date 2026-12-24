"""A call that dropped and came back, as one meeting (joining.py). Invented text and tones."""

from __future__ import annotations

import json
import wave
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from talkies import brief, joining
from talkies.joining import CannotJoin, PastCall, join, same_call
from talkies.meetings import MeetingSignal
from talkies.notefile import fingerprint, summary_is_stale
from talkies.store import TranscriptStore

ENDED = datetime(2026, 12, 23, 10, 0, tzinfo=UTC)


def past(**changes) -> PastCall:
    return PastCall(**{"transcript_id": 1, "app": "Zoom", "ended": ENDED, **changes})


@pytest.mark.parametrize(
    ("last", "app", "room", "event", "seconds", "same"),
    [
        (past(), "Slack", "", "", 5, False),  # another app
        (past(), "Zoom", "", "", 301, False),  # too long ago
        (past(event="a 10:00"), "Zoom", "", "a 10:00", 200, True),
        # Back to back on the calendar: the next meeting, not this one.
        (past(event="a 09:30"), "Zoom", "", "b 10:00", 5, False),
        (
            past(app="Google Meet", room="abc-defg-hij"),
            "Google Meet",
            "abc-defg-hij",
            "",
            120,
            True,
        ),
        (past(app="Google Meet", room="abc-defg-hij"), "Google Meet", "xyz-abcd-efg", "", 5, False),
        # Zoom looks alike from one call to the next: nobody but the user can say.
        (past(evidence="window"), "Zoom", "", "", 20, None),
        (past(evidence="sound", window_open=True), "Zoom", "", "", 20, True),
        (past(evidence="sound", window_open=True), "Zoom", "", "", 90, None),
    ],
)
def test_two_calls_are_one_only_when_something_says_so(
    last, app, room, event, seconds, same
) -> None:
    assert same_call(last, app, room, event, seconds) is same


@pytest.mark.parametrize(
    ("title", "room"),
    [
        ("Meet - abc-defg-hij - Google Chrome", "abc-defg-hij"),
        ("Meet – Weekly sync — Mozilla Firefox", "weekly sync"),
        (None, ""),
    ],
)
def test_a_meet_room_is_known_by_its_code_or_name(title, room) -> None:
    assert joining.room_of(MeetingSignal("Google Meet", "chrome", 1, title)) == room


def _wav(path: Path, seconds: float, value: int, rate: int = 16000, channels: int = 2) -> Path:
    with wave.open(str(path), "wb") as out:
        out.setnchannels(channels)
        out.setsampwidth(2)
        out.setframerate(rate)
        out.writeframes(value.to_bytes(2, "little") * int(seconds * rate) * channels)
    return path


def _frames(path: Path) -> list[int]:
    """One sample every quarter of a second of the left channel."""

    with wave.open(str(path)) as wav:
        step, frames = wav.getframerate() // 4, wav.readframes(wav.getnframes())
        size = 2 * wav.getnchannels()
    return [
        int.from_bytes(frames[at * size : at * size + 2], "little")
        for at in range(0, len(frames) // size, step)
    ]


@pytest.fixture
def store(tmp_path) -> TranscriptStore:
    return TranscriptStore(tmp_path / "talkies.db")


def _meeting(store, tmp_path, name, *, seconds, value, at, **metadata) -> int:
    audio = metadata.pop("audio", True)
    text = metadata.pop("text", f"Text of {name}")
    return store.save(
        mode="meeting",
        text=text,
        raw_text=text,
        audio_path=_wav(tmp_path / f"{name}.wav", seconds, value) if audio else None,
        note_path=None,
        metadata=metadata,
        duration_seconds=seconds,
        created_at=at,
    )


def _two(store, tmp_path, first=None, second=None) -> tuple[int, int]:
    one = _meeting(
        store,
        tmp_path,
        "one",
        seconds=2,
        value=100,
        at=ENDED,
        **{
            "segments": [{"start": 0.5, "end": 1.5, "text": "Hello there", "speaker": "you"}],
            "title": "Garden plans",
            **(first or {}),
        },
    )
    two = _meeting(
        store,
        tmp_path,
        "two",
        seconds=1,
        value=200,
        at=ENDED + timedelta(seconds=41),
        **{
            "segments": [
                {
                    "start": 0.25,
                    "end": 0.75,
                    "text": "Back again",
                    "speaker": "them",
                    "words": [0.25, 0.5],
                }
            ],
            "follows": {
                "id": one,
                "ended": ENDED.isoformat(),
                "began": (ENDED + timedelta(seconds=40)).isoformat(),
            },
            **(second or {}),
        },
    )
    return one, two


def _metadata(row) -> dict:
    return json.loads(row["metadata_json"])


def test_the_second_part_goes_on_at_the_end_of_the_first(store, tmp_path) -> None:
    one, two = _two(store, tmp_path)
    row = join(store, one, two, automatic=True)
    assert row["id"] == one and store.get(two) is None
    assert row["text"] == "Text of one\nText of two" and row["duration_seconds"] == 4
    # All of both, a second of silence between them, and nothing left beside them.
    assert _frames(tmp_path / "one.wav") == [100] * 8 + [0] * 4 + [200] * 4
    assert sorted(p.name for p in tmp_path.glob("one*")) == ["one.wav"]
    metadata = _metadata(row)
    assert metadata["title"] == "Garden plans" and "follows" not in metadata
    assert metadata["segments"][1] == {
        "start": 3.25,
        "end": 3.75,
        "text": "Back again",
        "speaker": "them",
        "words": [3.25, 3.5],
    }
    (gap,) = metadata["pauses"]
    assert gap["at"] == 2 and gap["seconds"] == 40 and gap["why"] == "call"


def _short(recorded: float, missing: float) -> dict:
    percent = round(100 * missing / recorded, 1)
    return {
        "recorded_seconds": recorded,
        "missing_seconds": missing,
        "missing_percent": percent,
    }


@pytest.mark.parametrize(
    ("first", "second", "expected"),
    [
        (None, None, None),
        (_short(100.0, 10.0), None, _short(150.0, 10.0)),
        (None, _short(60.0, 6.0), _short(150.0, 6.0)),
        (_short(100.0, 10.0), _short(60.0, 6.0), _short(160.0, 16.0)),
    ],
)
def test_sound_either_part_lost_is_said_of_both(store, tmp_path, first, second, expected) -> None:
    parts = [
        {"duration": length, **({"audio_missing": short} if short else {})}
        for length, short in ((90.0, first), (50.0, second))
    ]
    one, two = _two(store, tmp_path, *parts)
    assert _metadata(join(store, one, two, automatic=True)).get("audio_missing") == expected


def test_pauses_of_both_parts_keep_their_places(store, tmp_path) -> None:
    pause = {"at": 0.5, "seconds": 60, "from": "a", "to": "b"}
    one, two = _two(store, tmp_path, {"pauses": [pause]}, {"pauses": [pause]})
    pauses = _metadata(join(store, one, two))["pauses"]
    assert [p["at"] for p in pauses] == [0.5, 2, 3.5]
    assert [p.get("why") for p in pauses] == [None, "call", None]


def test_a_voice_of_both_parts_is_one_and_a_new_one_gets_its_own_number(store, tmp_path) -> None:
    """ "Speaker 1" of one part is not "Speaker 1" of the other."""

    a, b = [1.0, 0.0], [0.0, 1.0]
    one, two = _two(
        store,
        tmp_path,
        {"voices": {"them-1": {"name": "Priya", "seconds": 10, "embedding": a}}},
        {
            "voices": {
                "them-1": {"seconds": 5, "embedding": b},
                "them-2": {"seconds": 7, "embedding": a},
            },
            "segments": [
                {"start": 0, "end": 0.4, "text": "New", "speaker": "them", "voice": "them-1"},
                {"start": 0.5, "end": 0.9, "text": "Old", "speaker": "them", "voice": "them-2"},
            ],
        },
    )
    metadata = _metadata(join(store, one, two))
    assert [s.get("voice") for s in metadata["segments"]] == [None, "them-2", "them-1"]
    assert metadata["voices"]["them-1"]["name"] == "Priya"
    assert metadata["voices"]["them-1"]["seconds"] == 17
    assert metadata["voices"]["them-2"]["seconds"] == 5


def _written(summary: str, name: str, **changes) -> dict:
    """As a write-up is kept, made from the text of part ``name``."""

    basis = fingerprint(f"Text of {name}")
    model = {"summary_model": "Llama", "summary_template": "general"}
    return {"summary": summary, "summary_basis": basis, **model, **changes}


FIRST = "**Decisions**\n- Plant in May\n\n**Action items**\n- [x] Ana: buy seeds\n"
SECOND = "Mostly about water.\n\n**Decisions**\n- Use the well\n\n**Action items**\n- [ ] Cy: dig\n"


def test_the_write_ups_of_both_parts_are_kept_one_after_the_other(store, tmp_path) -> None:
    second = _written(SECOND, "two", summary_model="Claude", summary_template="standup")
    row = join(store, *_two(store, tmp_path, _written(FIRST, "one"), second))
    metadata = _metadata(row)
    line = "**The next part of the call, written up by itself**"
    assert metadata["summary"] == f"{FIRST.strip()}\n\n{line}\n\n{SECOND.strip()}"
    assert brief.sections(metadata["summary"]) == {
        "decisions": [("Plant in May", False), ("Use the well", False)],
        "actions": [("Ana: buy seeds", True), ("Cy: dig", False)],
    }
    assert metadata["summary_model"] == "Llama and Claude" and not metadata["summary_template"]
    assert not summary_is_stale(row)  # between them they have all of it, and nothing was corrected


@pytest.mark.parametrize("stale", ["one", "two"])
def test_a_write_up_older_than_its_part_is_still_marked_once_joined(store, tmp_path, stale) -> None:
    old = {"summary_basis": fingerprint("Before it was corrected")}
    parts = [
        _written(text, name, **(old if name == stale else {}))
        for text, name in ((FIRST, "one"), (SECOND, "two"))
    ]
    assert summary_is_stale(join(store, *_two(store, tmp_path, *parts)))


@pytest.mark.parametrize(
    ("which", "said"),
    [
        (0, "_Written from the earlier part of the call only, before the later one was joined"),
        (1, "_Written from the later part of the call only, before it was joined to the earlier"),
    ],
)
@pytest.mark.parametrize("kept_track", [True, False])
def test_a_write_up_of_one_part_says_so(store, tmp_path, which, said, kept_track) -> None:
    parts: list[dict | None] = [None, None]
    parts[which] = _written(FIRST, ("one", "two")[which])
    if not kept_track:  # written up before Talkies kept what from
        del parts[which]["summary_basis"]
    row = join(store, *_two(store, tmp_path, *parts))
    summary = _metadata(row)["summary"]
    assert summary.startswith(said) and summary.endswith(FIRST)
    assert _metadata(row)["summary_partial"] is True and summary_is_stale(row)
    assert brief.sections(summary) == brief.sections(FIRST)


@pytest.mark.parametrize("swapped", [False, True])
def test_to_dos_without_a_heading_are_still_read_beside_ones_with(store, tmp_path, swapped) -> None:
    """Boxes count anywhere, but only in a write-up with no heading for action items."""

    bare = "**Ana**\n- [ ] Dig\n\n- [x] Rake\n\n**Cy**\nSoon:\n- [ ] Water\n"
    bare += "\n**Dee**\n- Next: rest\n\nIt rained.\n"  # not to-dos, though after some
    texts = [bare, FIRST] if swapped else [FIRST, bare]
    parts = [_written(text, name) for text, name in zip(texts, ("one", "two"), strict=True)]
    summary = _metadata(join(store, *_two(store, tmp_path, *parts)))["summary"]
    expected = [item for text in texts for item in brief.sections(text)["actions"]]
    assert len(expected) == 4 and brief.sections(summary)["actions"] == expected


def test_a_title_and_folder_only_the_second_part_has_are_kept(store, tmp_path) -> None:
    garden, water = (store.create_folder(name)["id"] for name in ("Garden", "Water"))
    one, two = _two(store, tmp_path, {"title": None}, {"title": "Wells"})
    store.update_metadata(one, {}, drop=("title",))
    store.move_to_folder([two], water)
    row = join(store, one, two)
    assert _metadata(row)["title"] == "Wells" and row["folder_id"] == water
    three, four = _two(store, tmp_path)
    store.move_to_folder([three], garden)
    store.move_to_folder([four], water)
    assert join(store, three, four)["folder_id"] == garden  # both have one: the first's


def test_private_for_either_is_private_for_both(store, tmp_path) -> None:
    one, two = _two(store, tmp_path, None, {"private": True})
    assert _metadata(join(store, one, two))["private"] is True


def test_meetings_whose_audio_was_not_kept_join_by_their_words(store, tmp_path) -> None:
    one, two = _two(store, tmp_path, {"audio": False}, {"audio": False})
    row = join(store, one, two)
    assert row["duration_seconds"] == 4 and _metadata(row)["segments"][1]["start"] == 3.25


@pytest.mark.parametrize("which", ["edited", "discarded", "chats", "rate"])
def test_what_joining_would_lose_is_refused_and_both_stay(store, tmp_path, which) -> None:
    chats = {"chat_thread": "a"} if which == "chats" else {}
    one, two = _two(store, tmp_path, chats, chats)
    if which == "edited":
        store.update_text(two, "Corrected by hand")
    elif which == "discarded":
        store.set_status(two, "cancelled")
    elif which == "rate":
        _wav(tmp_path / "two.wav", 1, 200, rate=48000)
    before = (tmp_path / "one.wav").read_bytes()
    with pytest.raises(CannotJoin):
        join(store, one, two)
    assert store.get(one) and store.get(two)
    assert (tmp_path / "one.wav").read_bytes() == before
    assert sorted(p.name for p in tmp_path.glob("*.wav*")) == ["one.wav", "two.wav"]


def test_a_change_meanwhile_leaves_both_as_they_were(store, tmp_path, monkeypatch) -> None:
    one, two = _two(store, tmp_path)
    before = (tmp_path / "one.wav").read_bytes()
    saving = store.join

    def renamed_first(*args, **kw):
        store.update_metadata(one, {"title": "Renamed meanwhile"})
        return saving(*args, **kw)

    monkeypatch.setattr(store, "join", renamed_first)
    with pytest.raises(CannotJoin):
        join(store, one, two)
    assert (tmp_path / "one.wav").read_bytes() == before
    assert _metadata(store.get(one))["title"] == "Renamed meanwhile" and store.get(two)


def test_the_joined_recording_is_on_the_disk_before_anything_is_deleted(
    store, tmp_path, monkeypatch
) -> None:
    """A laptop that ran empty just after could have lost both parts."""

    first, second = _two(store, tmp_path)
    audio = Path(store.get(first)["audio_path"])
    did: list[str] = []

    def noted(what, call):
        def run(*args, **kw):
            did.append(what(*args) if callable(what) else what)
            return call(*args, **kw)

        return run

    joined = audio.with_name(audio.name + ".joining")
    names = {joined: "joined", audio.parent: "folder", store.database: "row"}
    monkeypatch.setattr(
        joining, "to_disk", noted(lambda path: f"flush {names[path]}", joining.to_disk)
    )
    monkeypatch.setattr(Path, "replace", noted("rename", Path.replace))
    monkeypatch.setattr(store, "join", noted("change row", store.join))
    monkeypatch.setattr(Path, "unlink", noted("delete", Path.unlink))
    joining.join(store, first, second)  # what is left of the second, its caller deletes
    assert did[:4] == ["flush joined", "rename", "flush folder", "change row"]
    assert did[-1] == "flush row" and set(did[4:-1]) == {"delete"}  # the first part as it was


def test_a_disk_that_will_not_flush_leaves_both_as_they_were(store, tmp_path, monkeypatch) -> None:
    first, second = _two(store, tmp_path)
    before = {path.name: path.read_bytes() for path in tmp_path.rglob("*.wav")}

    def full(_path):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(joining, "to_disk", full)
    with pytest.raises(CannotJoin, match="No space left"):
        joining.join(store, first, second)
    assert {path.name: path.read_bytes() for path in tmp_path.rglob("*.wav*")} == before
    assert store.get(first) and store.get(second)


def test_a_quit_half_way_does_not_add_the_second_part_twice(store, tmp_path, monkeypatch) -> None:
    one, two = _two(store, tmp_path)
    saving = store.join

    class Quit(BaseException):
        pass

    def quits(*_args, **_kw):
        # As a power cut leaves it: the audio joined, the row not, the first part beside it.
        kept = (tmp_path / "one.wav.before").read_bytes()
        monkeypatch.setattr(Path, "replace", lambda *_a: None)
        (tmp_path / "kept").write_bytes(kept)
        raise Quit

    monkeypatch.setattr(store, "join", quits)
    with pytest.raises(Quit):
        join(store, one, two)
    monkeypatch.undo()
    assert (tmp_path / "one.wav.before").exists()
    monkeypatch.setattr(store, "join", saving)
    join(store, one, two)
    assert _frames(tmp_path / "one.wav") == [100] * 8 + [0] * 4 + [200] * 4
    assert not (tmp_path / "one.wav.before").exists()
