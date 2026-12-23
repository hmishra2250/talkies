"""Notes given to a person: what is in them, how "You" reads there, and how they are handed over
(share.py). No clipboard, mail program or file of this computer is touched."""

from __future__ import annotations

import base64
import json
import re
import sys
from urllib.parse import parse_qs, urlsplit

import pytest
from test_service import service

from talkies import ledger, outbound, share

SUMMARY = """**In short:** The pilot is going well. [12:30]

**Decisions**
- The importer gets a *dry run* before `anything` else

**Action items**
- [ ] You: send Priya your numbers
  - with the **chart**
- [x] Leo: turn it on

| Owner | Task |
|---|---|
| You | Write to Bo |
"""


def meeting(**more) -> dict:
    metadata = {
        "title": "Pilot review",
        "summary": SUMMARY,
        "summary_model": "gemma-4-e4b",
        "notes": "- she sounded *tired*",
        "voices": {"them-1": {"name": "Priya Raman"}},
        "segments": [
            {"speaker": "you", "start": 0, "end": 2, "text": "The importer gets a dry run"},
            {"speaker": "you", "start": 2, "end": 4, "text": "before anything else."},
            {"speaker": "them", "voice": "them-1", "start": 4, "end": 6, "text": "Good * idea."},
        ],
    }
    return {
        "id": 3,
        "mode": "meeting",
        "text": "The importer gets a dry run before anything else. Good * idea.",
        "edited_at": None,
        "created_at": "2026-12-22T15:00:00+00:00",
        "metadata_json": json.dumps({**metadata, **more}),
    }


@pytest.mark.parametrize(
    ("written", "read"),
    [
        ("You: send Priya your numbers", "Sam: send Priya their numbers"),
        ("**You:** send it", "**Sam:** send it"),
        ("You and Leo: write one page", "Sam and Leo: write one page"),
        ("You will send the plan", "Sam will send the plan"),
        ("You agreed to it, and you’re early", "Sam agreed to it, and you’re early"),
        ("You need to try your key", "Sam needs to try their key"),
        ("You've sent it. You're waiting for Bo.", "Sam has sent it. Sam is waiting for Bo."),
        ("Priya asked you to call", "Priya asked Sam to call"),
        ("Decision: You send it", "Decision: Sam sends it"),
        ("Priya said “you can do it”", "Priya said “you can do it”"),
        ("The youth club agreed", "The youth club agreed"),
        ("You", "Sam"),
    ],
)
def test_you_reads_as_the_users_name(written: str, read: str) -> None:
    said, still = share.as_others_read(written, "Sam")
    assert said == read
    assert still == ("you’re" in read)


@pytest.mark.parametrize(
    "text", ["You can import twice now", "Priya: bring your laptop", "It asks for your key"]
)
def test_what_may_not_be_the_user_is_left_and_marked(text: str) -> None:
    assert share.as_others_read(text, "Sam") == (text, True)


def test_the_write_up_alone_goes_in_without_markdowns_signs() -> None:
    made = share.paper(meeting(), me="Sam")
    text = share.as_text(made)
    assert made.facts.endswith("· Sam and Priya Raman")
    assert text.split("\n\n")[2:] == [
        "In short: The pilot is going well.",
        "Decisions\n• The importer gets a dry run before anything else",
        "Action items\n• Sam: send Priya their numbers\n   • with the chart\n"
        "• Leo: turn it on (done)",
        "Owner, Task\nSam, Write to Bo\n",
    ]
    for private in ("tired", "Good", "gemma", "12:30", "**", "[ ]", "No source"):
        assert private not in text
        assert private not in share.as_html(made)
    assert (
        "<ul><li>Sam: send Priya their numbers<ul><li>with the <b>chart</b></li></ul></li>"
        "<li>Leo: turn it on (done)</li></ul><table"
    ) in share.as_html(made)


def test_the_time_is_written_as_the_users_clock_has_it() -> None:
    assert "M · Sam" not in share.paper(meeting(), me="Sam").facts
    assert re.search(
        r" \d{1,2}:\d\d [AP]M · Sam", share.paper(meeting(), me="Sam", half_days=True).facts
    )


