"""To-dos ticked and added by an assistant or from a terminal (agent_todos.py)."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta

import pytest
from test_mcp import call as mcp_call
from test_own_todos import added, call_with, listed
from test_service import service

from talkies import agent_todos, cli, ledger, outbound, outcomes, own_todos
from talkies.store import TranscriptStore

WRITTEN = "**Action items**\n- [ ] You: renew the lease\n- [x] You: book a room\n"
LINK = "https://example.com/pull/7"


@pytest.fixture
def talkies(tmp_path, monkeypatch):
    instance = service(tmp_path, monkeypatch)
    instance.config.behavior.mcp_allow_changes = True
    return instance


def call(talkies, name: str, arguments: dict | None = None) -> dict:
    return mcp_call(
        name,
        arguments,
        store=talkies.store,
        request=talkies.handle,
        allow_changes=lambda: talkies.config.behavior.mcp_allow_changes,
    )


def said(result: dict) -> str:
    return result["content"][0]["text"]


def found(talkies) -> list[dict]:
    """Every action item get_action_items gives, of meetings and of none."""

    answer = call(talkies, "get_action_items")["structuredContent"]
    alone = [*answer.get("added_by_user", []), *answer.get("added_by_assistants", [])]
    return [*(item for one in answer["meetings"] for item in one["items"]), *alone]


def test_an_assistant_ticks_a_write_ups_item_by_its_id_and_the_user_undoes_it(talkies) -> None:
    meeting = call_with(talkies.store, summary=WRITTEN)
    (item,) = found(talkies)
    assert item["todo"] == outcomes.todo_id(meeting, "You: renew the lease")
    assert f"[{item['todo']}]" in said(call(talkies, "get_action_items"))
    done = call(talkies, "complete_action_item", {"todo": item["todo"], "note": f" {LINK}\n"})
    assert not done["isError"] and "lease" not in said(done)
    assert found(talkies) == []
    (shown,) = [one for one in listed(talkies) if "lease" in one["text"]]
    assert shown["done"] and (shown["done_by"], shown["done_note"]) == ("An assistant", LINK)
    again = call(talkies, "complete_action_item", {"todo": item["todo"], "note": "other"})
    assert "done already" in said(again)
    # As the window does, and its own ⌘Z after it.
    tick = {"command": "tick_action", "meeting_id": meeting, "text": shown["text"]}
    was = talkies.handle({**tick, "done": False})
    assert (was["done_by"], was["done_note"]) == ("An assistant", LINK) and len(found(talkies)) == 1
    who = {key: was[key] for key in ("at", "done_by", "done_note")}
    talkies.handle({**tick, "done": True, **who})
    (shown,) = [one for one in listed(talkies) if "lease" in one["text"]]
    assert shown["done_by"] == "An assistant" and shown["ticked"] == was["at"]
    # The user's own tick is nobody else's.
    talkies.handle({**tick, "done": False})
    talkies.handle({**tick, "done": True})
    assert not any("done_by" in one for one in listed(talkies))


def test_an_assistant_adds_one_which_says_so_and_ticks_it(talkies) -> None:
    meeting = call_with(talkies.store)
    first = call(talkies, "add_action_item", {"text": "Call  the venue", "due": "2027-03-01"})
    again = call(talkies, "add_action_item", {"text": "Call the venue"})
    todo = first["structuredContent"]["todo"]
    assert again["structuredContent"] == {"ok": True, "todo": todo, "already": True}
    call(talkies, "add_action_item", {"text": "Order lunch", "id": meeting})
    text = said(call(talkies, "get_action_items"))
    assert "Added by an assistant, about no meeting\n- Call the venue (due 2027-03-01)" in text
    assert f"(added by An assistant, an assistant) [{todo}]" in text
    assert "added_by_user" not in text
    assert {one["added_by"] for one in listed(talkies)} == {"An assistant"}
    assert not call(talkies, "complete_action_item", {"todo": todo})["isError"]
    assert [one["text"] for one in found(talkies) if "text" in one] == ["Order lunch"]
    was = talkies.handle({"command": "own_todo_remove", "own": agent_todos.number(todo)})["was"]
    assert talkies.handle({"command": "own_todo_add", **was})["item"]["added_by"] == "An assistant"


def test_a_line_nobody_wrote_up_is_kept_as_done_and_not_given_again(talkies) -> None:
    meeting = call_with(talkies.store)
    first, second = found(talkies)
    assert first["quote"] == "I'll find the five people."
    done = call(talkies, "complete_action_item", {"todo": first["todo"]})
    assert not done["isError"]
    assert [one["todo"] for one in found(talkies)] == [second["todo"]]
    (kept,) = own_todos.rows(talkies.store, meeting_id=meeting)
    assert kept["done_at"] and kept["done_by"] and kept["start"] == 5.0
    assert len(own_todos.places(talkies.store.get(meeting), [kept])) == 1  # it can be heard


def test_undoing_such_a_tick_leaves_all_as_it_was(talkies) -> None:
    meeting = call_with(talkies.store)
    before = found(talkies)
    call(talkies, "complete_action_item", {"todo": before[0]["todo"], "note": LINK})
    (shown,) = listed(talkies)
    assert shown["done_by"] == "An assistant" and "added_by" not in shown
    untick = {"command": "tick_action", "own": shown["own"], "done": False}
    undone = talkies.handle(untick)
    assert undone["ok"] and listed(talkies) == [] and found(talkies) == before
    # ⌘Z, and its own Undo again.
    talkies.handle({"command": "own_todo_add", **undone["was"]})
    (back,) = listed(talkies)
    assert (back["own"], back["done_by"], back["done_note"]) == (
        shown["own"], "An assistant", LINK,
    )  # fmt: skip
    assert talkies.handle(untick)["was"] and found(talkies) == before
    # One that was a to-do before stays one.
    early = (datetime.now() - timedelta(minutes=5)).isoformat()
    own = added(talkies, before[0]["quote"], meeting_id=meeting, added_at=early)["own"]
    call(talkies, "complete_action_item", {"todo": before[0]["todo"]})
    assert "was" not in talkies.handle({**untick, "own": own})
    assert [one["done"] for one in listed(talkies)] == [False]


def test_the_same_line_ticked_twice_is_one_to_do(talkies) -> None:
    call_with(talkies.store)
    todo = {"todo": found(talkies)[0]["todo"]}
    first, again = (call(talkies, "complete_action_item", todo) for _ in range(2))
    assert first["structuredContent"]["already"] is False
    assert again["structuredContent"]["already"] is True and "done already" in said(again)
    assert len(own_todos.rows(talkies.store)) == 1


def test_to_dos_shows_every_tick_of_an_assistant_for_a_week(talkies) -> None:
    def dated(days: int) -> int:
        ident = call_with(talkies.store, summary=WRITTEN)
        when = (datetime.now().astimezone() - timedelta(days=days)).isoformat()
        with talkies.store._connect() as history:
            history.execute("UPDATE transcripts SET created_at = ? WHERE id = ?", (when, ident))
        return ident

    def ticked() -> set[int]:
        return {one["meeting_id"] for one in listed(talkies) if one.get("done_by")}

    old, older, newest = dated(45), dated(3), dated(0)
    for meeting in (old, older):  # past the month To-dos reads, and the same words as a newer one
        todo = outcomes.todo_id(meeting, "You: renew the lease")
        assert not call(talkies, "complete_action_item", {"todo": todo})["isError"]
    assert ticked() == {old, older}
    lease = [one for one in listed(talkies) if "lease" in one["text"]]
    assert [one["meeting_id"] for one in lease if not one["done"]] == [newest]
    assert len(lease) == 3
    tick = {"command": "tick_action", "text": "You: renew the lease"}
    assert talkies.handle({**tick, "meeting_id": old, "done": False})["done_by"]
    assert ticked() == {older}
    # After a week it is as any other.
    long_ago = (datetime.now().astimezone() - timedelta(days=8)).isoformat()
    talkies.handle({**tick, "meeting_id": old, "at": long_ago, "done_by": "Codex"})
    assert ticked() == {older}


def test_nothing_changes_without_the_switch_or_in_a_private_meeting(talkies, monkeypatch) -> None:
    hidden = call_with(talkies.store, summary=WRITTEN, private=True)
    own = added(talkies, "Ring the bank", meeting_id=hidden)["own"]
    gone = call_with(talkies.store, summary=WRITTEN)
    with talkies.store._connect() as history:
        history.execute("UPDATE transcripts SET status = 'cancelled' WHERE id = ?", (gone,))
    plain = call_with(talkies.store, summary=WRITTEN)
    lease = [outcomes.todo_id(one, "You: renew the lease") for one in (hidden, gone, plain)]
    tries = [
        ("complete_action_item", {"todo": lease[0]}),
        ("complete_action_item", {"todo": lease[1]}),
        ("complete_action_item", {"todo": f"own-{own}"}),
        ("complete_action_item", {"todo": "renew the lease"}),
        ("add_action_item", {"text": "x", "id": hidden}),
    ]
    for name, arguments in tries:
        assert call(talkies, name, arguments)["isError"], arguments
    # The service says no by itself as well.
    for command in (
        {"command": "todo_done", "todo": lease[0]},
        {"command": "todo_done", "todo": f"own-{own}"},
        {"command": "todo_add", "text": "x", "meeting_id": hidden},
    ):
        assert "private" in talkies.handle({**command, "via": "mcp"})["error"]
    with monkeypatch.context() as never:
        never.setattr("talkies.outbound.never", lambda: True)
        assert "Never send" in talkies.handle(
            {"command": "todo_done", "todo": lease[2], "via": "mcp"}
        )["error"]  # fmt: skip
    talkies.config.behavior.mcp_allow_changes = False
    for command in (
        {"command": "todo_done", "todo": lease[2]},
        {"command": "todo_add", "text": "x"},
    ):
        assert "can only read" in talkies.handle({**command, "via": "mcp"})["error"]
    assert call(talkies, "add_action_item", {"text": "x"})["isError"]
    assert not any(one["done_at"] for one in own_todos.rows(talkies.store))
    assert "- [ ] You: renew the lease" in talkies.store.get(plain)["metadata_json"]


def test_words_written_up_anew_have_another_id(talkies) -> None:
    meeting = call_with(talkies.store, summary=WRITTEN)
    old = found(talkies)[0]["todo"]
    talkies.store.update_metadata(meeting, {"summary": "**Action items**\n- [ ] You: sign it\n"})
    refused = call(talkies, "complete_action_item", {"todo": old})
    assert refused["isError"] and "list them again" in said(refused)


def test_a_history_from_before_has_no_names_in_it(talkies) -> None:
    added(talkies, "Ring the bank")
    with sqlite3.connect(talkies.store.database) as history:
        for name in ("added_by", "done_by", "done_note"):
            history.execute(f"ALTER TABLE own_todos DROP COLUMN {name}")
    assert found(talkies)[0]["added_by_user"]  # as an assistant reads it, before Talkies has
    store = TranscriptStore(talkies.store.database)
    assert own_todos.rows(store)[0]["added_by"] is None


def test_the_terminal_lists_ticks_and_adds(talkies, monkeypatch, capsys) -> None:
    for name, _agent in agent_todos._RUN_BY:
        monkeypatch.delenv(name, raising=False)
    call_with(talkies.store, summary=WRITTEN)
    call_with(talkies.store, summary="**Action items**\n- [ ] You: hide it\n", private=True)

    def run(*line: str) -> tuple[int, str]:
        args = cli.build_parser().parse_args(["todos", *line])
        status = agent_todos.run(args, talkies.handle)
        out = capsys.readouterr()
        return status, out.out + out.err

    _status, text = run()
    assert "You: renew the lease  (Kickoff)" in text and "hide" not in text and "room" not in text
    assert run("done", text.split()[0]) == (0, "Done: You: renew the lease\n")
    assert not any("done_by" in one for one in listed(talkies))  # the user's own
    assert run()[1] == "Nothing is left open.\n"
    assert run("add", "Call the venue", "--due", "2027-03-01")[0] == 0
    assert run("done", "own-99")[0] == 1
    # Run by a coding agent, it says so, and holds to the switch.
    monkeypatch.setattr(agent_todos, "run_by", lambda: "Claude Code")
    assert run("done", "own-1", "--note", LINK)[0] == 0
    (one,) = [one for one in listed(talkies) if one.get("own")]
    assert (one["done_by"], one["done_note"]) == ("Claude Code", LINK)
    talkies.config.behavior.mcp_allow_changes = False
    status, text = run("add", "Another")
    assert status == 1 and "can only read" in text


def test_what_a_coding_agent_lists_in_a_terminal_is_recorded_or_refused(
    talkies, monkeypatch, capsys
) -> None:
    meeting = call_with(talkies.store, summary=WRITTEN)
    added(talkies, "Ring the bank")

    def run(*line: str) -> tuple[int, str]:
        args = cli.build_parser().parse_args(["todos", *line])
        status = agent_todos.run(args, talkies.handle)
        out = capsys.readouterr()
        return status, out.out + out.err

    monkeypatch.setattr(agent_todos, "run_by", lambda: "")
    assert "renew" in run()[1] and ledger.trips() == []  # the user's own look
    monkeypatch.setattr(agent_todos, "run_by", lambda: "Claude Code")
    talkies.config.behavior.mcp_allow_changes = False  # reading needs no such switch
    assert "renew" in run()[1]
    (trip,) = ledger.trips()
    assert (trip["kind"], trip["who"], trip["what"]) == ("read", "Claude Code", "get_action_items")
    row = talkies.store.get(meeting)
    assert trip["words"] > 0 and trip["items"] == [{"id": meeting, "made": row["created_at"]}]
    monkeypatch.setattr(outbound, "never", lambda: True)
    status, text = run()
    assert status == 1 and "Never send" in text and "renew" not in text
    assert ledger.trips()[0]["state"] == ledger.BLOCKED
    monkeypatch.setattr(outbound, "never", lambda: False)
    talkies.config.behavior.mcp_allow_changes = True
    todo = outcomes.todo_id(meeting, "You: renew the lease")
    assert run("done", todo) == (0, f"Done: {todo}\n")


def test_a_coding_agent_is_known_by_its_environment() -> None:
    assert agent_todos.run_by({"CLAUDECODE": "1"}) == "Claude Code"
    assert agent_todos.run_by({"PATH": "/bin"}) == ""
