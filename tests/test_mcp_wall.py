"""talkies mcp --folder: for an assistant that works for one client, another client's recordings
don't exist, whichever tool it uses."""

import json
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from talkies import cli, mcp, outcomes, own_todos, templates, wall
from talkies.store import TranscriptStore

# In everything that is Hiring's, or in no folder: none of it may be in any answer.
ITS = ("Hiring", "Zephyr", "Quillon", "Unfiled")


@pytest.fixture(autouse=True)
def isolated_dirs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("STATE", "CONFIG", "RUNTIME"):
        path = tmp_path / name.lower()
        monkeypatch.setenv(f"XDG_{name}_{'DIR' if name == 'RUNTIME' else 'HOME'}", str(path))


class History:
    """Two clients' folders and what is in none, each with a meeting, a voice note and a
    dictation, and to-dos added to the meetings and to nothing."""

    def __init__(self, database: Path) -> None:
        self.store = TranscriptStore(database)
        self.atlas = self.store.create_folder("Atlas", "atlas")
        self.hiring = self.store.create_folder("Hiring", "zephyr")
        self.inside = self._client(self.atlas["id"], "Atlas kickoff", "atlas kit", "Priya")
        self.outside = self._client(self.hiring["id"], "Zephyr offer", "zephyr salary", "Quillon")
        self.unfiled = self._client(None, "Unfiled zephyr sync", "zephyr leftover", "Quillon")
        self._todo("Buy a zephyr licence")

    def _client(self, folder: Any, title: str, topic: str, who: str) -> dict[str, int]:
        said = f"We decided the {topic} ships on Monday. I will send the {topic} plan."
        metadata = {
            "title": title,
            "calendar": {"title": title, "attendees": [{"name": who}]},
            "summary": f"## Decisions\n- The {topic} ships on Monday\n\n"
            f"## Action items\n- [ ] You: Send the {topic} plan",
            "notes": f"Remember the {topic} budget",
            "voices": {"them-1": {"name": who, "seconds": 9.0}},
            "segments": [
                {"start": 1.0, "end": 5.0, "text": said, "speaker": "them", "voice": "them-1"}
            ],
        }
        made = {}
        for mode, more in (("meeting", metadata), ("note", {}), ("dictation", {})):
            made[mode] = self.store.save(
                mode=mode, text=said, audio_path=None, note_path=None, metadata=more
            )
        if folder is not None:
            self.store.move_to_folder(list(made.values()), folder)
        self._todo(f"Check the {topic} invoice", meeting_id=made["meeting"])
        return made

    def _todo(self, text: str, **more: Any) -> None:
        own_todos.add(SimpleNamespace(store=self.store), {"text": text, **more})

    def server(self, *folders: str, request: Any = None, **more: Any) -> mcp.Server:
        return mcp.Server(
            store=self.store,
            folders=folders,
            request=request or nothing_live,
            allow_changes=lambda: True,
            allow_asking=lambda: True,
            clock=iter(range(0, 10_000, 100)).__next__,
            **more,
        )


@pytest.fixture
def history(tmp_path: Path) -> History:
    return History(tmp_path / "history.sqlite3")


def nothing_live(payload: dict[str, Any]) -> dict[str, Any]:
    if payload["command"] == "live_transcript":
        return {"ok": True, "active": False, "segments": []}
    if payload["command"] in {"ask_by_voice", "voice_answer"}:
        return {"ok": True, "id": "q", "state": "answered", "answer": "Tuesday"}
    return pytest.fail(f"unexpected request {payload}")


def recording(title: str | None, **fields: Any) -> dict[str, Any]:
    """The daemon's answer while a meeting of this name is recorded."""

    return {
        "ok": True,
        "active": True,
        "mode": "meeting",
        "started_at": "2026-12-26T14:00:00+05:30",
        "elapsed": 60.0,
        "segments": [{"start": 1.0, "end": 4.0, "text": "The zephyr salary", "speaker": "them"}],
        "segment_count": 1,
        "voices": {"them-1": {"name": "Quillon", "seconds": 4.0}},
        "notes": "zephyr notes",
        "pending_seconds": 0.0,
        "detected": "Zephyr app",
        "upcoming": {"title": "Zephyr next"},
        **({"calendar": {"title": title}} if title else {}),
        **fields,
    }