def test_my_notes_and_the_transcript_go_in_when_ticked() -> None:
    row = meeting()
    lines = json.loads(row["metadata_json"])["segments"]
    made = share.paper(row, parts=["mine", "transcript"], me="Sam", lines=lines)
    assert share.as_text(made).split("\n\n")[2:] == [
        "Sam’s notes\n• she sounded tired",
        "Transcript",
        "Sam: The importer gets a dry run before anything else.",
        "Priya Raman: Good * idea.\n",
    ]


def test_a_line_without_a_source_is_marked_for_the_user_and_can_be_left_out() -> None:
    made = share.paper(meeting(), me="Sam")
    marks = {part.text: part.marks for block in made.blocks for part in block.parts}
    assert marks["The importer gets a *dry run* before `anything` else"] == ()
    assert marks["Leo: turn it on (done)"] == (share.NO_SOURCE,)
    (dry,) = [p.id for b in made.blocks for p in b.parts if "dry run" in p.text]
    assert "Decisions" not in share.as_text(made.without([dry]))  # nothing is left under it


def test_what_is_written_cannot_be_html() -> None:
    row = meeting(title="<b>A</b>", summary='- <img src=x> [here](https://a.example/?q="x)')
    assert "<img" not in share.as_html(share.paper(row))
    assert "<h2>&lt;b&gt;A&lt;/b&gt;</h2>" in share.as_html(share.paper(row))
    assert share._inline("[here](https://a.example/)", shown=True) == "<u>here</u>"


@pytest.fixture
def given(tmp_path, monkeypatch):
    """The service with one meeting, what reached the clipboard, and what was opened."""

    instance = service(tmp_path, monkeypatch)
    row = meeting()

    def save(**more) -> int:
        metadata = {**json.loads(row["metadata_json"]), **more}
        return instance.store.save(
            mode="meeting", text=row["text"], audio_path=None, note_path=None,
            metadata=metadata, status="saved",
        )  # fmt: skip

    copied: list[tuple] = []
    opened: list[str] = []
    monkeypatch.setattr(share, "IS_MACOS", True)
    monkeypatch.setattr(share, "account_name", lambda: "Sam Rivera")
    monkeypatch.setattr(
        "talkies.macos_pasteboard.copy_rich",
        lambda html, text, *, here_only=False: copied.append((html, text, here_only)) or True,
    )
    monkeypatch.setattr("talkies.companion.open_target", lambda target, **_: opened.append(target))
    return instance, save, copied, opened


def ask(instance, what: str, ident: int, **more) -> dict:
    shown = instance.handle({"command": "share_show", "id": ident, **more})
    assert shown["ok"], shown
    more = {"name": shown["name"]["value"], "basis": shown["basis"], **more}
    return instance.handle({"command": f"share_{what}", "id": ident, **more})


def test_the_name_is_offered_then_kept_with_the_first_copy(given) -> None:
    instance, save, copied, _opened = given
    ident = save()
    shown = instance.handle({"command": "share_show", "id": ident})
    assert shown["name"] == {"value": "Sam", "kept": False, "matters": True}
    assert ask(instance, "copy", ident, name="Samira")["ok"]
    ((html, text, here_only),) = copied
    assert "Samira: send Priya" in text and "<li>Samira: send Priya" in html and not here_only
    kept = instance.handle({"command": "share_show", "id": ident})["name"]
    assert kept == {"value": "Samira", "kept": True, "matters": True}
    from talkies.config import load_config

    assert load_config().behavior.your_name == "Samira"


def test_nothing_is_given_that_was_not_shown(given) -> None:
    instance, save, copied, _opened = given
    ident = save()
    shown = instance.handle({"command": "share_show", "id": ident})
    instance.store.update_metadata(ident, {"summary": "- Something else"})
    late = instance.handle({"command": "share_copy", "id": ident, "basis": shown["basis"]})
    assert late == {"ok": False, "error": "It has changed since it was shown. Look at it again"}
    assert not copied


PEOPLE = {
    "self_known": True,
    "you": "Sam Rivera",
    "attendees": [
        {"name": "Sam Rivera", "email": "sam@example.com"},
        {"name": "Priya Raman", "email": "priya@example.com"},
        {"name": "Odd", "email": "a@example.com?bcc=b@example.com"},
    ],
}


