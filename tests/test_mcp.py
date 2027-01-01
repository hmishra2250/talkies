import io
import json
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from talkies import __version__, cli, mcp
from talkies.store import TranscriptStore


def run(messages: list[Any], **kwargs: Any) -> list[Any]:
    """Feed messages (dicts, or raw strings sent verbatim) through serve(); return the replies."""

    lines = [m if isinstance(m, str) else json.dumps(m) for m in messages]
    stdout = io.StringIO()
    kwargs.setdefault("request", lambda payload: pytest.fail(f"unexpected request {payload}"))
    assert mcp.serve(io.StringIO("\n".join(lines) + "\n"), stdout, **kwargs) == 0
    output = stdout.getvalue()
    assert output == "" or output.endswith("\n")
    return [json.loads(line) for line in output.splitlines()]


def call(name: str, arguments: dict[str, Any] | None = None, **kwargs: Any) -> dict[str, Any]:
    message = {"jsonrpc": "2.0", "id": 7, "method": "tools/call", "params": {"name": name}}
    if arguments is not None:
        message["params"]["arguments"] = arguments
    (reply,) = run([message], **kwargs)
    assert reply["id"] == 7
    result = reply["result"]
    assert result["content"][0]["type"] == "text"
    assert isinstance(result["structuredContent"], dict)
    return result


def inner(text: str) -> str:
    """What a result carries between the untrusted-text markers."""

    assert text.startswith(mcp.UNTRUSTED_NOTICE + "\n\n")
    start = text.index(mcp.BEGIN_MARKER + "\n") + len(mcp.BEGIN_MARKER) + 1
    return text[start : text.index("\n" + mcp.END_MARKER)]


def initialize(version: str) -> dict[str, Any]:
    return {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": version,
            "capabilities": {},
            "clientInfo": {"name": "test", "version": "1"},
        },
    }


