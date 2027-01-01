"""Send to other tools: destinations saved and checked, what each one sends, and sending to a
local test server standing in for a webhook, Slack and Notion. Nothing here reaches the network
(conftest's no_network refuses it): Slack's and Notion's request formats are checked against
their public docs, not against Slack or Notion."""

from __future__ import annotations

import json
import logging
import stat
import threading
import time
from collections.abc import Iterator
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

from talkies import destinations
from talkies.destinations import Destination, DestinationError, Item, SendError

SLACK_URL = "https://hooks.slack.com/services/" + "T0DEMO000/B0DEMO000/abcdefGHIJKLmnopQRSTuvwx"
NOTION_KEY = "ntn_demo_0123456789abcdefghijklmnopqrstuvwxyzABCD"
PAGE_LINK = "https://www.notion.so/demo/Meeting-notes-0123456789abcdef0123456789abcdef"
PAGE_ID = "01234567-89ab-cdef-0123-456789abcdef"


class Recorder:
    """A local HTTP server: records each request, answers from a list of (status, body)."""

    def __init__(self) -> None:
        self.requests: list[dict[str, Any]] = []
        self.answers: list[tuple[int, Any]] = []
        self.delay = 0.0
        recorder = self

        class Handler(BaseHTTPRequestHandler):
            def _answer(self) -> None:
                length = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(length)
                recorder.requests.append(
                    {
                        "method": self.command,
                        "path": self.path,
                        "headers": dict(self.headers),
                        "body": json.loads(body) if body else None,
                    }
                )
                time.sleep(recorder.delay)
                status, answer = recorder.answers.pop(0) if recorder.answers else (200, "ok")
                data = (
                    answer
                    if isinstance(answer, bytes)
                    else (
                        answer.encode() if isinstance(answer, str) else json.dumps(answer).encode()
                    )
                )
                self.send_response(status)
                if 300 <= status < 400:
                    self.send_header("Location", "http://127.0.0.1:9/elsewhere")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            do_POST = do_PATCH = _answer

            def log_message(self, *_args: Any) -> None:
                return

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def server() -> Iterator[Recorder]:
    recorder = Recorder()
    yield recorder
    recorder.close()


ITEM = Item(
    id=12,
    kind="meeting",
    title="Acme weekly",
    created_at="2026-11-03T09:30:00+00:00",
    duration_seconds=1830.0,
    folder="Clients",
    notes="## Decisions\n- Ship the **beta** on Friday\n- [ ] Sam: release notes, by Thursday",
    my_notes="ask about <pricing> & dates",
    transcript="[00:00] You: Let's ship the beta.\n[00:04] Them: Agreed.",
)


# Saving and checking ---------------------------------------------------------------------


def test_destinations_are_saved_owner_only_and_shown_without_secrets() -> None:
    slack = destinations.save({"kind": "slack", "name": " Team  Slack ", "url": SLACK_URL})
    notion = destinations.save(
        {"kind": "notion", "name": "Notion", "token": NOTION_KEY, "parent_id": PAGE_LINK}
    )
    assert slack.name == "Team Slack" and not slack.auto_send
    assert notion.parent_id == PAGE_ID and notion.parent_kind == "page"
    path = destinations.destinations_path()
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    shown = json.dumps([d.public() for d in destinations.load()])
    assert SLACK_URL not in shown and NOTION_KEY not in shown and "B0DEMO000" not in shown
    assert destinations.load()[0].public()["where"] == "hooks.slack.com"
    assert destinations.load()[1].public()["where"] == "Notion page …abcdef"

    # Changing one without its secret keeps the secret saved.
    renamed = destinations.save({"id": slack.id, "name": "Design channel", "url": ""})
    assert renamed.url == SLACK_URL and renamed.kind == "slack"
    turned = destinations.set_auto(slack.id, True, ["notes", "transcript", "bogus"])
    assert turned.auto_send and turned.auto_parts == ("notes", "transcript")
    destinations.delete(notion.id)
    assert [d.name for d in destinations.load()] == ["Design channel"]
    with pytest.raises(DestinationError, match="no longer exists"):
        destinations.delete(notion.id)