def test_an_email_is_opened_with_the_notes_and_written_in_the_record(given) -> None:
    instance, save, copied, opened = given
    ident = save(calendar=PEOPLE)
    assert ask(instance, "mail", ident, to=True) == {"ok": True, "fits": True}
    assert ask(instance, "mail", ident)["ok"]
    link = urlsplit(opened[0])
    asked = parse_qs(link.query, strict_parsing=True)
    assert (link.scheme, link.path) == ("mailto", "priya@example.com")
    assert set(asked) == {"subject", "body"}
    assert asked["subject"][0].startswith("Pilot review, ")
    assert "• Sam: send Priya their numbers\r\n" in asked["body"][0]
    assert urlsplit(opened[1]).path == ""  # to nobody, unless asked
    assert not copied
    trip = ledger.trips(who="Your mail program", kinds=(), before=0, limit=5)[0]
    assert (trip["kind"], trip["why"]) == (outbound.HANDED, "share")


def test_notes_too_long_for_a_link_are_copied_and_an_empty_message_opened(given) -> None:
    instance, save, copied, opened = given
    ident = save(summary="\n".join(f"- Point {n} of a long meeting" for n in range(400)))
    assert ask(instance, "mail", ident) == {"ok": True, "fits": False}
    assert "Point 399" in copied[0][1] and "body=" not in opened[0]


def test_a_private_one_is_copied_for_this_mac_alone_and_never_put_in_an_email(given) -> None:
    instance, save, copied, opened = given
    ident = save(private=True)
    assert ask(instance, "copy", ident)["ok"] and copied[0][2] is True
    refused = ask(instance, "mail", ident)
    assert not refused["ok"] and "private" in refused["error"]
    assert not opened


def test_never_send_anything_stops_the_email_and_not_the_copy(given, monkeypatch) -> None:
    instance, save, copied, opened = given
    ident = save()
    monkeypatch.setattr(outbound, "never", lambda: True)
    refused = ask(instance, "mail", ident)
    assert not refused["ok"] and "Never send anything" in refused["error"]
    assert ask(instance, "copy", ident)["ok"]
    assert copied and not opened


def test_linux_gets_both_kinds_where_its_helper_can_and_else_the_words(given, monkeypatch) -> None:
    instance, save, copied, _opened = given
    ident = save()
    monkeypatch.setattr(share, "IS_MACOS", False)
    placed: list[dict] = []
    monkeypatch.setattr("talkies.injector._own_clipboard", lambda types: placed.append(types))
    assert ask(instance, "copy", ident)["ok"]
    assert set(placed[0]) == {"text/html", "text/plain;charset=utf-8"}
    assert instance.injector.value.startswith("Pilot review\n") and not copied


def test_what_goes_to_slack_is_what_was_shown(given, monkeypatch) -> None:
    instance, save, _copied, _opened = given
    ident = save()
    from talkies import destinations

    fields = {"kind": "slack", "name": "Team", "url": "https://hooks.slack.com/services/T/B/x"}
    place = destinations.save(fields)
    paper = {"parts": ["notes"], "out": [], "name": "Sam"}
    shown = instance.handle(
        {
            "command": "send_preview",
            "transcript_id": ident,
            "destination": place.id,
            "parts": ["notes"],
            "paper": paper,
        }
    )
    body = shown["preview"]["body"]
    assert "Sam: send Priya their numbers" in body
    assert "tired" not in body and "You:" not in body


@pytest.mark.skipif(sys.platform != "darwin", reason="drawn with the Mac's text system")
def test_a_long_write_up_is_a_pdf_of_several_pages(given) -> None:
    import Quartz
    from Foundation import NSData

    instance, save, _copied, _opened = given
    ident = save(summary="\n".join(["**Said**", *(f"- Point {n} of many" for n in range(90))]))
    made = ask(instance, "pdf", ident)
    assert made["name"].startswith("Pilot review, ") and made["name"].endswith(".pdf")
    data = base64.b64decode(made["pdf"])
    provider = Quartz.CGDataProviderCreateWithCFData(NSData.dataWithBytes_length_(data, len(data)))
    pages = Quartz.CGPDFDocumentGetNumberOfPages(Quartz.CGPDFDocumentCreateWithProvider(provider))
    assert pages in {3, 4}