@pytest.fixture(autouse=True)
def isolated_dirs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep the real history database and daemon socket out of reach."""
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path / "run"))


@pytest.fixture
def store(tmp_path: Path) -> TranscriptStore:
    return TranscriptStore(tmp_path / "history.sqlite3")


def save(store: TranscriptStore, mode: str, text: str, **kwargs: Any) -> int:
    return store.save(mode=mode, text=text, audio_path=None, note_path=None, metadata={}, **kwargs)


def live(**fields: Any) -> dict[str, Any]:
    response = {
        "ok": True,
        "active": True,
        "mode": "meeting",
        "started_at": "2026-12-06T14:00:00-05:00",
        "elapsed": 600.0,
        "segments": [
            {"start": 5.2, "end": 9.0, "text": "Shall we start with pricing?", "speaker": "you"},
            {"start": 300.0, "end": 304.5, "text": "We can do  ten percent.", "speaker": "them"},
            {"start": 590.0, "end": 596.0, "text": "Annual billing only.", "speaker": None},
        ],
        "pending_seconds": 4.4,
    }
    return {**response, **fields}


@pytest.mark.parametrize(
    ("requested", "expected"),
    [
        ("2025-06-18", "2025-06-18"),
        ("2025-03-26", "2025-03-26"),
        ("2024-11-05", "2024-11-05"),
        ("2025-11-25", "2025-11-25"),
        ("1999-01-01", mcp.LATEST_VERSION),
    ],
)
def test_initialize_negotiates_version(requested: str, expected: str) -> None:
    (reply,) = run([initialize(requested)])
    result = reply["result"]
    assert reply == {"jsonrpc": "2.0", "id": 1, "result": result}
    assert result["protocolVersion"] == expected
    assert result["capabilities"] == {"tools": {}, "prompts": {}}
    assert result["serverInfo"]["name"] == "talkies"
    assert result["serverInfo"]["version"] == __version__


def test_notifications_get_no_reply_and_ping_answers() -> None:
    replies = run(
        [
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {"requestId": 3}},
            {"jsonrpc": "2.0", "method": "notifications/made_up"},
            "",
            {"jsonrpc": "2.0", "id": "p", "method": "ping"},
        ]
    )
    assert replies == [{"jsonrpc": "2.0", "id": "p", "result": {}}]


def test_unknown_method_and_bad_json_are_errors() -> None:
    replies = run(
        [
            "{not json",
            {"jsonrpc": "2.0", "id": 2, "method": "resources/list"},
            {"jsonrpc": "2.0", "id": 3, "method": "server/discover"},
            {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "nope"}},
            {"jsonrpc": "2.0", "id": 5, "method": "ping"},
        ]
    )
    assert replies[0]["id"] is None
    assert replies[0]["error"]["code"] == -32700
    assert replies[1]["error"]["code"] == -32601
    # A dual-era client probes with server/discover and falls back to initialize on an error.
    assert replies[2]["error"]["code"] == -32601
    assert replies[3]["error"]["code"] == -32602
    assert replies[4]["result"] == {}  # still serving


def test_batch_gets_batched_replies() -> None:
    (reply,) = run(
        [
            [
                {"jsonrpc": "2.0", "id": 1, "method": "ping"},
                {"jsonrpc": "2.0", "method": "notifications/initialized"},
                {"jsonrpc": "2.0", "id": 2, "method": "ping"},
            ]
        ]
    )
    assert [item["id"] for item in reply] == [1, 2]


def test_tools_list_schema() -> None:
    (reply,) = run([{"jsonrpc": "2.0", "id": 1, "method": "tools/list"}])
    tools = {tool["name"]: tool for tool in reply["result"]["tools"]}
    assert set(tools) == {
        "live_meeting",
        "list_meetings",
        "get_transcript",
        "get_chapters",
        "search_transcripts",
        "list_folders",
        "get_decisions",
        "get_action_items",
    }
    for tool in tools.values():
        assert tool["description"]
        assert tool["inputSchema"]["type"] == "object"
        assert tool["annotations"]["readOnlyHint"] is True
    assert tools["get_transcript"]["inputSchema"]["required"] == ["id"]
    assert tools["search_transcripts"]["inputSchema"]["required"] == ["query"]
    assert tools["search_transcripts"]["inputSchema"]["properties"]["mode"]["enum"] == [
        "dictation",
        "note",
        "meeting",
    ]
    assert "minutes" in tools["live_meeting"]["inputSchema"]["properties"]


def test_live_meeting_formats_transcript(store: TranscriptStore) -> None:
    requests: list[dict[str, Any]] = []

    def request(payload: dict[str, Any]) -> dict[str, Any]:
        requests.append(payload)
        return live()

    result = call("live_meeting", {}, request=request, store=store)
    assert requests == [{"command": "live_transcript", "since_seconds": None}]
    assert result["isError"] is False
    text = result["content"][0]["text"]
    assert text.startswith(mcp.UNTRUSTED_NOTICE)
    assert "\n\nMeeting in progress, started " in text
    assert "(10 min so far)" in text
    assert "4 s of audio not transcribed yet." in text
    assert "[00:05] You: Shall we start with pricing?" in text
    assert "[05:00] Them: We can do ten percent." in text
    assert "[09:50] Annual billing only." in text
    assert result["structuredContent"]["active"] is True
    assert len(result["structuredContent"]["segments"]) == 3


def test_live_meeting_last_minutes(store: TranscriptStore) -> None:
    result = call("live_meeting", {"minutes": 1}, request=lambda _: live(), store=store)
    text = result["content"][0]["text"]
    assert "Annual billing only." in text
    assert "pricing" not in text
    assert "Showing the last 1 min." in text
    assert [s["start"] for s in result["structuredContent"]["segments"]] == [590.0]

    quiet = call("live_meeting", {"minutes": 0.05}, request=lambda _: live(), store=store)
    assert "Nothing transcribed in the last 0.05 min." in quiet["content"][0]["text"]


def test_live_meeting_long_recording_uses_hours() -> None:
    response = live(elapsed=4000.0, segments=[{"start": 3725, "end": 3730, "text": "Hi"}])
    result = call("live_meeting", request=lambda _: response, store=None)
    assert "[1:02:05] Hi" in result["content"][0]["text"]
    assert "(1 h 06 min so far)" in result["content"][0]["text"]


def test_live_meeting_idle_points_to_latest_meeting(store: TranscriptStore) -> None:
    save(store, "meeting", "older meeting")
    latest = save(store, "meeting", "latest meeting", duration_seconds=1800)
    save(store, "dictation", "a dictation after it")
    idle = {"ok": True, "active": False, "mode": None, "segments": [], "elapsed": 0}
    result = call("live_meeting", request=lambda _: idle, store=store)
    assert result["isError"] is False
    text = result["content"][0]["text"]
    assert "not recording" in text
    assert f"#{latest}" in text
    assert result["structuredContent"]["latest_meeting"]["id"] == latest


def test_live_meeting_without_daemon(store: TranscriptStore) -> None:
    unreachable = {"ok": False, "error": "Could not reach Talkies daemon", "unreachable": True}
    result = call("live_meeting", request=lambda _: unreachable, store=store)
    assert result["isError"] is True
    assert "Talkies isn't running" in result["content"][0]["text"]
    assert "error" in result["structuredContent"]

    busy = {"ok": False, "error": "did not answer", "timeout": True}
    assert "busy" in call("live_meeting", request=lambda _: busy)["content"][0]["text"]
    old = {"ok": False, "error": "Unknown command: live_transcript"}
    assert "too old" in call("live_meeting", request=lambda _: old)["content"][0]["text"]


def test_default_request_never_starts_the_daemon(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, Any] = {}

    def fake_send_request(payload: dict[str, Any], **kwargs: Any) -> dict[str, Any]:
        seen.update(payload=payload, **kwargs)
        return {"ok": False, "error": "Could not reach Talkies daemon", "unreachable": True}

    monkeypatch.setattr(cli, "send_request", fake_send_request)
    result = call("live_meeting", request=None)
    assert result["isError"] is True
    assert seen["autostart"] is False
    assert seen["timeout"] <= 30


def test_live_meeting_rejects_bad_minutes() -> None:
    result = call("live_meeting", {"minutes": "five"}, request=lambda _: live())
    assert result["isError"] is True
    assert "minutes" in result["content"][0]["text"]


def test_list_meetings(store: TranscriptStore) -> None:
    save(store, "dictation", "not a meeting")
    meeting = save(
        store,
        "meeting",
        "We agreed on pricing. " + "word " * 200,
        duration_seconds=2700,
        created_at=datetime.now().astimezone() - timedelta(days=1),
    )
    note = save(store, "note", "Remember to email Dana.", duration_seconds=42)
    failed = save(store, "meeting", "", status="failed")
    result = call("list_meetings", {}, store=store)
    items = result["structuredContent"]["items"]
    assert [item["id"] for item in items] == [failed, note, meeting]
    assert items[2]["words"] == 204
    assert items[2]["preview"].endswith("…") and len(items[2]["preview"]) <= 101
    text = result["content"][0]["text"]
    assert f"#{meeting}" in text and "45 min" in text and "204 words" in text
    assert "Voice note" in text and "42 s" in text
    assert "transcription failed" in text
    assert "not a meeting" not in text

    limited = call("list_meetings", {"limit": 1}, store=store)
    assert [item["id"] for item in limited["structuredContent"]["items"]] == [failed]


def test_list_meetings_goes_by_when_they_were_not_by_number(store: TranscriptStore) -> None:
    """One brought in from another app keeps its date and gets a new number."""

    now = datetime.now().astimezone()
    note = save(store, "note", "Said yesterday.", created_at=now - timedelta(days=1))
    save(store, "meeting", "Held in spring.", created_at=now - timedelta(days=200))
    older = save(store, "meeting", "Held last week.", created_at=now - timedelta(days=7))
    listed = call("list_meetings", {"limit": 2}, store=store)["structuredContent"]["items"]
    assert [item["id"] for item in listed] == [note, older]


def test_a_dictation_is_not_called_a_call(store: TranscriptStore) -> None:
    dictated = save(store, "dictation", "ship it", app_name="Ghostty")
    result = call("get_transcript", {"id": dictated}, store=store)
    assert inner(result["content"][0]["text"]) == "ship it"
    assert "App: Ghostty" in result["content"][0]["text"]


def test_a_number_too_large_for_history_is_no_transcript(store: TranscriptStore) -> None:
    save(store, "meeting", "Hello.")
    for tool in ("get_transcript", "get_decisions", "get_action_items"):
        result = call(tool, {"id": int("9" * 23)}, store=store)
        assert result["isError"] and "No transcript with id" in result["content"][0]["text"]


def test_list_meetings_without_history(tmp_path: Path) -> None:
    result = call("list_meetings")
    assert result["isError"] is False
    assert "No meetings" in result["content"][0]["text"]
    # Reading must not create a database.
    assert not (tmp_path / "state").exists()


def test_get_transcript(store: TranscriptStore, tmp_path: Path) -> None:
    note_path = tmp_path / "meeting.md"
    transcript_id = store.save(
        mode="meeting",
        text="Full meeting text about pricing.",
        audio_path=None,
        note_path=note_path,
        metadata={"model": "small.en"},
        duration_seconds=3725,
    )
    result = call("get_transcript", {"id": transcript_id}, store=store)
    assert result["isError"] is False
    text = result["content"][0]["text"]
    assert text.startswith(f"{mcp.UNTRUSTED_NOTICE}\n\n#{transcript_id} · ")
    assert "Meeting" in text and "1 h 02 min" in text and "5 words" in text
    assert str(note_path) in text
    assert inner(text) == "Full meeting text about pricing."
    structured = result["structuredContent"]
    assert structured["text"] == "Full meeting text about pricing."
    assert structured["metadata"] == {"model": "small.en"}

    missing = call("get_transcript", {"id": transcript_id + 1}, store=store)
    assert missing["isError"] is True
    assert "No transcript with id" in missing["content"][0]["text"]

    invalid = call("get_transcript", {}, store=store)
    assert invalid["isError"] is True


def test_search_transcripts(store: TranscriptStore) -> None:
    save(store, "meeting", "Long intro. " * 20 + "Then the Pricing question came up. " + "x " * 50)
    dictation = save(store, "dictation", "pricing email draft")
    save(store, "note", "nothing relevant")
    result = call("search_transcripts", {"query": "pricing"}, store=store)
    items = result["structuredContent"]["items"]
    assert len(items) == 2
    assert items[0]["id"] == dictation
    assert "Pricing question" in items[1]["snippet"]
    assert items[1]["snippet"].startswith("…") and items[1]["snippet"].endswith("…")
    assert "\n\n2 matches for 'pricing':\n\n" in result["content"][0]["text"]
    assert "Pricing question" in inner(result["content"][0]["text"])

    only_meetings = call("search_transcripts", {"query": "pricing", "mode": "meeting"}, store=store)
    assert [item["mode"] for item in only_meetings["structuredContent"]["items"]] == ["meeting"]

    nothing = call("search_transcripts", {"query": "zebra"}, store=store)
    assert nothing["isError"] is False
    assert "Nothing" in nothing["content"][0]["text"]

    bad = call("search_transcripts", {"query": "x", "mode": "podcast"}, store=store)
    assert bad["isError"] is True
    assert call("search_transcripts", {"query": "  "}, store=store)["isError"] is True


def test_cli_has_mcp_command(monkeypatch: pytest.MonkeyPatch) -> None:
    called = []
    monkeypatch.setattr(mcp, "serve", lambda folders: called.append(True) or 0)
    assert cli.main(["mcp"]) == 0
    assert called == [True]


def _private(store: TranscriptStore, text: str) -> int:
    return store.save(
        mode="meeting", text=text, audio_path=None, note_path=None, metadata={"private": True}
    )


def test_a_private_meeting_sqlite_cannot_read_is_not_available(store: TranscriptStore) -> None:
    clients = store.create_folder("Clients")["id"]
    # NaN is JSON to Python and not to SQLite, which then can't look up whether it is private.
    for private in (True, False):
        item = store.save(
            mode="meeting",
            text="Budget review",
            audio_path=None,
            note_path=None,
            metadata={"private": private, "level": float("nan")},
        )
        store.move_to_folder([item], int(clients))
    for tool, arguments in (("list_meetings", {}), ("search_transcripts", {"query": "budget"})):
        result = call(tool, arguments, store=mcp.ReadOnlyStore(store.database))
        assert [found["id"] for found in result["structuredContent"]["items"]] == [item]
    [folder] = call("list_folders", {}, store=store)["structuredContent"]["folders"]
    assert folder["count"] == 1


def test_private_meetings_are_not_available(store: TranscriptStore) -> None:
    shared = save(store, "meeting", "Budget review with finance")
    hidden = _private(store, "Budget talk with my doctor")
    listed = call("list_meetings", {}, store=store)["structuredContent"]["items"]
    assert [item["id"] for item in listed] == [shared]
    found = call("search_transcripts", {"query": "Budget"}, store=store)["structuredContent"]
    assert [item["id"] for item in found["items"]] == [shared]
    refused = call("get_transcript", {"id": hidden}, store=store)
    assert refused["isError"] is True and "private" in refused["content"][0]["text"]
    live_private = call("live_meeting", {}, request=lambda _p: live(private=True), store=store)
    assert "private" in live_private["content"][0]["text"]
    assert "pricing" not in live_private["content"][0]["text"]


def test_transcripts_include_the_users_notes_and_write_up(store: TranscriptStore) -> None:
    meeting = store.save(
        mode="meeting",
        text="We agreed to ship Friday.",
        audio_path=None,
        note_path=None,
        metadata={"notes": "- ask about QA", "summary": "**Decisions**\n- ship Friday"},
    )
    text = call("get_transcript", {"id": meeting}, store=store)["content"][0]["text"]
    assert text.index("## Written-up notes") < text.index("## The user's own notes")
    assert text.index("## The user's own notes") < text.index("## Transcript")
    live_text = call("live_meeting", {}, request=lambda _p: live(notes="- QA?"), store=store)
    assert inner(live_text["content"][0]["text"]).endswith("The user's own notes so far:\n- QA?")


def test_prompts_put_the_meeting_in_the_chat() -> None:
    (listed,) = run([{"jsonrpc": "2.0", "id": 1, "method": "prompts/list"}])
    names = [prompt["name"] for prompt in listed["result"]["prompts"]]
    assert {"catch_up", "reply", "write_up", "context"} <= set(names)
    sent: list[dict[str, Any]] = []

    def request(payload: dict[str, Any]) -> dict[str, Any]:
        sent.append(payload)
        return {"ok": True, "text": "Here is the transcript…\nCatch me up"}

    get = {"jsonrpc": "2.0", "id": 2, "method": "prompts/get"}
    (reply,) = run(
        [{**get, "params": {"name": "catch_up", "arguments": {"minutes": "5"}}}], request=request
    )
    message = reply["result"]["messages"][0]
    assert message == {
        "role": "user",
        "content": {"type": "text", "text": "Here is the transcript…\nCatch me up"},
    }
    assert sent[-1] == {"command": "meeting_context", "preset": "catch_up", "minutes": 5.0}
    run(
        [{**get, "params": {"name": "write_up", "arguments": {"template": "standup"}}}],
        request=request,
    )
    assert sent[-1] == {"command": "meeting_context", "template": "standup"}
    (bad,) = run([{**get, "params": {"name": "nope"}}])
    assert bad["error"]["code"] == mcp.INVALID_PARAMS
    (refused,) = run(
        [{**get, "params": {"name": "catch_up"}}],
        request=lambda _p: {"ok": False, "error": "This meeting is private"},
    )
    assert "private" in refused["result"]["messages"][0]["content"]["text"]


def test_a_saved_meeting_reads_by_speaker_without_voiceprints(store: TranscriptStore) -> None:
    transcript_id = store.save(
        mode="meeting",
        text="Ready? Yes. Ship it.",
        audio_path=None,
        note_path=None,
        metadata={
            "segments": [
                {"start": 0, "end": 2, "text": "Ready?", "speaker": "you"},
                {"start": 2, "end": 4, "text": "Yes.", "speaker": "them", "voice": "them-1"},
                {"start": 64, "end": 66, "text": "Ship it.", "speaker": "them", "voice": "them-2"},
            ],
            "voices": {
                "them-1": {"name": "Priya", "seconds": 2.0, "embedding": [0.6, 0.8]},
                "them-2": {"name": None, "seconds": 2.0, "embedding": [0.8, 0.6]},
            },
        },
    )
    result = call("get_transcript", {"id": transcript_id}, store=store)
    assert inner(result["content"][0]["text"]).endswith(
        "[00:00] You: Ready?\n[00:02] Priya: Yes.\n[01:04] Speaker 2: Ship it."
    )
    voices = result["structuredContent"]["metadata"]["voices"]
    assert voices == {
        "them-1": {"name": "Priya", "seconds": 2.0},
        "them-2": {"name": None, "seconds": 2.0},
    }
    assert "embedding" not in json.dumps(result)


def test_live_meeting_leaves_out_word_times() -> None:
    timed = live(segments=[{"start": 1.0, "end": 2.0, "text": "Hi.", "words": [1.0, 1.5]}])
    result = call("live_meeting", request=lambda payload: timed)
    assert result["structuredContent"]["segments"] == [{"start": 1.0, "end": 2.0, "text": "Hi."}]


def test_a_voice_note_is_handed_over_as_its_cleaned_text(store: TranscriptStore) -> None:
    transcript_id = store.save(
        mode="note",
        text="Call me.",
        audio_path=None,
        note_path=None,
        metadata={"segments": [{"start": 0, "end": 2, "text": "The PIN is 1234. Scratch that."}]},
        raw_text="The PIN is 1234. Scratch that. Call me.",
    )
    result = call("get_transcript", {"id": transcript_id}, store=store)
    assert "1234" not in json.dumps(result)
    assert inner(result["content"][0]["text"]).endswith("Call me.")


def test_reading_history_never_changes_an_older_database(tmp_path: Path) -> None:
    import sqlite3

    state = tmp_path / "state" / "talkies"
    state.mkdir(parents=True)
    database = state / "history.sqlite3"
    with sqlite3.connect(database) as connection:  # as an early Talkies left it
        connection.execute(
            "CREATE TABLE transcripts (id INTEGER PRIMARY KEY, created_at TEXT NOT NULL, "
            "mode TEXT NOT NULL, text TEXT NOT NULL, audio_path TEXT, note_path TEXT, "
            "metadata_json TEXT NOT NULL)"
        )
    before = database.read_bytes()
    result = call("list_meetings")
    assert result["isError"] is True  # Talkies itself brings it up to date, not this server
    assert database.read_bytes() == before
    with sqlite3.connect(database) as connection:
        columns = {row[1] for row in connection.execute("PRAGMA table_info(transcripts)")}
    assert "status" not in columns


def test_history_is_read_from_the_default_database(tmp_path: Path) -> None:
    database = tmp_path / "state" / "talkies" / "history.sqlite3"
    save(TranscriptStore(database), "meeting", "Pricing review.")
    result = call("list_meetings")
    assert result["isError"] is False and "Pricing review." in result["content"][0]["text"]


def test_a_folder_of_private_meetings_only_is_not_named(store: TranscriptStore) -> None:
    """Its name was listed, with 0 items, and in the answer to a wrong folder's name."""

    store.create_folder("Work")
    secret = int(store.create_folder("Leaving Acme")["id"])
    number = save(store, "meeting", "the notice period")
    store.move_to_folder([number], secret)
    listed = call("list_folders", {}, store=store)
    assert "Leaving Acme: 1 item" in listed["content"][0]["text"]

    store.update_metadata(number, {"private": True})
    assert "Leaving" not in json.dumps(call("list_folders", {}, store=store))
    for name in ("Sales", "Leaving Acme", str(secret)):
        missing = call("list_meetings", {"folder": name}, store=store)
        assert missing["isError"] is True
        assert missing["content"][0]["text"] == f"No folder called {name!r}. Folders: Work"
    assert [folder["name"] for folder in store.folders()] == ["Leaving Acme", "Work"]