@pytest.mark.parametrize(
    ("fields", "complaint", "field"),
    [
        ({"kind": "email", "name": "x"}, "Choose Webhook, Slack or Notion", "kind"),
        ({"kind": "webhook", "name": "", "url": "https://x.example"}, "Give it a name", "name"),
        ({"kind": "webhook", "name": "Hook", "url": ""}, "Paste the address", "url"),
        ({"kind": "webhook", "name": "Hook", "url": "ftp://x.example/a"}, "https://", "url"),
        ({"kind": "webhook", "name": "Hook", "url": "http://n8n.example/hook"}, "https://", "url"),
        ({"kind": "webhook", "name": "Hook", "url": "https://u:p@x.example/"}, "password", "url"),
        (
            {"kind": "slack", "name": "S", "url": "https://example.com/services/x"},
            "starts with https://hooks.slack.com/",
            "url",
        ),
        (
            {"kind": "slack", "name": "S", "url": "https://hooks.slack.com/other"},
            "isn't a Slack incoming webhook",
            "url",
        ),
        ({"kind": "notion", "name": "N", "token": "", "parent_id": PAGE_ID}, "key", "token"),
        ({"kind": "notion", "name": "N", "token": "a b", "parent_id": PAGE_ID}, "key", "token"),
        (
            {"kind": "notion", "name": "N", "token": NOTION_KEY, "parent_id": "my page"},
            "link, or its id",
            "parent",
        ),
    ],
)
def test_destinations_that_cant_work_are_refused(fields, complaint, field) -> None:
    with pytest.raises(DestinationError, match=complaint) as caught:
        destinations.save(fields)
    assert caught.value.field == field
    assert destinations.load() == []


def test_a_local_webhook_may_be_plain_http_and_names_are_unique() -> None:
    destinations.save({"kind": "webhook", "name": "n8n", "url": "http://localhost:5678/webhook/x"})
    with pytest.raises(DestinationError, match="already a destination called n8n"):
        destinations.save({"kind": "webhook", "name": "N8N", "url": "https://x.example/"})


def test_notion_ids_come_from_links_or_ids() -> None:
    assert destinations.notion_id(PAGE_LINK) == PAGE_ID
    assert destinations.notion_id(PAGE_LINK + "?pvs=4") == PAGE_ID
    assert destinations.notion_id(PAGE_ID.upper()) == PAGE_ID
    assert destinations.notion_id(PAGE_ID.replace("-", "")) == PAGE_ID


# What is sent -------------------------------------------------------------------------------


def test_the_webhook_gets_json_with_only_what_was_chosen() -> None:
    hook = Destination("abcdef123456", "webhook", "Zapier", url="https://hooks.example/c/1/2")
    both = destinations.build(hook, ITEM, ["notes", "transcript"]).requests[0].body
    assert both == {
        "source": "talkies",
        "type": "meeting",
        "id": 12,
        "title": "Acme weekly",
        "created_at": "2026-11-03T09:30:00+00:00",
        "duration_seconds": 1830.0,
        "folder": "Clients",
        "notes": ITEM.notes,
        "my_notes": ITEM.my_notes,
        "transcript": ITEM.transcript,
    }
    only = destinations.build(hook, ITEM, ["transcript"]).requests[0].body
    assert "notes" not in only and "my_notes" not in only
    bare = replace(ITEM, notes="", my_notes="")
    with pytest.raises(SendError, match="has no notes written up"):
        destinations.build(hook, bare, ["notes"])
    # Both asked for, one missing: what there is goes.
    assert "notes" not in destinations.build(hook, bare, ["notes", "transcript"]).requests[0].body
    with pytest.raises(SendError, match="Choose the notes"):
        destinations.build(hook, ITEM, [])


def test_slack_gets_its_own_markdown_escaped_and_cut_to_its_limit() -> None:
    slack = Destination("abcdef123456", "slack", "Slack", url=SLACK_URL)
    text = destinations.build(slack, ITEM, ["notes"]).requests[0].body["text"]
    assert text.splitlines()[0] == "*Acme weekly*  ·  Tue 03 Nov 2026, 09:30, 30 min  ·  Clients"
    assert "*Decisions*\n• Ship the *beta* on Friday\n☐ Sam: release notes" in text
    assert "ask about &lt;pricing&gt; &amp; dates" in text
    assert "Transcript" not in text
    long = replace(ITEM, transcript="[00:00] You: " + "word " * 20_000)
    cut = destinations.build(slack, long, ["transcript"]).requests[0].body["text"]
    assert len(cut) < 40_000 and cut.endswith("The rest is in Talkies._")


