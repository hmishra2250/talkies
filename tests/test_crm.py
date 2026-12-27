"""Explicit associations and preview-only CRM bridge, with no external delivery."""

import json
from dataclasses import replace

import pytest
from test_destinations import ITEM, _saved_meeting
from test_retry_turns import again, saved
from test_service import service

from talkies import cli, crm, destinations, recording_inbox, share

URL = "https://example.com/secret-hook"


@pytest.mark.parametrize(
    "raw",
    [
        None,
        {"email": "a@b"},
        {"deal_id": 4},
        {"contact_id": ""},
        {"company_id": "x\n"},
        {"deal_id": "x" * 201},
    ],
)
def test_ids_are_explicit_bounded_strings(raw):
    with pytest.raises(ValueError):
        crm.clean_ids(raw)


def test_existing_webhook_shape_is_unchanged_without_crm():
    body = destinations.webhook_body(ITEM, ["notes"])
    assert "crm" not in body and "sync" not in body


def test_payload_has_stable_key_and_content_revision():
    item = replace(ITEM, crm={"deal_id": "D123"}, sync_key="talkies-stable")
    first = destinations.webhook_body(item, ["notes"])
    assert first == destinations.webhook_body(item, ["notes"])
    newer = destinations.webhook_body(replace(item, notes="Updated notes"), ["notes"])
    assert newer["sync"]["key"] == first["sync"]["key"]
    assert newer["sync"]["revision"] != first["sync"]["revision"]
    assert first["crm"] == {"deal_id": "D123"}
    reassociated = destinations.webhook_body(replace(item, crm={"deal_id": "D456"}), ["notes"])
    assert reassociated["sync"]["revision"] != first["sync"]["revision"]


def test_service_preserves_key_previews_links_and_invalidates_stale_preview(tmp_path, monkeypatch):
    instance, meeting = _saved_meeting(tmp_path, monkeypatch)
    monkeypatch.setattr(destinations, "deliver", lambda *a, **kw: pytest.fail("sent externally"))
    dest = destinations.save(
        {"kind": "webhook", "name": "CRM", "url": "https://example.com/secret-hook"}
    )
    link = {"command": "crm_link", "transcript_id": meeting, "crm": {"deal_id": "D1"}}
    first = instance.handle(link)
    assert first["ok"]
    request = {"transcript_id": meeting, "destination": dest.id, "parts": ["transcript"]}
    preview = instance.handle({"command": "send_preview", **request})["preview"]
    body = json.loads(preview["body"])
    assert body["crm"] == {"deal_id": "D1"}
    assert body["sync"]["key"] == first["sync_key"]
    changed = instance.handle({**link, "crm": {"contact_id": "C1", "company_id": "ACME"}})
    assert changed["sync_key"] == first["sync_key"]
    refused = instance.handle(
        {"command": "send_to", **request, "fingerprint": preview["fingerprint"]}
    )
    assert not refused.get("sent")
    assert instance.handle({**link, "crm": {}})["sync_key"] == first["sync_key"]
    row = instance.store.get(meeting)
    assert "crm" not in json.loads(row["metadata_json"])
    instance.store.update_metadata(meeting, {"private": True})
    assert not instance.handle(link)["ok"]
    assert not instance.handle({"command": "send_preview", **request})["ok"]


def test_a_meeting_transcribed_again_keeps_its_links_key_and_checksum(tmp_path, monkeypatch):
    instance = service(tmp_path, monkeypatch)
    instance.transcriber.transcribe = lambda _path: ("Heard anew.", {"model": "new"})
    meeting = saved(instance, tmp_path, seconds=2, mode="meeting", metadata={"inbox_sha256": "ab"})
    link = {"command": "crm_link", "transcript_id": meeting, "crm": {"deal_id": "D1"}}
    key = instance.handle(link)["sync_key"]
    assert again(instance, meeting)["ok"]
    row = instance.store.get(meeting)
    kept = json.loads(row["metadata_json"])
    assert row["text"] == "Heard anew." and kept["crm"] == {"deal_id": "D1"}
    assert (kept["crm_sync_key"], kept["inbox_sha256"]) == (key, "ab")
    assert instance.handle(link)["sync_key"] == key  # else the receiver makes a second activity


def test_a_note_from_the_inbox_is_known_by_its_checksum_whichever_text_it_has(
    tmp_path, monkeypatch
):
    instance = service(tmp_path, monkeypatch)
    instance.transcriber.transcribe = lambda _path: ("Heard anew.", {"model": "new"})
    note = saved(instance, tmp_path, seconds=2, mode="note", metadata={"inbox_sha256": "ab"})
    assert again(instance, note)["ok"]
    assert recording_inbox.known(instance.store, "ab")
    assert instance.handle({"command": "put_back_transcript", "transcript_id": note})["ok"]
    row = instance.store.get(note)
    assert row["text"] == "As it was."
    assert json.loads(row["metadata_json"])["inbox_sha256"] == "ab"


