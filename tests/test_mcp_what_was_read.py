"""The record of what left this computer names every meeting an assistant was given something of,
whichever tool gave it."""

from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from test_mcp import call, live

from talkies import ledger, mcp
from talkies.store import TranscriptStore

NOW = datetime.now().astimezone().replace(microsecond=0)
SEGMENTS = [
    {
        "start": 1.0,
        "end": 4.0,
        "text": "We decided to ship the import on Friday.",
        "speaker": "you",
    },
    {"start": 5.0, "end": 8.0, "text": "I'll send the pricing sheet tomorrow.", "speaker": "you"},
]
ARGUMENTS = {"search_transcripts": {"query": "pricing sheet"}}


@pytest.fixture(autouse=True)
def isolated(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("HOME", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_STATE_HOME", "XDG_RUNTIME_DIR"):
        monkeypatch.setenv(name, str(tmp_path / name))


@pytest.fixture
def store(tmp_path: Path) -> TranscriptStore:
    return TranscriptStore(tmp_path / "history.sqlite3")


def meeting(store: TranscriptStore, days: int, **metadata: Any) -> int:
    return store.save(
        mode="meeting",
        text=" ".join(str(one["text"]) for one in SEGMENTS),
        audio_path=None,
        note_path=None,
        metadata={"segments": SEGMENTS, **metadata},
        created_at=NOW - timedelta(days=days),
    )


def ids_in(value: Any) -> set[int]:
    """Every recording an answer names by its number, but those it only says had nothing."""

    if isinstance(value, dict):
        here = {value["id"]} if isinstance(value.get("id"), int) else set()
        return here.union(*(ids_in(one) for key, one in value.items() if key != "none_in"))
    return set().union(*map(ids_in, value)) if isinstance(value, list) else set()


@pytest.mark.parametrize("tool", [one["name"] for one in mcp.TOOLS])
def test_the_record_names_every_recording_a_tool_gave_something_of(store, tool) -> None:
    first, second = meeting(store, 2), meeting(store, 1)
    meeting(store, 1, private=True)
    store.move_to_folder([first], int(store.create_folder("Work", "")["id"]))
    arguments = {"get_transcript": {"id": first}, "get_chapters": {"id": first}, **ARGUMENTS}.get(
        tool, {}
    )
    answer = call(tool, arguments, store=store, request=lambda _payload: live())
    assert not answer["isError"]
    (trip,) = ledger.trips()
    named = {item["id"] for item in trip["items"]}
    if tool == "live_meeting":  # it has no number yet: by when it started
        assert [item["made"] for item in trip["items"]] == [live()["started_at"]]
    elif tool == "list_folders":  # their names, and how many are in them
        assert named == set()
    else:
        expected = {first} if tool in {"get_transcript", "get_chapters"} else {first, second}
        assert named == ids_in(answer["structuredContent"]) == expected