def test_notion_gets_a_page_of_blocks_and_the_rest_in_batches() -> None:
    notion = Destination("abcdef123456", "notion", "Notion", token=NOTION_KEY, parent_id=PAGE_ID)
    outgoing = destinations.build(notion, ITEM, ["notes", "transcript"])
    (request,) = outgoing.requests
    assert request.method == "POST" and request.url == "https://api.notion.com/v1/pages"
    assert request.headers["Authorization"] == f"Bearer {NOTION_KEY}"
    assert request.headers["Notion-Version"] == destinations.NOTION_VERSION
    body = request.body
    assert body["parent"] == {"page_id": PAGE_ID}
    assert body["properties"] == {
        "title": {"title": [{"type": "text", "text": {"content": "Acme weekly"}}]}
    }
    kinds = [block["type"] for block in body["children"]]
    assert kinds == [
        "paragraph",
        "heading_2",
        "heading_3",
        "bulleted_list_item",
        "to_do",
        "heading_2",
        "paragraph",
        "heading_2",
        "paragraph",
    ]
    bullet = body["children"][3]["bulleted_list_item"]["rich_text"]
    assert [piece["text"]["content"] for piece in bullet] == ["Ship the ", "beta", " on Friday"]
    assert bullet[1]["annotations"] == {"bold": True}
    assert body["children"][4]["to_do"]["checked"] is False
    assert outgoing.follow_on == []

    database = replace(notion, parent_kind="database", title_property="Meeting")
    body = destinations.build(database, ITEM, ["notes"]).requests[0].body
    assert body["parent"] == {"database_id": PAGE_ID}
    assert list(body["properties"]) == ["Meeting"]
    assert body["properties"]["Meeting"]["title"][0]["text"]["content"] == "Acme weekly"
    source = replace(notion, parent_kind="data_source")
    assert destinations.build(source, ITEM, ["notes"]).requests[0].body["parent"] == {
        "data_source_id": PAGE_ID
    }

    # A long meeting: whole lines in paragraphs of at most 2,000 characters, 100 blocks a request.
    lines = "\n".join(f"[00:{i % 60:02d}] Them: " + "x" * 300 for i in range(1200))
    long = destinations.build(notion, replace(ITEM, transcript=lines), ["transcript"])
    first = long.requests[0].body["children"]
    assert len(first) == 100 and [len(chunk) for chunk in long.follow_on] == [100, 2]
    texts = [
        b["paragraph"]["rich_text"][0]["text"]["content"]
        for b in first[2:] + long.follow_on[0] + long.follow_on[1]
    ]
    assert all(len(text) <= 2000 for text in texts)
    assert "\n".join(texts) == lines


def test_the_preview_shows_exactly_what_goes_with_the_secrets_masked() -> None:
    slack = Destination("abcdef123456", "slack", "Slack", url=SLACK_URL)
    preview = destinations.build(slack, ITEM, ["notes"]).preview()
    assert preview["method"] == "POST"
    assert preview["address"].startswith("https://hooks.slack.com/••••••")
    assert json.loads(preview["body"]) == destinations.slack_body(ITEM, ["notes"])
    assert SLACK_URL not in json.dumps(preview) and "B0DEMO000" not in json.dumps(preview)
    notion = Destination("abcdef123456", "notion", "N", token=NOTION_KEY, parent_id=PAGE_ID)
    lines = "\n".join("[00:00] Them: " + "y" * 1900 for _ in range(120))
    shown = destinations.build(notion, replace(ITEM, transcript=lines), ["transcript"]).preview()
    assert shown["headers"]["Authorization"] == "Bearer ••••••"
    assert NOTION_KEY not in json.dumps(shown)
    assert shown["more"].startswith("Then 1 more request, shown below")


# Sending, to a local server ------------------------------------------------------------------


def test_a_webhook_send_reaches_the_server(server: Recorder) -> None:
    hook = destinations.save({"kind": "webhook", "name": "n8n", "url": f"{server.url}/hook/x1"})
    outgoing = destinations.build(hook, ITEM, ["notes", "transcript"])
    assert destinations.deliver(outgoing) == "Sent to n8n"
    (request,) = server.requests
    assert request["method"] == "POST" and request["path"] == "/hook/x1"
    assert request["headers"]["Content-Type"] == "application/json; charset=utf-8"
    assert request["body"] == outgoing.requests[0].body


def test_slack_and_notion_requests_as_their_servers_see_them(server: Recorder) -> None:
    slack = Destination("abcdef123456", "slack", "Slack", url=f"{server.url}/services/T/B/x")
    destinations.deliver(destinations.build(slack, ITEM, ["notes"]))
    assert server.requests[-1]["body"] == destinations.slack_body(ITEM, ["notes"])

    notion = Destination("abcdef123456", "notion", "Notion", token=NOTION_KEY, parent_id=PAGE_ID)
    lines = "\n".join("[00:00] Them: " + "z" * 1900 for _ in range(150))
    outgoing = destinations.build(notion, replace(ITEM, transcript=lines), ["transcript"])
    server.answers = [(200, {"object": "page", "id": "new-page-id"}), (200, {}), (200, {})]
    destinations.deliver(outgoing, notion_api=f"{server.url}/v1")
    made, *added = server.requests[1:]
    assert (made["method"], made["path"]) == ("POST", "/v1/pages")
    assert made["headers"]["Authorization"] == f"Bearer {NOTION_KEY}"
    assert made["headers"]["Notion-Version"] == destinations.NOTION_VERSION
    assert [(r["method"], r["path"]) for r in added] == [
        ("PATCH", "/v1/blocks/new-page-id/children")
    ]
    assert len(made["body"]["children"]) + len(added[0]["body"]["children"]) == 2 + 150