def test_cli_only_asks_for_metadata_and_preview_never_send(monkeypatch, capsys):
    requests = []
    monkeypatch.setattr(cli, "_first_run", lambda *a: pytest.fail("started service"))

    def ask(request):
        requests.append(request)
        if request["command"] == "crm_link":
            return {"ok": True, "crm": request["crm"], "sync_key": "stable"}
        return {"ok": True, "preview": {"destination": {"kind": "webhook"}, "body": "{}"}}

    monkeypatch.setattr(cli, "ask_running", ask)
    assert cli.main(["crm", "12", "--deal", "123", "--company", "acme"]) == 0
    assert cli.main(["crm", "12", "--preview", "abc", "--transcript"]) == 0
    assert [r["command"] for r in requests] == ["crm_link", "send_preview"]
    assert requests[0]["crm"] == {"deal_id": "123", "company_id": "acme"}
    assert requests[1]["paper"] == {"parts": ["notes", "transcript"]}
    assert "stable" in capsys.readouterr().out
    assert cli.main(["crm", "12", "--clear"]) == 0
    assert requests[-1]["crm"] == {}


@pytest.fixture
def linked(tmp_path, monkeypatch, capsys):
    instance, meeting = _saved_meeting(tmp_path, monkeypatch)
    monkeypatch.setattr(cli, "ask_running", instance.handle)
    monkeypatch.setattr(cli.outbound, "guard", lambda: None)
    instance.store.update_metadata(meeting, {"summary": "## Decisions\n\n- You send the plan"})

    def run(*args):
        code = cli.main(["crm", str(meeting), *args])
        return code, *capsys.readouterr()

    return instance, meeting, run


def test_crm_with_no_options_shows_what_is_attached(linked):
    _, _, run = linked
    assert json.loads(run()[1]) == {"crm": {}, "sync_key": None}
    run("--deal", "D1", "--contact", "C1")
    code, out, _ = run()
    assert code == 0 and json.loads(out)["crm"] == {"deal_id": "D1", "contact_id": "C1"}


def test_a_preview_is_shown_not_obeyed_by_the_terminal(monkeypatch, capsys):
    preview = {"destination": {"kind": "webhook"}, "body": "Pri\x9b2J \u202eRaman"}
    monkeypatch.setattr(cli, "ask_running", lambda _request: {"ok": True, "preview": preview})
    assert cli.main(["crm", "12", "--preview", "abc"]) == 0
    out = capsys.readouterr().out
    assert not set("\x9b\u202e") & set(out) and json.loads(out) == preview


def test_a_private_meetings_links_can_be_seen_and_cleared_but_not_added(linked):
    instance, meeting, run = linked
    run("--deal", "D1")
    instance.store.update_metadata(meeting, {"private": True})
    assert json.loads(run()[1])["crm"] == {"deal_id": "D1"}
    assert run("--deal", "D2")[0] == 1
    assert run("--clear")[0] == 0
    assert "crm" not in json.loads(instance.store.get(meeting)["metadata_json"])
    assert run("--preview", "anything")[0] == 1


def test_a_preview_is_asked_for_by_name_and_is_what_share_sends(linked, monkeypatch):
    instance, meeting, run = linked
    code, _, err = run("--preview", "Big client CRM")
    assert code == 1 and "Add a destination in" in err
    hook = destinations.save({"kind": "webhook", "name": "Big client CRM", "url": URL})
    destinations.save({"kind": "webhook", "name": "Zap", "url": URL})
    run("--deal", "D1")
    code, _, err = run("--preview", "Bigger")
    assert code == 1
    assert (
        err
        == "talkies crm: There is no destination called Bigger. There are: Big client CRM, Zap\n"
    )
    sent = []
    monkeypatch.setattr(share, "account_name", lambda: "Asha Example")
    monkeypatch.setattr(destinations, "deliver", lambda out, **_: sent.append(out) or "Sent")
    for extra in ([], ["--transcript"]):
        code, out, _ = run("--preview", "big client crm", *extra)
        preview = json.loads(out)
        assert code == 0 and "check the dates" not in preview["body"]  # your own notes stay
        # What Share, Send to asks for (web/js/share.js, send) with this fingerprint.
        parts = ["notes", "transcript"] if extra else ["notes"]
        name = share.show(instance, {"id": meeting, "parts": parts})["name"]["value"]
        assert name == "Asha" and "Asha" in preview["body"]
        shared = {"parts": parts, "out": [], "name": name}
        answer = instance.handle(
            {
                "command": "send_to",
                "transcript_id": meeting,
                "destination": hook.id,
                "parts": ["notes"],
                "paper": shared,
                "fingerprint": preview["fingerprint"],
            }
        )
        assert answer["ok"], answer
    assert len(sent) == 2