def test_folders_are_listed_and_narrow_meetings_and_search(store: TranscriptStore) -> None:
    assert call("list_folders", {}, store=store)["structuredContent"] == {"folders": []}
    work = int(store.create_folder("Work", rule="acme")["id"])
    store.create_folder("Home")
    filed = save(store, "meeting", "the pricing review")
    loose = save(store, "meeting", "pricing at home")
    store.move_to_folder([filed], work)

    listed = call("list_folders", {}, store=store)
    assert listed["structuredContent"]["folders"][1] == {
        "id": work,
        "name": "Work",
        "count": 1,
        "rule": "acme",
    }
    assert (
        "Work: 1 item (meetings titled with “acme” are filed here)"
        in (listed["content"][0]["text"])
    )
    found = call("search_transcripts", {"query": "pricing", "folder": "work"}, store=store)
    items = found["structuredContent"]["items"]
    assert [item["id"] for item in items] == [filed] and items[0]["folder"] == "Work"
    assert "in Work" in found["content"][0]["text"]
    unfiled = call("list_meetings", {"folder": "none"}, store=store)["structuredContent"]
    assert [item["id"] for item in unfiled["items"]] == [loose]
    missing = call("list_meetings", {"folder": "Sales"}, store=store)
    assert missing["isError"] is True
    assert "No folder called 'Sales'. Folders: Home, Work" in missing["content"][0]["text"]


