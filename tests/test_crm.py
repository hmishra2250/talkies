"""Explicit associations and preview-only CRM bridge, with no external delivery."""

import json
from dataclasses import replace

import pytest
from test_destinations import ITEM, _saved_meeting

from talkies import cli, crm, destinations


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
    assert requests[1]["parts"] == ["notes", "transcript"]
    assert "stable" in capsys.readouterr().out
