"""One voice note, several shapes (shapes.py): each written once and kept with the note, under the
checks a dictation's rewrite passes, and never by anybody the page didn't name."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from test_ai_editing import FakeCLI, _local, _use_cli
from test_dashboard import TOKEN, _read_json, _send_json
from test_llm import claude_result, fake_cli
from test_outbound import never
from test_retry_turns import saved
from test_service import service
from test_web_app import run_page
from test_web_history import ROWS

from talkies import exports, ledger, shapes
from talkies.dashboard import start_dashboard
from talkies.edit_guard import check
from talkies.llm.cli import ClaudeCLI

SAID = (
    "So I found the bug. The lease runs out after 30 seconds while the upload is still running. "
    "Ask Priya whether we can ship the fix on Tuesday."
)
MESSAGE = (
    "I found the bug: the lease runs out after 30 seconds while the upload is still running. Can "
    "you ask Priya whether we can ship the fix on Tuesday?"
)


@pytest.fixture
def talkies(tmp_path: Path, monkeypatch) -> Any:
    return service(tmp_path, monkeypatch)


def note(instance: Any, tmp_path: Path, text: str = SAID, **row: Any) -> int:
    return saved(instance, tmp_path, mode="note", text=text, raw_text=text, status="saved", **row)


def press(instance: Any, key: int, shape: str, **more: Any) -> dict[str, Any]:
    return instance.handle({"command": "shape_note", "transcript_id": key, "shape": shape, **more})


def kept(instance: Any, key: int) -> dict[str, Any]:
    return shapes.kept(instance.store.get(key))


def test_a_shape_is_written_once_and_kept_and_what_was_said_never_changes(
    talkies, tmp_path, monkeypatch
) -> None:
    asked = _local(monkeypatch, MESSAGE)
    key = note(talkies, tmp_path)
    assert press(talkies, key, "message")["ok"]
    assert press(talkies, key, "message")["ok"]
    assert len(asked) == 1
    one = kept(talkies, key)["message"]
    assert (one["text"], one["stale"], one["to"]) == (MESSAGE, False, "")
    assert talkies.store.get(key)["text"] == SAID
    assert press(talkies, key, "message", again=True)["ok"] and len(asked) == 2


@pytest.mark.parametrize(
    ("shape", "answer", "code"),
    [
        ("message", MESSAGE.replace("30 seconds", "a while"), "number"),
        ("message", MESSAGE.replace("Priya", "them"), "name"),
        ("message", MESSAGE.replace("Tuesday", "Friday"), "date"),
        ("prompt", f"Fix the lease.\n\n- {MESSAGE}\n- Answer within 200 ms", "number"),
    ],
)
def test_a_shape_that_loses_or_adds_a_fact_is_held_back(
    talkies, tmp_path, monkeypatch, shape, answer, code
) -> None:
    _local(monkeypatch, answer)
    key = note(talkies, tmp_path)
    assert press(talkies, key, shape)["held"]
    one = kept(talkies, key)[shape]
    assert one["code"] == code and one["held"]
    with pytest.raises(ValueError, match="has no"):  # nor copied, saved or read out as one
        shapes.text_of(talkies.store.get(key), shape)
    # Read and taken by the user, it is one, and still says why it was held back.
    use = {"command": "shape_use", "transcript_id": key, "shape": shape}
    assert talkies.handle(use)["ok"]
    assert shapes.text_of(talkies.store.get(key), shape) == answer
    assert kept(talkies, key)[shape]["despite"] == one["held"]
    assert not talkies.handle(use)["ok"]


def test_a_changed_note_marks_its_shapes_as_from_before(talkies, tmp_path, monkeypatch) -> None:
    _local(monkeypatch, MESSAGE)
    key = note(talkies, tmp_path)
    press(talkies, key, "message")
    talkies.store.update_text(key, SAID.replace("Tuesday", "Monday"))
    assert kept(talkies, key)["message"]["stale"]
    # Transcribed again, it keeps them too, marked the same way.
    talkies.transcriber.transcribe = lambda _path: ("Something else.", {"model": "new"})
    command = {"command": "retry_transcript", "transcript_id": key, "replace_corrected": True}
    assert talkies.handle(command)["ok"]
    assert kept(talkies, key)["message"]["stale"]


def test_a_deleted_note_takes_its_shapes_with_it(talkies, tmp_path, monkeypatch) -> None:
    _local(monkeypatch, MESSAGE)
    key = note(talkies, tmp_path)
    press(talkies, key, "message")
    talkies.store.set_status(key, "cancelled")
    assert not press(talkies, key, "list")["ok"]  # discarded: nothing more is written
    assert talkies.handle({"command": "delete_permanently", "transcript_id": key})["ok"]
    assert talkies.store.get(key) is None
    talkies.store.wait_for_clearing()
    held = [p for p in talkies.store.database.parent.rglob("*") if p.is_file()]
    assert not any(b"Can you ask Priya" in path.read_bytes() for path in held)


def test_without_a_model_the_rules_make_two_and_the_others_say_what_is_missing(
    talkies, tmp_path, monkeypatch
) -> None:
    monkeypatch.setattr("talkies.daemon.find_model", lambda *_a, **_k: None)
    key = note(talkies, tmp_path)
    assert talkies.handle({"command": "note_shapes"})["model"] == ""
    assert press(talkies, key, "list")["ok"] and press(talkies, key, "tidy")["ok"]
    assert kept(talkies, key)["list"]["text"].splitlines()[0] == "- I found the bug"
    assert kept(talkies, key)["list"]["rules"]
    refused = press(talkies, key, "message")
    assert refused == {"ok": False, "error": "Not written: no local model running"}
    assert "message" not in kept(talkies, key)


def test_the_words_go_only_to_whom_the_page_named(talkies, tmp_path, monkeypatch) -> None:
    executable, _record = fake_cli(tmp_path, monkeypatch, "claude", FAKE_OUT=claude_result(MESSAGE))
    talkies.config.behavior.edit_provider = "claude-cli"
    monkeypatch.setattr("talkies.daemon.cloud_editor", lambda *_a, **_k: ClaudeCLI(executable))
    key = note(talkies, tmp_path)
    who = talkies.handle({"command": "note_shapes"})
    assert (who["by"], who["to"], who["model"]) == ("Claude Code", "Anthropic", "")
    assert not press(talkies, key, "message")["ok"] and ledger.trips() == []
    assert press(talkies, key, "message", sends_to="Anthropic")["ok"]
    assert kept(talkies, key)["message"]["to"] == "Anthropic"
    (trip,) = ledger.trips()
    assert (trip["who"], trip["why"], trip["items"][0]["id"]) == ("Anthropic", "shape", key)


def test_a_private_note_is_never_sent(talkies, tmp_path, monkeypatch) -> None:
    cli = FakeCLI(MESSAGE)
    _use_cli(talkies, monkeypatch, cli)
    key = note(talkies, tmp_path, metadata={"private": True})
    refused = press(talkies, key, "message", sends_to="Anthropic")
    assert refused["error"] == shapes.PRIVATE and not cli.sent


def test_nothing_is_sent_while_sending_is_off(talkies, tmp_path, monkeypatch) -> None:
    cli = FakeCLI(MESSAGE)
    _use_cli(talkies, monkeypatch, cli)
    never()
    key = note(talkies, tmp_path)
    assert talkies.handle({"command": "note_shapes"})["cant"]
    assert not press(talkies, key, "message")["ok"]
    assert press(talkies, key, "list")["ok"] and kept(talkies, key)["list"]["rules"]


def test_only_a_saved_voice_note_has_shapes(talkies, tmp_path, monkeypatch) -> None:
    _local(monkeypatch, MESSAGE)
    key = saved(talkies, tmp_path, mode="dictation", text=SAID, raw_text=SAID, status="pasted")
    assert press(talkies, key, "message")["error"] == shapes.ONLY_NOTES
    assert not press(talkies, note(talkies, tmp_path), "poem")["ok"]


def test_the_window_copies_and_saves_the_shape_it_shows(talkies, tmp_path, monkeypatch) -> None:
    _local(monkeypatch, MESSAGE)
    key = note(talkies, tmp_path, metadata={"title": "The lease"})
    copied: list[str] = []
    monkeypatch.setattr(talkies.injector, "inject", lambda text, **_k: copied.append(text))
    handle = start_dashboard(talkies, port=0, token=TOKEN)
    try:
        base = f"{handle.url}api/transcripts/{key}"
        answer = _send_json(f"{base}/shape", "POST", {"shape": "message"})
        assert answer["item"]["metadata"]["shapes"]["message"]["text"] == MESSAGE
        assert answer["item"]["metadata"]["shapes"]["message"]["stale"] is False
        _send_json(f"{base}/paste", "POST", {"what": "shape:message"})
        assert copied == [MESSAGE]
        file = _read_json(f"{base}/export?format=md&shape=message")
        assert file["name"] == "The lease.md" and MESSAGE in file["text"]
        assert SAID not in file["text"]
    finally:
        handle.shutdown()


# ---- the rules -----------------------------------------------------------------------------------


def test_the_rules_use_only_the_words_that_were_said() -> None:
    said = (
        "Okay so three things. First the outage story. It's funny. Then the idea, and then the "
        "demo. No slides. Also ask Leo for the graph."
    )
    segments = [{"start": 0, "end": 4, "text": said}]
    tidy = shapes.by_rules("tidy", said, segments)
    assert "\n\n" in tidy and tidy.replace("\n\n", " ") == said
    listed = shapes.by_rules("list", said)
    assert listed.splitlines()[0] == "- Three things"
    words = {word.strip(".,").casefold() for word in listed.replace("- ", "").split()}
    assert words <= {word.strip(".,").casefold() for word in said.split()}
    for which, made in (("tidy", tidy), ("list", listed)):
        assert check(said, made, shapes.SHAPES[which].contract).ok


def test_a_list_said_with_commas_is_a_point_a_thing() -> None:
    listed = shapes.by_rules("list", "Lemons, rice, the good coffee, and batteries. Call the shop.")
    assert listed == "- Lemons\n- Rice\n- The good coffee\n- Batteries\n- Call the shop"


def test_a_long_pause_begins_a_paragraph() -> None:
    lines = ["It broke at noon.", "Nobody saw it.", "The lease ran out.", "We renew it now."]
    segments = [
        {"start": at, "end": at + 2, "text": line}
        for at, line in zip((0, 2.2, 7, 9.1), lines, strict=True)
    ]
    assert shapes.by_rules("tidy", " ".join(lines), segments) == (
        "It broke at noon. Nobody saw it.\n\nThe lease ran out. We renew it now."
    )


# ---- the window ----------------------------------------------------------------------------------

PAGE = (
    ROWS
    + """