@pytest.mark.parametrize(
    ("kind", "answer", "said"),
    [
        # A webhook's own words are left out (any server can echo anything back), and its own
        # wording of the status too: the standard one is used.
        (
            "webhook",
            (500, {"message": "workflow is off"}),
            "127.0.0.1 answered 500 Internal Server Error",
        ),
        ("webhook", (404, "no_service"), "127.0.0.1 answered 404 Not Found"),
        ("webhook", (302, ""), "it sent Talkies elsewhere, which Talkies doesn't follow"),
        ("slack", (404, "no_service"), "Slack answered 404 Not Found: no_service"),
        ("slack", (400, "invalid_payload"), "Slack answered 400 Bad Request: invalid_payload"),
    ],
)
def test_a_refused_send_says_why(server: Recorder, kind, answer, said) -> None:
    hook = Destination("abcdef123456", kind, "Hook", url=f"{server.url}/services/secret1")
    server.answers = [answer]
    with pytest.raises(SendError) as caught:
        destinations.deliver(destinations.build(hook, ITEM, ["notes"]))
    assert str(caught.value) == said or (said in str(caught.value) and answer[0] == 302)
    assert len(server.requests) == 1  # a redirect is not followed


def test_notion_errors_say_what_to_check(server: Recorder) -> None:
    notion = Destination("abcdef123456", "notion", "Notion", token=NOTION_KEY, parent_id=PAGE_ID)
    server.answers = [(404, {"object": "error", "message": "Could not find page"})]
    with pytest.raises(SendError, match="shared with the integration"):
        destinations.deliver(
            destinations.build(notion, ITEM, ["notes"]), notion_api=f"{server.url}/v1"
        )


def test_an_unreachable_or_slow_server_is_said_plainly(server: Recorder, monkeypatch) -> None:
    closed = Recorder()
    url = closed.url
    closed.close()
    hook = Destination("abcdef123456", "webhook", "Hook", url=f"{url}/hook/abcdef9")
    with pytest.raises(SendError, match=r"^Couldn't reach 127.0.0.1: Connection refused"):
        destinations.deliver(destinations.build(hook, ITEM, ["notes"]))
    monkeypatch.setattr(destinations, "TIMEOUT_SECONDS", 0.3)
    server.delay = 1.0
    slow = replace(hook, url=f"{server.url}/hook/abcdef9")
    with pytest.raises(SendError, match="didn't answer within 0.3 seconds"):
        destinations.deliver(destinations.build(slow, ITEM, ["notes"]))


def test_errors_never_carry_the_secret(server: Recorder) -> None:
    secret = "s3cr3t-Path-Token"
    hook = Destination("abcdef123456", "webhook", "Hook", url=f"{server.url}/hook/{secret}?k=v1")
    # A server that echoes the address it was sent to, in its error.
    server.answers = [(400, {"error": f"bad hook {server.url}/hook/{secret}?k=v1"})]
    with pytest.raises(SendError) as caught:
        destinations.deliver(destinations.build(hook, ITEM, ["notes"]))
    assert secret not in str(caught.value) and "k=v1" not in str(caught.value)
    error = caught.value
    # Nothing chained to it that a traceback in a log would print.
    assert error.__cause__ is None and (error.__context__ is None or error.__suppress_context__)


# The service: Send, auto-send after a write-up, private meetings, and the log ---------------


def _send(instance: Any, **request: Any) -> dict[str, Any]:
    """Send as the window does: the preview first, then Send with its fingerprint."""

    preview = instance.handle({"command": "send_preview", **request})
    assert preview["ok"], preview
    fingerprint = preview["preview"]["fingerprint"]
    return instance.handle({"command": "send_to", **request, "fingerprint": fingerprint})


def _saved_meeting(tmp_path: Path, monkeypatch) -> tuple[Any, int]:
    from test_service import _live_meeting

    monkeypatch.setattr("talkies.daemon.publish", lambda _state: None)
    instance = _live_meeting(tmp_path, monkeypatch)
    instance.handle({"command": "meeting_notes", "text": "- check the dates"})
    finished = instance.handle({"command": "stop"})
    return instance, int(finished["transcript_id"])


def test_send_sends_what_was_chosen_and_says_so_with_the_meeting(
    tmp_path: Path, monkeypatch, server: Recorder
) -> None:
    instance, meeting = _saved_meeting(tmp_path, monkeypatch)
    hook = destinations.save({"kind": "webhook", "name": "n8n", "url": f"{server.url}/hook/q9"})
    request = {"transcript_id": meeting, "destination": hook.id, "parts": ["transcript"]}
    preview = instance.handle({"command": "send_preview", **request})
    assert preview["ok"] and server.requests == []  # a preview sends nothing
    shown = json.loads(preview["preview"]["body"])
    assert shown["transcript"].startswith("[00:00] You: hello") and "notes" not in shown

    fingerprint = preview["preview"]["fingerprint"]
    sent = instance.handle({"command": "send_to", **request, "fingerprint": fingerprint})
    assert sent == {"ok": True, "sent": True, "message": "Sent to n8n"}
    assert server.requests[0]["body"] == shown  # exactly what the preview showed
    sends = json.loads(instance.store.get(meeting)["metadata_json"])["sends"]
    assert sends[hook.id] == {
        **sends[hook.id],
        "ok": True,
        "parts": ["transcript"],
        "auto": False,
        "name": "n8n",
    }

    server.answers = [(503, "busy")]
    failed = _send(instance, **request)
    assert failed == {
        "ok": False,
        "retry": True,
        "error": "127.0.0.1 answered 503 Service Unavailable",  # a webhook's own words left out
    }
    record = json.loads(instance.store.get(meeting)["metadata_json"])["sends"][hook.id]
    assert record["ok"] is False and record["error"] == failed["error"]
    # Kept when the meeting is transcribed again, like the notes.
    instance.handle({"command": "retry_transcript", "transcript_id": meeting})
    assert hook.id in json.loads(instance.store.get(meeting)["metadata_json"])["sends"]