def test_an_assistant_gets_the_calendar_event_without_addresses_or_link(
    store: TranscriptStore,
) -> None:
    calendar = {
        "title": "Launch sync",
        "start": "2026-12-07T10:00:00+00:00",
        "uid": "launch@example.com",
        "organizer": "Ana Lopez",
        "attendees": [
            {"name": "Ana Lopez", "email": "ana@example.com"},
            {"email": "x@example.com"},
        ],
        "link": "https://us02web.zoom.us/j/123456789",
    }
    transcript_id = store.save(
        mode="meeting", text="Hello.", audio_path=None, note_path=None,
        metadata={"calendar": calendar},
    )  # fmt: skip
    result = call("get_transcript", {"id": transcript_id}, store=store)
    assert result["structuredContent"]["metadata"]["calendar"] == {
        "title": "Launch sync",
        "start": "2026-12-07T10:00:00+00:00",
        "attendees": ["Ana Lopez"],
    }


def _timed_meeting(store: TranscriptStore) -> int:
    segments = [
        {"start": 0.0, "end": 3.0, "speaker": "you", "text": "What about the pricing page?"},
        {
            "start": 3763.5,
            "end": 3766.0,
            "speaker": "them",
            "voice": "them-1",
            "text": "The pricing page goes live",
        },
        {
            "start": 3766.0,
            "end": 3769.0,
            "speaker": "them",
            "voice": "them-1",
            "text": "on Monday the tenth.",
        },
    ]
    return store.save(
        mode="meeting",
        text=" ".join(segment["text"] for segment in segments),
        audio_path=None,
        note_path=None,
        metadata={"segments": segments, "voices": {"them-1": {"name": "Priya"}}},
    )