const words = { mode: "note", status: "saved", shown: "s1", metadata: {},
  text: "So the lease. It runs out." };
let who = { ok: true, by: "", to: "", cant: "", model: "gemma", rules: ["tidy", "list"] };
H.routes["/api/shapes"] = () => who;
const sent = [];
H.routes["/api/transcripts/1/shape"] = (request) => {
  const body = request.body;
  sent.push(body);
  const held = body.shape === "prompt" && body.do !== "use" ? { held: "The edit added “30”" } : {};
  const one = { text: `the ${body.shape}`, model: "gemma", stale: false, ...held };
  const [was] = items;
  items = [{ ...was, metadata: { shapes: { ...was.metadata.shapes, [body.shape]: one } } }];
  return { ok: true, held: Boolean(one.held), item: items[0] };
};
const copied = [];
H.routes["/api/transcripts/1/paste"] = (request) => copied.push(request.body) && { ok: true };
const click = async (dataset) => {
  await onClick({ target: { closest: (what) => (what === "[data-action]" ? { dataset } : null) } });
  await H.advance(50);
};
const pressed = async (key) => { press(key); await H.advance(50); };
await show(item(1, words));
"""
)


def test_keys_show_the_shapes_and_copy_takes_the_one_shown(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        PAGE
        + """