@pytest.mark.parametrize(
    ("metadata", "sent"),
    [
        ({"title": "Harbour \ud83d"}, "Harbour"),
        ({"calendar": {"title": "\ud83dHarbour"}}, "Harbour"),
        ({"summary": "- the harbour \ud83d"}, "the harbour"),
        ({"notes": "- \ude00the harbour"}, "the harbour"),
        (
            {
                "segments": [
                    {"start": 0.0, "end": 2.0, "text": "Hi.", "speaker": "them", "voice": "them-1"}
                ],
                "voices": {"them-1": {"name": "Ana \ud83d"}},
            },
            "Ana",
        ),
    ],
    ids=["title", "calendar", "write-up", "notes", "name"],
)
def test_half_an_emoji_stops_no_send(
    tmp_path: Path, monkeypatch, server: Recorder, metadata: dict[str, Any], sent: str
) -> None:
    """A title or a note cut in two inside an emoji: History's JSON holds what is left of it,
    and what is sent, UTF-8, can't. Nothing of the meeting was sent then."""

    instance, meeting = _saved_meeting(tmp_path, monkeypatch)
    instance.store.update_metadata(meeting, metadata)
    row = instance.store.get(meeting)
    with pytest.raises(UnicodeEncodeError):  # as it is kept
        json.dumps(json.loads(row["metadata_json"]), ensure_ascii=False).encode("utf-8")
    parts = ["notes", "transcript"]

    hook = destinations.save({"kind": "webhook", "name": "n8n", "url": f"{server.url}/hook/q9"})
    result = _send(instance, transcript_id=meeting, destination=hook.id, parts=parts)
    assert result == {"ok": True, "sent": True, "message": "Sent to n8n"}
    slack = Destination("abcdef123456", "slack", "Slack", url=f"{server.url}/services/T/B/x")
    notion = Destination("abcdef123456", "notion", "Notion", token=NOTION_KEY, parent_id=PAGE_ID)
    for destination in (slack, notion):
        outgoing = destinations.build(destination, instance._send_item(row), parts)
        shown = json.loads(outgoing.preview()["body"].encode("utf-8"))
        destinations.deliver(outgoing, notion_api=f"{server.url}/v1")
        assert server.requests[-1]["body"] == shown  # exactly what the preview showed
    assert len(server.requests) == 3
    for request in server.requests:
        text = json.dumps(request["body"], ensure_ascii=False)
        assert sent in text and "\ufffd" not in text and text.encode("utf-8")


def test_whole_emoji_are_sent_as_they_are() -> None:
    item = replace(ITEM, title="Harbour 😀", folder=None, my_notes="👩‍👩‍👧 at 9")
    hook = Destination("abcdef123456", "webhook", "Hook", url="https://hooks.example/c/1/2")
    body = destinations.build(hook, item, ["notes"]).requests[0].body
    assert body["title"] == "Harbour 😀" and body["my_notes"] == "👩‍👩‍👧 at 9"
    assert body["folder"] is None


def test_private_meetings_and_dictations_are_never_sent(
    tmp_path: Path, monkeypatch, server: Recorder
) -> None:
    instance, meeting = _saved_meeting(tmp_path, monkeypatch)
    hook = destinations.save({"kind": "webhook", "name": "n8n", "url": f"{server.url}/hook/q9"})
    instance.handle({"command": "set_private", "private": True, "transcript_id": meeting})
    for command in ("send_preview", "send_to"):
        refused = instance.handle(
            {
                "command": command,
                "transcript_id": meeting,
                "destination": hook.id,
                "parts": ["transcript"],
            }
        )
        assert refused["ok"] is False and "private" in refused["error"]
    dictation = instance.store.save(
        mode="dictation", text="hi", audio_path=None, note_path=None, metadata={}
    )
    refused = instance.handle(
        {
            "command": "send_to",
            "transcript_id": dictation,
            "destination": hook.id,
            "parts": ["transcript"],
        }
    )
    assert "Only meetings and voice notes" in refused["error"]
    assert server.requests == []


