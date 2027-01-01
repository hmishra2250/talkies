"""A meeting's receipt: what Talkies has written down of where that call went (receipt.py)."""

from __future__ import annotations

import json
import re
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from test_service import service
from test_web_app import MEETING, run_page
from test_web_meeting import TALK

from talkies import cli, joining, ledger, outbound, receipt, share
from talkies.recording import ActiveRecording

LEDGER = Path(receipt.__file__).parent / "web/js/ledger.js"


@pytest.fixture
def talkies(tmp_path, monkeypatch):
    return service(tmp_path, monkeypatch)


def save(talkies, title: str = "Kickoff", *, ago: float = 0, **metadata) -> dict:
    began = datetime.now().astimezone() - timedelta(minutes=ago)
    ident = talkies.store.save(
        mode="meeting", text="Hello there.", audio_path=None, note_path=None, status="saved",
        duration_seconds=1925,
        metadata={"title": title, "meeting_started_at": began.isoformat(),
                  "model": "parakeet-tdt-0.6b-v3", **metadata},
    )  # fmt: skip
    return talkies.store.get(ident)


def since(days: float) -> None:
    with ledger.connect() as db:
        when = datetime.now().astimezone() - timedelta(days=days)
        ledger._say(db, since=when.isoformat(timespec="seconds"))


def left(*rows: dict, kind: str = outbound.SENT, who: str = "Anthropic", **more) -> int:
    items = [outbound.item(row) for row in rows]
    state = more.pop("state", ledger.DONE)
    return ledger.add(kind=kind, who=who, items=items, state=state, **more)


def text_of(row: dict) -> str:
    return receipt.markdown(receipt.of(row))


def test_a_call_nothing_left_about_says_so_with_the_date_and_the_limits(talkies) -> None:
    since(30)
    row = save(talkies, never_send=[True, True], summary="- Done", summary_model="Ollama · qwen3")
    text = text_of(row)
    assert text.startswith("# Receipt: Kickoff\n\nMade by Talkies on ")
    assert "A record, not a guarantee." in text
    assert "- Length: 32 minutes\n" in text
    assert "- Speech to text: Parakeet v3, on this computer" in text
    assert "Ollama · qwen3 (through a program on this computer)" in text
    assert "It was on when the recording began and when it was saved. It is off now." in text
    assert re.search(r"## What left the computer\n\nNone since \w{3} \d\d \w{3} \d{4}", text)
    assert "before the call began." in text
    assert all(f"- {one}" in text for one in receipt.CANT_SEE)


def test_every_line_about_the_call_is_there_and_no_other_meeting_is_named(talkies) -> None:
    since(30)
    row, other = save(talkies), save(talkies, "Zephyr pricing")
    left(row, why="write_up", via="Claude Code", words=1812)
    left(row, other, why="ask", words=90)
    left(row, who="Slack", why="send_to", via="Zephyr channel", what="notes", words=40)
    left(row, who="zephyr.html", why="collection", words=7, state=ledger.UNSENT)
    left(other, who="Zephyr Ltd", why="write_up", words=5)
    left(row, kind=outbound.READ, who="Codex", via="MCP", what="get_transcript", words=12)
    left(who="Codex", kind=outbound.READ, what="list_folders")
    text = text_of(row)
    assert "Anthropic, through Claude Code. To write up notes. 1,812 words" in text
    assert "90 words, of this and other recordings" in text
    assert "Slack. To a service that was set up for it. 40 words" in text
    assert "A page to be shared. For a page to be shared. 7 words. Couldn’t be" in text
    assert "Codex. Read its transcript. 12 words" in text
    assert "zephyr" not in text.casefold()
    assert "names given to destinations and shared pages are left out" in text
    assert "the record has 1 line that names no recording" in text
    assert text.count("\n- ") == 2 + 2 + 5 + len(receipt.CANT_SEE) and "None since" not in text


def test_what_an_assistant_read_while_it_was_recorded_is_its_own(talkies) -> None:
    row = save(talkies, ago=5)
    started = json.loads(row["metadata_json"])["meeting_started_at"]
    other = (datetime.now() - timedelta(days=1)).isoformat()
    for start in (started, other):
        ledger.add(kind=outbound.READ, who="Codex", what="live_meeting", items=[(None, start)])
    assert text_of(row).count("Followed it as it was recorded") == 1