def test_a_search_gives_the_moment_a_thing_was_said(store: TranscriptStore) -> None:
    meeting = _timed_meeting(store)
    result = call("search_transcripts", {"query": "live on monday"}, store=store)
    [item] = result["structuredContent"]["items"]
    assert item["id"] == meeting
    assert item["lines"] == [
        {
            "start": 3763.5,
            "end": 3769.0,
            "time": "1:02:43",
            "speaker": "Priya",
            "text": "The pricing page goes live on Monday the tenth.",
        }
    ]
    assert "[1:02:43] Priya: The pricing page goes live" in inner(result["content"][0]["text"])
    # Corrected by hand, its times are no longer those of its words: the snippet alone.
    store.update_text(meeting, "The pricing page goes live on Tuesday.")
    result = call("search_transcripts", {"query": "tuesday"}, store=store)
    [item] = result["structuredContent"]["items"]
    assert item["lines"] == [] and "Tuesday" in inner(result["content"][0]["text"])


@pytest.mark.parametrize(
    ("said", "rest"), [(3, ""), (4, "and 1 more line"), (5, "and 2 more lines")]
)
def test_a_search_counts_the_lines_it_leaves_out(
    store: TranscriptStore, said: int, rest: str
) -> None:
    text = "The parking permits are renewed in June, as they were last year."
    segments = [
        {"start": at * 60.0, "end": at * 60.0 + 5, "text": text, "speaker": "them"}
        for at in range(said)
    ]
    store.save(
        mode="meeting",
        text=" ".join([text] * said),
        audio_path=None,
        note_path=None,
        metadata={"segments": segments},
    )
    result = call("search_transcripts", {"query": "permits"}, store=store)
    shown = inner(result["content"][0]["text"]).strip().splitlines()
    assert shown[-1].strip() == (rest or f"[02:00] Them: {text}")