def test_after_a_write_up_only_destinations_set_to_auto_send_get_it(
    tmp_path: Path, monkeypatch, server: Recorder
) -> None:
    from talkies.writeup import LocalModel

    instance, meeting = _saved_meeting(tmp_path, monkeypatch)
    states: list[dict[str, Any]] = []
    monkeypatch.setattr("talkies.daemon.publish", states.append)
    destinations.save({"kind": "webhook", "name": "Manual", "url": f"{server.url}/manual/1x"})
    auto = destinations.save({"kind": "webhook", "name": "Auto", "url": f"{server.url}/auto/1x"})
    destinations.set_auto(auto.id, True, ["notes"])
    local = LocalModel("Ollama", "http://127.0.0.1:11434/v1", "llama3.2")
    monkeypatch.setattr("talkies.daemon.find_model", lambda url, model: local)
    monkeypatch.setattr("talkies.llm.local.chat", lambda *_a, **_k: "**Decisions**\n- ship it")

    def write_up() -> None:
        assert instance.handle({"command": "write_up", "transcript_id": meeting})["ok"]
        for _ in range(200):
            if not instance.status()["writing_up"]:
                break
            time.sleep(0.02)

    write_up()
    assert [r["path"] for r in server.requests] == ["/auto/1x"]
    body = server.requests[0]["body"]
    assert body["notes"] == "**Decisions**\n- ship it" and body["my_notes"] == "- check the dates"
    assert "transcript" not in body
    assert states[-1]["message"] == "Sent to Auto"
    sends = json.loads(instance.store.get(meeting)["metadata_json"])["sends"]
    assert sends[auto.id]["auto"] is True

    # Made private since: the next write-up is not sent anywhere.
    instance.handle({"command": "set_private", "private": True, "transcript_id": meeting})
    write_up()
    assert len(server.requests) == 1


@pytest.mark.parametrize("private", [False, True])
def test_notes_written_automatically_reach_no_destination(
    tmp_path: Path, monkeypatch, server: Recorder, private: bool
) -> None:
    """Whatever a destination is set to get, nothing leaves that nobody asked for."""

    from talkies.writeup import LocalModel

    instance, meeting = _saved_meeting(tmp_path, monkeypatch)
    hook = destinations.save({"kind": "webhook", "name": "CRM", "url": f"{server.url}/crm/1x"})
    destinations.set_auto(hook.id, True, ["notes", "transcript"])
    if private:
        instance.handle({"command": "set_private", "private": True, "transcript_id": meeting})
    local = LocalModel("Ollama", "http://127.0.0.1:11434/v1", "llama3.2")
    monkeypatch.setattr("talkies.daemon.find_model", lambda url, model: local)
    monkeypatch.setattr("talkies.llm.local.chat", lambda *_a, **_k: "**Decisions**\n- ship it")
    instance._auto_analyze_meeting(meeting)
    for _ in range(200):
        if not instance.analysis.status()["running"]:
            break
        time.sleep(0.02)
    metadata = json.loads(instance.store.get(meeting)["metadata_json"])
    assert metadata["summary"] and not metadata.get("sends")
    assert server.requests == []


def test_no_secret_reaches_the_log(tmp_path: Path, monkeypatch, server: Recorder, caplog) -> None:
    instance, meeting = _saved_meeting(tmp_path, monkeypatch)
    caplog.set_level(logging.DEBUG)
    path_secret = "hookSecretPath123"
    hook = destinations.save(
        {"kind": "webhook", "name": "n8n", "url": f"{server.url}/hook/{path_secret}?token=QWERTY99"}
    )
    notion = destinations.save(
        {"kind": "notion", "name": "Notion", "token": NOTION_KEY, "parent_id": PAGE_ID}
    )
    monkeypatch.setattr(destinations, "NOTION_API", f"{server.url}/v1")
    server.answers = [
        (500, {"message": f"no hook at /hook/{path_secret}?token=QWERTY99"}),
        (200, "ok"),
        (401, {"message": f"API token {NOTION_KEY} is invalid"}),
    ]
    results = [
        _send(instance, transcript_id=meeting, destination=d.id, parts=["transcript"])
        for d in (hook, hook, notion)
    ]
    assert [r["ok"] for r in results] == [False, True, False]
    stored = instance.store.get(meeting)["metadata_json"]
    for secret in (path_secret, "QWERTY99", NOTION_KEY):
        assert secret not in caplog.text
        assert secret not in json.dumps(results)
        assert secret not in stored
    assert "Sending #" in caplog.text and "failed" in caplog.text  # it was logged, masked
    # The Notion key went in the Authorization header, where it belongs, and nowhere else.
    assert server.requests[-1]["headers"]["Authorization"] == f"Bearer {NOTION_KEY}"


# What Codex's review found, each kept fixed -------------------------------------------------