def test_text_sent_to_be_edited_since_the_call_is_counted_as_it_may_be_from_it(talkies) -> None:
    since(30)
    row = save(talkies, ago=60)
    now = datetime.now().astimezone()

    def edit(state: str = ledger.DONE) -> int:
        items = [outbound.recording(now)]  # as daemon._edit_text has it
        return ledger.add(
            kind=outbound.SENT, who="Anthropic", why="edit", words=800, items=items, state=state
        )

    edit(ledger.BLOCKED)
    early = edit()
    with ledger.connect() as db:
        before = (now - timedelta(days=2)).isoformat(timespec="seconds")
        db.execute("UPDATE trips SET at = ?, until = ? WHERE id = ?", (before, before, early))
    assert "to be edited" not in text_of(row)
    edit()
    text = text_of(row)
    assert "None since" in text and "sent to be edited 1 time. Whether any of it was from" in text
    edit(ledger.FAILED)
    assert "sent to be edited 2 times." in text_of(row)


def test_a_line_stopped_twice_in_a_day_is_on_the_receipt_of_each_call(talkies, monkeypatch) -> None:
    since(30)
    rows = save(talkies), save(talkies, "Zephyr pricing")
    monkeypatch.setattr(outbound, "never", lambda: True)
    for row, words in zip((*rows, rows[0]), (100, 900, 5), strict=True):
        trip = outbound.Trip(
            outbound.SENT, "Anthropic", "write_up", words=words, items=(outbound.item(row),)
        )
        assert outbound.refused(trip)
    for row in rows:
        text = text_of(row)
        assert "1,005 words, of this and other recordings. 3 times. Stopped by" in text
        assert "None since" not in text
    assert len(ledger.trips()[0]["items"]) == 2


def test_a_record_begun_after_the_call_says_what_isnt_known(talkies) -> None:
    row = save(talkies, ago=600)
    ledger.clear()
    text = text_of(row)
    assert "None since" in text and "when it was cleared. That is after the call began" in text
    assert "Whether it was on during this call wasn’t noted" in text


def test_what_is_said_of_the_switch_and_of_the_notes() -> None:
    def notes(label: str) -> str:
        return receipt._notes_model({"summary": "x", "summary_model": label})

    assert notes("Anthropic Sonnet via Claude Code").endswith("(a cloud service)")
    assert "Ollama" in notes("Ollama · big:120b-cloud") and "can’t see" in notes("Ollama · b-cloud")
    assert "a cloud service; through a program" in notes("Ollama · a and OpenAI via Codex")
    assert receipt._notes_model({"summary_model": "x"}) == "none written by Talkies"
    assert "off at another" in receipt._never({"never_send": [True, False]})
    assert "was off when" in receipt._never({"never_send": [False, False]})
    assert "wasn’t noted" in receipt._never({"never_send": [True, True, None]})


def test_a_meeting_notes_the_switch_as_it_began_and_as_it_was_saved(talkies, monkeypatch) -> None:
    active = ActiveRecording(
        mode="meeting", started_at=datetime.now().astimezone(), path=None, never_send=True
    )
    monkeypatch.setattr(outbound, "never", lambda: False)
    ident = talkies._put_in_history(
        active, {}, text="Hello.", audio_path=None, note_path=None, status="saved"
    )
    row = talkies.store.get(ident)
    assert json.loads(row["metadata_json"])["never_send"] == [True, False]
    assert "off at another" in text_of(row)


def test_two_recordings_joined_keep_the_lines_of_both(talkies) -> None:
    first = save(talkies, ago=90, never_send=[True, True])
    second = save(talkies, ago=10, never_send=[True, False])
    left(second, why="write_up", words=3)
    joined = joining.join(talkies.store, first["id"], second["id"])
    assert "To write up notes. 3 words" in text_of(joined)
    assert json.loads(joined["metadata_json"])["never_send"] == [True, True, True, False]