await pressed("4");
const html = pane().innerHTML;
await pressed("Enter");
await pressed("1");
const said = [shapeShown(S.hist.items[0]), pane().innerHTML.includes("So the lease.")];
await pressed("4"); // there already: nothing is written twice
return { html, said, sent, copied, again: shapeShown(S.hist.items[0]) };
""",
    )
    assert "the message" in result["html"] and "Written by gemma" in result["html"]
    assert "So the lease. It runs out.</div>" not in result["html"]
    assert result["said"] == ["", True] and result["again"] == "message"
    assert result["sent"] == [{"shape": "message", "shown": "s1", "again": False}]
    assert result["copied"] == [{"what": "shape:message"}]


def test_one_held_back_says_why_and_isnt_shown_as_the_shape(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        PAGE
        + """
await pressed("5");
const html = pane().innerHTML;
await pressed("Enter"); // what is shown is still what was said
const before = shapeShown(S.hist.items[0]);
await click({ action: "shape-use", shape: "prompt" });
return { html, before, copied, after: shapeShown(S.hist.items[0]), sent };
""",
    )
    assert result["before"] == "" and "Held back:</b> it added “30”" in result["html"]
    assert result["copied"] == [{}]
    assert result["after"] == "prompt" and result["sent"][-1]["do"] == "use"


def test_nothing_is_sent_to_an_assistant_before_the_user_says_so(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        PAGE
        + """
who = { ...who, by: "Claude Code", to: "Anthropic", model: "" };
await pressed("4");
const first = { sent: sent.length, html: pane().innerHTML };
await click({ action: "shape-agree", shape: "message" });
await pressed("3"); // agreed to for this note
return { asked: first, sent };
""",
    )
    assert result["asked"]["sent"] == 0
    assert "The words of this note go to Anthropic." in result["asked"]["html"]
    assert [body["sends_to"] for body in result["sent"]] == ["Anthropic", "Anthropic"]


def test_with_no_model_a_shape_says_what_it_needs_once_it_is_pressed(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        PAGE
        + """
who = { ...who, model: "" };
await loadShaper({ fresh: true });
const before = pane().innerHTML;
await pressed("4");
const html = pane().innerHTML;
who = { ...who, model: "gemma" };
await loadShaper({ fresh: true });
return { sent, before, html, there: pane().innerHTML };
""",
    )
    assert result["sent"] == []
    # Dimmed, and said to a screen reader; nothing more until it is asked for.
    for name in ("Message", "Prompt for an agent"):
        assert (
            f'class="cant">{name}<span class="sr-only">, needs a model</span>' in result["before"]
        )
    assert result["before"].count('class="cant"') == 2
    assert "needs a model on" not in result["before"]
    assert "A message needs a model on" in result["html"]
    assert 'data-action="shape-setup"' in result["html"] and "Set it up" in result["html"]
    assert 'class="cant"' not in result["there"] and "needs a model" not in result["there"]


def test_an_export_of_a_shape_has_no_subtitles() -> None:
    row = {"mode": "note", "text": "a b", "metadata_json": json.dumps({"shapes": {}})}
    with pytest.raises(ValueError):
        shapes.as_row(row, "list")
    assert "srt" in exports.FORMATS