def test_a_send_stops_before_any_request_once_the_item_is_private(server: Recorder) -> None:
    notion = Destination("abcdef123456", "notion", "Notion", token=NOTION_KEY, parent_id=PAGE_ID)
    lines = "\n".join("[00:00] Them: " + "z" * 1900 for _ in range(250))
    outgoing = destinations.build(notion, replace(ITEM, transcript=lines), ["transcript"])
    assert len(outgoing.follow_on) == 2
    server.answers = [(200, {"id": "new-page"})] * 3
    asked = iter(["", "This is private"])  # made private after the page was made
    with pytest.raises(SendError) as caught:
        destinations.deliver(
            outgoing, notion_api=f"{server.url}/v1", proceed=lambda: next(asked, "stop")
        )
    assert len(server.requests) == 1
    assert str(caught.value).startswith("This is private. Notion has a page with only the first")


def test_send_is_refused_when_the_item_changed_since_its_preview(
    tmp_path: Path, monkeypatch, server: Recorder
) -> None:
    instance, meeting = _saved_meeting(tmp_path, monkeypatch)
    hook = destinations.save({"kind": "webhook", "name": "n8n", "url": f"{server.url}/hook/q9"})
    request = {"transcript_id": meeting, "destination": hook.id, "parts": ["transcript"]}
    seen = instance.handle({"command": "send_preview", **request})["preview"]["fingerprint"]
    instance.store.update_text(meeting, "[00:00] You: something else entirely")
    changed = instance.handle({"command": "send_to", **request, "fingerprint": seen})
    assert changed["ok"] is False and changed["changed"] is True
    # A new address for the destination counts too, and so does no preview at all.
    seen = instance.handle({"command": "send_preview", **request})["preview"]["fingerprint"]
    destinations.save({"id": hook.id, "name": "n8n", "url": f"{server.url}/hook/other"})
    assert instance.handle({"command": "send_to", **request, "fingerprint": seen})["changed"]
    assert instance.handle({"command": "send_to", **request})["changed"]
    assert server.requests == []


def test_auto_send_reads_each_destination_again_before_its_turn(
    tmp_path: Path, monkeypatch, server: Recorder
) -> None:
    instance, meeting = _saved_meeting(tmp_path, monkeypatch)
    instance.store.update_metadata(meeting, {"summary": "- ship it"})
    first = destinations.save({"kind": "webhook", "name": "A", "url": f"{server.url}/a/111111"})
    second = destinations.save({"kind": "webhook", "name": "B", "url": f"{server.url}/b/222222"})
    destinations.set_auto(first.id, True, ["notes", "transcript"])
    destinations.set_auto(second.id, True, ["notes", "transcript"])
    plain = destinations.deliver

    def deliver_then_change(outgoing, **kwargs):
        result = plain(outgoing, **kwargs)
        if outgoing.destination.id == first.id:  # while A was sending, B was turned off
            destinations.set_auto(second.id, False)
        return result

    monkeypatch.setattr(destinations, "deliver", deliver_then_change)
    instance._auto_send(meeting)
    assert [r["path"] for r in server.requests] == ["/a/111111"]

    # What it gets is read then too: notes only now, so no transcript goes.
    destinations.set_auto(first.id, False)
    destinations.set_auto(second.id, True, ["notes"])
    instance._auto_send(meeting)
    assert server.requests[-1]["path"] == "/b/222222"
    assert "transcript" not in server.requests[-1]["body"]