def test_a_transcript_gives_its_lines_when_asked(store: TranscriptStore) -> None:
    meeting = _timed_meeting(store)
    plain = call("get_transcript", {"id": meeting}, store=store)["structuredContent"]
    assert "lines" not in plain
    asked = {"id": meeting, "lines": True, "speaker_names": False}
    lines = call("get_transcript", asked, store=store)["structuredContent"]["lines"]
    assert [(line["time"], line["speaker"]) for line in lines] == [
        ("00:00", "You"),
        ("1:02:43", "Them"),
    ]
    store.update_metadata(meeting, {"private": True})
    assert call("get_transcript", asked, store=store)["isError"] is True
    assert (
        call("search_transcripts", {"query": "pricing"}, store=store)["structuredContent"]["items"]
        == []
    )


def test_meetings_of_a_day_and_the_last_dictation(tmp_path, monkeypatch) -> None:
    """ "Tuesday's call" and "what I just dictated" could only be searched for by their words."""

    monkeypatch.setenv("TZ", "Asia/Kolkata")
    time.tzset()
    try:
        history = TranscriptStore(tmp_path / "days.sqlite3")

        def save(mode: str, text: str, when: str, **metadata: Any) -> int:
            return history.save(
                mode=mode,
                text=text,
                audio_path=None,
                note_path=None,
                metadata=metadata,
                created_at=datetime.fromisoformat(when),
            )

        monday = save("meeting", "monday", "2026-12-28T10:00:00+05:30")
        late = save(  # began on Tuesday, saved on Wednesday
            "meeting",
            "tuesday late",
            "2026-12-30T00:40:00+05:30",
            meeting_started_at="2026-12-29T23:30:00+05:30",
        )
        note = save("note", "tuesday note", "2026-12-29T09:00:00+05:30")
        save("meeting", "tuesday secret", "2026-12-29T12:00:00+05:30", private=True)
        save("dictation", "the older one", "2026-12-29T13:00:00+05:30")
        save("dictation", "the last one", "2026-12-30T13:00:00+05:30")
        save("dictation", "a secret one", "2026-12-30T14:00:00+05:30", private=True)
        for number in range(mcp.PAGE + 5):
            save("meeting", "later", f"2026-12-31T10:{number % 60:02d}:00+05:30")

        def listed(**arguments: Any) -> list[int]:
            result = call("list_meetings", arguments, store=history)["structuredContent"]
            return [item["id"] for item in result["items"]]

        assert listed(since="2026-12-29", until="2026-12-29") == [late, note]
        assert listed(until="2026-12-28") == [monday]
        # "No end" and "from the start", as an assistant may put them.
        assert listed(since="2026-12-28", until="9999-12-31", mode="note") == [note]
        assert listed(since="2026-12-28", until="9999-12-28", mode="note") == [note]
        assert len(listed(since="0001-01-01", limit=mcp.PAGE + 1)) == mcp.PAGE + 1
        assert listed(until="0001-01-01") == []
        assert listed(since="2026-12-29", until="2026-12-30", mode="note") == [note]
        last = call("list_meetings", {"mode": "dictation", "limit": 1}, store=history)
        assert [item["preview"] for item in last["structuredContent"]["items"]] == ["the last one"]
        assert "secret" not in json.dumps(call("list_meetings", {"limit": 100}, store=history))
        nobody = call("list_meetings", {"since": "2027-02-01"}, store=history)
        assert "No meetings or voice notes on those days." in nobody["content"][0]["text"]
        wrong = (
            {"since": "Tuesday"},
            {"since": "2026-12-30", "until": "2026-12-29"},
            {"mode": "x"},
        )
        assert all(call("list_meetings", one, store=history)["isError"] for one in wrong)
    finally:
        monkeypatch.undo()
        time.tzset()