def call(server: mcp.Server, name: str, arguments: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    result = server.call_tool({"name": name, "arguments": arguments})
    return result["content"][0]["text"], result


def leaks(*answers: Any) -> list[str]:
    said = json.dumps(answers, ensure_ascii=False, default=str).casefold()
    return [word for word in ITS if word.casefold() in said]


def asks(outside: dict[str, int]) -> dict[str, list[dict[str, Any]]]:
    """Every tool, asked in each way it can be for what is another client's. A tool that isn't here
    fails the test: say how it is asked, and see that the wall holds."""

    each = [{"id": number} for number in outside.values()]
    speaker = {"speaker": "Quillon", "name": "Someone"}
    return {
        "live_meeting": [{}, {"minutes": 5}, {"since": cursor_from_elsewhere()}],
        "list_meetings": [{}, {"limit": 100}, {"folder": "none"}],
        "get_chapters": [*each, *({**one, "query": "salary"} for one in each)],
        "get_transcript": [
            {**one, **more} for one in each for more in ({}, {"lines": True}, {"around": "00:01"})
        ],
        "search_transcripts": [
            {"query": query, **more}
            for query in ("salary", "ships on Monday", "Monday plan salary", "leftover", "budget")
            for more in ({}, {"folder": "none"}, {"mode": "dictation"}, {"mode": "note"})
        ],
        "list_folders": [{}],
        "get_decisions": [{}, {"about": "salary"}, {"about": "Monday", "days": 30}, *each],
        "get_action_items": [{}, {"mine": True}, {"about": "licence"}, {"folder": "none"}, *each],
        "rename_speaker": [speaker, *({**speaker, **one} for one in each)],
        "add_note": [{"text": "x"}, *({"text": "x", **one} for one in each)],
        "add_words": [{"words": [{"written": "Kubernetes"}]}],
        "complete_action_item": [
            {"todo": "own-2"},  # its invoice
            *(
                {"todo": outcomes.todo_id(number, text)}
                for number in outside.values()
                for text in ("You: Send the zephyr salary plan", "You: Send the atlas kit plan")
            ),
        ],
        "add_action_item": [{"text": "x"}, *({"text": "x", **one} for one in each)],
        mcp.ASK: [{"question": "Which day?"}],
    }


def cursor_from_elsewhere() -> str:
    return mcp._write_cursor(
        {"m": "2026-12-26T14:00:00+05:30", "n": 0, "t": 0.0, "s": {"them-1": "Them"}, "k": ""}
    )


@pytest.mark.parametrize("live", [None, "Zephyr offer", "Lunch", ""])
def test_no_tool_has_anything_of_another_client(history: History, live: str | None) -> None:
    def daemon(payload: dict[str, Any]) -> dict[str, Any]:
        if payload["command"] == "live_transcript" and live is not None:
            return recording(live)
        return nothing_live(payload)

    server = history.server("Atlas", request=daemon)
    listed = [tool["name"] for tool in server.dispatch("tools/list", {})["tools"]]
    ways = asks(history.outside)
    for name in [*listed, "add_words"]:
        assert name in ways, f"{name}: say in asks() how it is asked for another client's"
        for arguments in ways[name]:
            answer = call(server, name, arguments)
            assert leaks(answer) == [], (name, arguments)
    # The same of what is in no folder.
    for name in listed:
        for arguments in asks(history.unfiled)[name]:
            assert leaks(call(server, name, arguments)) == [], (name, arguments)
    assert set(server._tools) == set(ways)


def test_the_same_questions_find_it_without_a_wall(history: History) -> None:
    def daemon(payload: dict[str, Any]) -> dict[str, Any]:
        if payload["command"] == "live_transcript":
            return recording("Zephyr offer")
        if payload["command"] == "voices":
            return {"ok": True, "voices": [{"voice": "them-1", "label": "Quillon"}]}
        return {"ok": True, "added": [], "kept": ["Quillon"], "note_error": "Zephyr offer.md"}

    server = mcp.Server(store=history.store, request=daemon, allow_changes=lambda: True)
    for name, ways in asks(history.outside).items():
        # The one gives only what the user answers, the other only the new to-do's number.
        if name not in {mcp.ASK, "add_action_item"}:
            assert leaks([call(server, name, arguments) for arguments in ways]), name


def test_what_is_outside_is_answered_as_what_isnt_there(history: History) -> None:
    server = history.server("Atlas")
    for name, more in {
        "get_transcript": {},
        "get_decisions": {},
        "get_action_items": {},
        "rename_speaker": {"speaker": "Them", "name": "Ana"},
        "add_note": {"text": "x"},
        "add_action_item": {"text": "x"},
    }.items():
        for number in (*history.outside.values(), *history.unfiled.values()):
            outside, _ = call(server, name, {"id": number, **more})
            nowhere, _ = call(server, name, {"id": 9999, **more})
            assert outside == nowhere.replace("9999", str(number)), name
    for name in ("list_meetings", "search_transcripts", "get_decisions", "get_action_items"):
        more = {"query": "ships"} if name == "search_transcripts" else {}
        for called in ("Hiring", "HIRING", " hiring ", str(history.hiring["id"])):
            outside, _ = call(server, name, {"folder": called, **more})
            nowhere, _ = call(server, name, {"folder": "Nowhere", **more})
            assert outside == nowhere.replace("'Nowhere'", repr(called)), name


def test_its_own_folder_is_all_there(history: History) -> None:
    server = history.server("atlas")  # in any case, as folders are told apart
    inside = history.inside
    assert "atlas kit ships" in call(server, "get_transcript", {"id": inside["meeting"]})[0]
    assert "atlas kit" in call(server, "get_transcript", {"id": inside["dictation"]})[0]
    text, _ = call(server, "search_transcripts", {"query": "atlas kit"})
    assert text.count("Meeting ·") == 1 and "Dictation" in text and "Voice note" in text
    assert "ships on Monday" in call(server, "get_decisions", {})[0]
    todos, _ = call(server, "get_action_items", {})
    assert "Check the atlas kit invoice" in todos and "licence" not in todos
    assert "Atlas: 3 items" in call(server, "list_folders", {})[0]
    nothing, _ = call(server, "search_transcripts", {"query": "zephyr"})
    assert nothing == "Nothing in the folder “atlas” mentions 'zephyr'."
    assert "the folder “atlas”" in server.dispatch("initialize", {})["instructions"]
    both = history.server("Atlas", "Hiring")
    assert "zephyr" in call(both, "get_transcript", {"id": history.outside["note"]})[0]
    assert "leftover" not in call(both, "search_transcripts", {"query": "leftover plan"})[1]


def test_a_folder_renamed_or_deleted_gives_nothing_and_says_so(history: History) -> None:
    server = history.server("Atlas")
    assert "atlas kit" in call(server, "search_transcripts", {"query": "atlas kit"})[0]
    history.store.update_folder(history.atlas["id"], name="Atlas Ltd")
    for name, ways in asks(history.inside).items():
        for arguments in ways:
            text, result = call(server, name, arguments)
            assert result["isError"], name
            if name != "add_words":
                assert "no folder called “Atlas”" in text, name
            assert "atlas kit" not in text
    prompt = server.dispatch("prompts/get", {"name": "week"})["messages"][0]["content"]["text"]
    assert "no folder called “Atlas”" in prompt
    # One of two: the other goes on, and what is missing is said.
    text, result = call(history.server("Atlas", "Hiring"), "list_meetings", {})
    assert "Zephyr offer" in text and "no folder called “Atlas”" in text and not result["isError"]


def test_what_it_cant_see_is_not_said_to_be_nowhere(history: History) -> None:
    server = history.server("Atlas")
    for name in ("get_decisions", "get_action_items"):
        nothing = call(server, name, {"about": "leftover"})[0]
        assert "in the folder “Atlas”: no meeting has these words" in nothing, name
        partly = call(server, name, {"about": "leftover kit"})[0]
        assert "In no meeting in the folder “Atlas”: leftover." in partly, name
    history.store.move_to_folder(list(history.inside.values()), None)
    prompt = server.dispatch("prompts/get", {"name": "week"})["messages"][0]["content"]["text"]
    assert "no meetings or voice notes in the folder “Atlas” from" in prompt


@pytest.mark.parametrize("name", ["", "  ", "none", "2", "At_as", "Atlas' OR '1'='1", "%"])
def test_a_name_that_is_no_folders_gives_nothing(history: History, name: str) -> None:
    server = history.server(name)
    assert history.hiring["id"] == 2  # a number isn't taken for the folder with that id
    for tool, ways in asks(history.outside).items():
        for arguments in ways:
            _text, result = call(server, tool, arguments)
            assert result["isError"] and leaks(result) == [], tool


def test_moved_out_in_between_it_is_gone_at_once(history: History) -> None:
    server, number = history.server("Atlas"), history.inside["meeting"]
    assert not call(server, "get_transcript", {"id": number})[1]["isError"]
    history.store.move_to_folder([number], history.hiring["id"])
    assert call(server, "get_transcript", {"id": number})[0] == f"No transcript with id {number}."
    assert "Atlas kickoff" not in call(server, "list_meetings", {})[0]
    assert "atlas kit invoice" not in call(server, "get_action_items", {})[0]


def test_the_meeting_being_recorded_is_its_own_only_if_the_rules_say_so(history: History) -> None:
    def told(live: dict[str, Any]) -> tuple[str, list[str]]:
        sent = []

        def daemon(payload: dict[str, Any]) -> dict[str, Any]:
            sent.append(payload["command"])
            return live if payload["command"] == "live_transcript" else {"ok": True}

        server = history.server("Atlas", request=daemon)
        text, _ = call(server, "live_meeting", {})
        call(server, "add_note", {"text": "x"})
        call(server, "rename_speaker", {"speaker": "Quillon", "name": "Ana"})
        return text, sent

    text, sent = told(recording("Weekly ATLAS call"))
    assert "The zephyr salary" in text  # said in it, whatever it is
    assert {"add_meeting_note", "name_live_voice"} <= set(sent)
    none = history.server("Atlas")
    for live in (
        recording("Zephyr offer"),
        recording("Lunch"),
        recording(None),
        recording("Weekly Atlas call", mode="note"),  # a voice note is filed by no rule
        recording("Zephyr offer", private=True),
    ):
        text, sent = told(live)
        assert text == call(none, "live_meeting", {})[0], live
        assert set(sent) == {"live_transcript"}
    # Two rules fit: the first folder by name takes it, and that is another client's.
    history.store.create_folder("Aardvark", "weekly")
    text, sent = told(recording("Weekly Atlas call"))
    assert "zephyr" not in text and set(sent) == {"live_transcript"}


def test_a_prompt_is_about_its_own_latest_meeting(history: History) -> None:
    asked = []

    def daemon(payload: dict[str, Any]) -> dict[str, Any]:
        if payload["command"] == "live_transcript":
            return recording("Zephyr offer")
        asked.append(payload)
        number = payload.get("transcript_id") or history.outside["meeting"]
        row = history.store.get(number)
        return {"ok": True, "text": row["text"], "item": [number, row["created_at"]]}

    server = history.server("Atlas", request=daemon)
    for name in ("catch_up", "write_up", "context", "week"):
        given = server.dispatch("prompts/get", {"name": name})
        assert leaks(given) == [], name
        assert "atlas kit" in json.dumps(given), name
    assert {one["transcript_id"] for one in asked} <= {
        history.inside["meeting"],
        history.inside["note"],
    }
    # A daemon that answers with another meeting than the one asked for isn't believed.
    other = history.store.get(history.outside["meeting"])

    def wrong(payload: dict[str, Any]) -> dict[str, Any]:
        if payload["command"] == "live_transcript":
            return recording("Atlas call")
        return {"ok": True, "text": other["text"], "item": [other["id"], other["created_at"]]}

    given = history.server("Atlas", request=wrong).dispatch("prompts/get", {"name": "catch_up"})
    assert leaks(given) == []


def test_the_users_templates_arent_named(history: History) -> None:
    templates.save(name="Zephyr debrief", instructions="Ask about the salary")
    assert "Zephyr" in json.dumps(mcp.Server(store=history.store).dispatch("prompts/list", {}))
    server = history.server("Atlas")
    assert leaks(server.dispatch("prompts/list", {})) == []
    with pytest.raises(mcp.JsonRpcError) as refused:
        server.dispatch(
            "prompts/get", {"name": "write_up", "arguments": {"template": "Zephyr debrief"}}
        )
    assert "general" in str(refused.value) and leaks(str(refused.value)) == []


def test_add_words_is_not_offered(history: History) -> None:
    server = history.server("Atlas")
    names = [tool["name"] for tool in server.dispatch("tools/list", {})["tools"]]
    assert "add_words" not in names and "add_note" in names
    assert "add_words" not in server.dispatch("initialize", {})["instructions"]
    text, result = call(server, "add_words", {"words": ["Kubernetes"]})  # and nothing is sent
    assert result["isError"] and "dictionary" in text


def test_a_table_added_later_is_empty_behind_the_wall(history: History) -> None:
    with sqlite3.connect(history.store.database) as connection:
        connection.execute("CREATE TABLE later (words TEXT)")
        connection.execute("INSERT INTO later VALUES ('zephyr')")
    with wall.Walled(history.store.database, ["Atlas"])._connect() as connection:
        tables = [
            row[0]
            for row in connection.execute("SELECT name FROM main.sqlite_master WHERE type='table'")
            if not row[0].startswith("sqlite_")
        ]
        assert "later" in tables
        for table in tables:
            rows = connection.execute(f'SELECT * FROM "{table}"').fetchall()
            assert leaks(rows) == [], table
        with pytest.raises(sqlite3.OperationalError):
            connection.execute("DELETE FROM transcripts")


def test_a_history_from_before_folders_gives_nothing(tmp_path: Path) -> None:
    database = tmp_path / "old.sqlite3"
    with sqlite3.connect(database) as connection:
        connection.execute("CREATE TABLE transcripts (id INTEGER PRIMARY KEY, text TEXT)")
        connection.execute("INSERT INTO transcripts VALUES (1, 'zephyr')")
    walled = wall.Walled(database, ["Atlas"])
    assert walled.missing() == ["Atlas"] and walled.folders() == []
    with walled._connect() as connection:
        assert connection.execute("SELECT * FROM transcripts").fetchall() == []


def test_the_command_passes_the_folders_on(monkeypatch: pytest.MonkeyPatch) -> None:
    served = []
    monkeypatch.setattr(mcp, "serve", lambda **given: served.append(given["folders"]) or 0)
    for arguments in ([], ["--folder", "Atlas"], ["--folder=A", "--folder", "B"], ["--folder", ""]):
        assert cli.main(["mcp", *arguments]) == 0
    assert served == [None, ["Atlas"], ["A", "B"], [""]]


def test_without_a_folder_nothing_changes(history: History) -> None:
    server = mcp.Server(store=history.store, request=nothing_live, allow_changes=lambda: True)
    text, _ = call(server, "list_meetings", {})
    assert "Atlas kickoff" in text and "Zephyr offer" in text and "Unfiled zephyr sync" in text
    assert "add_words" in {tool["name"] for tool in server.dispatch("tools/list", {})["tools"]}


def test_recent_meetings_by_day_stay_inside(history: History) -> None:
    earlier = datetime.now().astimezone() - timedelta(days=2)
    history.store.save(
        mode="meeting",
        text="An older zephyr call",
        audio_path=None,
        note_path=None,
        metadata={},
        created_at=earlier,
    )
    answer = call(history.server("Atlas"), "get_decisions", {"days": 30})
    assert leaks(answer) == []