def test_two_sends_at_once_each_keep_their_result(tmp_path: Path, monkeypatch) -> None:
    instance, meeting = _saved_meeting(tmp_path, monkeypatch)
    threads = [
        threading.Thread(
            target=instance._record_send, args=(meeting, f"dest{i:08d}", {"ok": True, "n": i})
        )
        for i in range(8)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    sends = json.loads(instance.store.get(meeting)["metadata_json"])["sends"]
    assert sorted(sends) == [f"dest{i:08d}" for i in range(8)]


def test_notion_keeps_every_piece_and_each_request_under_its_size_limit() -> None:
    notion = Destination("abcdef123456", "notion", "Notion", token=NOTION_KEY, parent_id=PAGE_ID)
    spans = " ".join(f"**b{i}** plain{i}" for i in range(150))  # 300 pieces in one paragraph
    body = destinations.build(notion, replace(ITEM, notes=spans, my_notes=""), ["notes"])
    texts = [
        piece["text"]["content"]
        for block in body.requests[0].body["children"]
        for piece in block[block["type"]]["rich_text"]
    ]
    assert "".join(texts).endswith("**b149** plain149".replace("**", "")[-12:])
    assert all(
        len(block[block["type"]]["rich_text"]) <= 100 for block in body.requests[0].body["children"]
    )
    # Three bytes a character: 100 full paragraphs would be about 600 KB, over Notion's 500 KB.
    lines = "\n".join("[00:00] Them: " + "日" * 1900 for _ in range(150))
    outgoing = destinations.build(notion, replace(ITEM, transcript=lines), ["transcript"])
    for children in [outgoing.requests[0].body["children"], *outgoing.follow_on]:
        size = len(json.dumps({"children": children}, ensure_ascii=False).encode("utf-8"))
        assert len(children) <= 100 and size < 500_000
    preview = outgoing.preview()
    assert len(preview["follow_on"]) == len(outgoing.follow_on) >= 1  # every request shown
    assert preview["follow_on"][0]["method"] == "PATCH"


def test_a_destinations_file_that_cant_be_read_is_not_written_over() -> None:
    destinations.save({"kind": "slack", "name": "Team", "url": SLACK_URL})
    path = destinations.destinations_path()
    damaged = path.read_text().replace('"kind": "slack"', '"kind": "pigeon"')
    path.write_text(damaged)
    assert destinations.load() == []  # sending uses none of it
    with pytest.raises(DestinationError, match="can't read destinations.json"):
        destinations.save({"kind": "webhook", "name": "Hook", "url": "https://x.example/a"})
    assert path.read_text() == damaged  # the Slack address is still there to fix


def test_make_private_never_lands_between_the_last_check_and_a_request(
    tmp_path: Path, monkeypatch, server: Recorder
) -> None:
    """Make Private either completes before a send's request starts (and nothing is sent) or
    waits until it has started: never acknowledged while a request it should stop goes out."""

    import http.client

    instance, meeting = _saved_meeting(tmp_path, monkeypatch)
    hook = destinations.save({"kind": "webhook", "name": "n8n", "url": f"{server.url}/hook/q9"})
    request = {"transcript_id": meeting, "destination": hook.id, "parts": ["transcript"]}
    fingerprint = instance.handle({"command": "send_preview", **request})["preview"]["fingerprint"]
    seen: dict[str, Any] = {}
    real_get = instance.store.get
    real_request = http.client.HTTPConnection.request
    plain_deliver = destinations.deliver

    def make_private() -> None:
        instance.handle({"command": "set_private", "transcript_id": meeting, "private": True})
        seen["acknowledged"] = time.monotonic()

    def get(transcript_id: int):
        row = real_get(transcript_id)
        # The send's last check has read the meeting: the user makes it private now.
        if seen.get("delivering") and "thread" not in seen:
            seen["thread"] = threading.Thread(target=make_private)
            seen["thread"].start()
            seen["thread"].join(0.5)
        return row

    def deliver(outgoing, **kwargs):
        seen["delivering"] = True
        return plain_deliver(outgoing, **kwargs)

    def started(self, *args, **kwargs):
        seen.setdefault("started", time.monotonic())
        return real_request(self, *args, **kwargs)

    monkeypatch.setattr(instance.store, "get", get)
    monkeypatch.setattr(destinations, "deliver", deliver)
    monkeypatch.setattr(http.client.HTTPConnection, "request", started)
    instance.handle({"command": "send_to", **request, "fingerprint": fingerprint})
    seen["thread"].join(5)
    assert "acknowledged" in seen
    if "started" in seen:
        assert seen["started"] < seen["acknowledged"], "made private, then sent anyway"
    else:
        assert server.requests == []
    assert json.loads(real_get(meeting)["metadata_json"])["private"] is True


def test_a_send_never_goes_on_for_the_next_recording_that_takes_a_deleted_id(
    tmp_path: Path, monkeypatch, server: Recorder
) -> None:
    from datetime import datetime, timedelta

    instance, meeting = _saved_meeting(tmp_path, monkeypatch)
    hook = destinations.save({"kind": "webhook", "name": "n8n", "url": f"{server.url}/hook/q9"})
    request = {"transcript_id": meeting, "destination": hook.id, "parts": ["transcript"]}
    fingerprint = instance.handle({"command": "send_preview", **request})["preview"]["fingerprint"]
    plain = destinations.deliver

    def deliver(outgoing, **kwargs):
        # Deleted permanently as the send starts, and a new sound kept under the same id, as
        # an older Talkies on the same database gives it.
        instance.store.set_status(meeting, "cancelled")
        assert instance.handle({"command": "delete_permanently", "transcript_id": meeting})["ok"]
        reused = instance.store.save(
            mode="meeting",
            text="someone else's meeting",
            audio_path=None,
            note_path=None,
            metadata={},
            created_at=datetime.now().astimezone() + timedelta(minutes=1),
        )
        assert reused != meeting
        with instance.store._connect() as connection:
            connection.execute("UPDATE transcripts SET id = ? WHERE id = ?", (meeting, reused))
        return plain(outgoing, **kwargs)

    monkeypatch.setattr(destinations, "deliver", deliver)
    sent = instance.handle({"command": "send_to", **request, "fingerprint": fingerprint})
    assert sent["ok"] is False and "deleted" in sent["error"]
    assert server.requests == []