def test_the_window_is_shown_it_and_copies_only_what_it_showed(talkies, monkeypatch) -> None:
    copied: list[tuple] = []
    monkeypatch.setattr(share, "_copy", lambda _service, _row, made: copied.append(made))
    row = save(talkies, "<b>Kick</b> off", private=True)
    shown = talkies.handle({"command": "receipt_show", "id": row["id"]})
    assert shown["ok"] and "&lt;b&gt;Kick" in shown["html"] and shown["name"].endswith(".md")
    asked = {"command": "receipt_copy", "id": row["id"], "basis": shown["basis"]}
    assert talkies.handle(asked)["ok"] and len(copied) == 1
    left(row, why="write_up", words=3)
    assert "has changed" in talkies.handle(asked)["error"] and len(copied) == 1
    monkeypatch.setattr(ledger, "connect", lambda: (_ for _ in ()).throw(OSError("no")))
    refused = talkies.handle({"command": "receipt_show", "id": row["id"]})
    assert "no receipt" in refused["error"]


def test_the_terminal_prints_it(talkies, capsys) -> None:
    row, hidden = save(talkies), save(talkies, "Quiet", private=True)

    def run(*line: str) -> int:
        args = cli.build_parser().parse_args(["receipt", *line])
        assert cli.only_reads(args)
        return receipt.run(args, open_store=lambda: talkies.store)

    assert run(str(row["id"])) == 0 and "# Receipt: Kickoff" in capsys.readouterr().out
    assert run(str(hidden["id"])) == 1 and "Quiet" not in capsys.readouterr().out
    assert run(str(hidden["id"]), "--include-private") == 0
    assert run("999") == 1


def test_it_has_words_for_all_that_the_windows_record_has() -> None:
    source = LEDGER.read_text(encoding="utf-8")

    def keys(table: str) -> set[str]:
        body = source.split(f"const {table} = {{\n", 1)[1].split("\n};", 1)[0]
        return set(re.findall(r"^  (\w+):", body, re.MULTILINE))

    nothing_of_yours = {"model", "calendar", "join", "update", "update_download", "update_page",
                        "get_answerer", "notes_model"}  # fmt: skip
    assert keys("WHY") - nothing_of_yours <= set(receipt.WHY)
    assert keys("READS") <= set(receipt.READ_BY)
    # Its last point is the date, which the receipt has beside the lines.
    limits = source.split('<ul class="note limits">', 1)[1].split("</ul>", 1)[0]
    assert limits.count("<li>") - 1 == len(receipt.CANT_SEE) - 1


def test_the_page_shows_it_then_copies_and_saves_it(tmp_path: Path) -> None:
    result = run_page(
        tmp_path,
        MEETING
        + TALK
        + """
receiptSheet.showModal = () => { receiptSheet.open = true; };
receiptSheet.close = () => { receiptSheet.open = false; };
H.routes["/api/receipt"] = () => ({ ok: true, basis: "b1", html: "<h2>Receipt: Kickoff</h2>",
  name: "Receipt.md", markdown: "# Receipt", private: false, pdf: false });
H.routes["/api/receipt/copy"] = () => ({ ok: true });
await open(talk());
const menu = moreMenu(shownItem());
await press({ action: "receipt-open" });
const shown = receiptSheet.innerHTML;
await RECEIPT_DOES.copy();
const sent = H.sent("/api/receipt/copy").map((one) => one.body);
H.routes["/api/receipt/copy"] = () => ({ ok: false, error: "It has changed since it was shown" });
await RECEIPT_DOES.copy();
const changed = receiptSheet.innerHTML;
closeReceipt();
return { menu, shown, sent, changed, open: receiptSheet.open, id: shownItem().id,
  failed: canReceipt({ mode: "meeting", status: "failed" }), note: canReceipt({ mode: "note" }) };
""",
    )
    assert 'data-action="receipt-open"' in result["menu"]
    assert "Receipt: Kickoff" in result["shown"] and "Print…" in result["shown"]
    assert "Save as Markdown" in result["shown"] and "Save as PDF" not in result["shown"]
    assert result["sent"] == [{"id": result["id"], "basis": "b1"}]
    assert "It has changed since" in result["changed"]
    assert not (result["open"] or result["failed"] or result["note"])
