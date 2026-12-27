"""Written copies are opt-in and based on the current saved transcript only."""

from pathlib import Path
from threading import Lock
from types import SimpleNamespace
from unittest.mock import Mock
from urllib.error import HTTPError

import pytest
from test_dashboard import TOKEN, FakeService, _read_json, _send_json

from talkies import window_home
from talkies.dashboard import start_dashboard
from talkies.store import TranscriptStore


def test_local_preview_and_copy_never_replace_or_paste(tmp_path: Path) -> None:
    store = TranscriptStore(tmp_path / "history.sqlite3")
    service = FakeService(store)
    original = (
        "Do not deploy. Use port eight zero eight zero.\n"
        "  Run with double dash log dash level equals info"
    )
    key = store.save(
        mode="dictation",
        status="pasted",
        text=original,
        metadata={"private": True},
        audio_path=None,
        note_path=None,
    )
    handle = start_dashboard(service, port=0, token=TOKEN)
    try:
        base = f"{handle.url}api/transcripts/{key}"
        before = _read_json(base)["item"]
        preview = _read_json(f"{base}/written")
        assert preview["text"] == "Do not deploy. Use port 8080.\n  Run with --log-level=info"
        assert preview["shown"] == before["shown"]
        assert _read_json(base)["item"]["text"] == original
        assert not service.requests
        _send_json(f"{handle.url}api/clipboard", "POST", {"text": preview["text"], "paste": True})
        assert service.requests == [{"command": "copy_update", "text": preview["text"]}]
        injector = Mock()
        assert window_home.run(SimpleNamespace(injector=injector), service.requests[0])["ok"]
        injector.inject.assert_called_once_with(preview["text"], paste=False)
    finally:
        handle.shutdown()


def test_preview_excludes_ineligible_and_overlong_text(tmp_path: Path) -> None:
    store = TranscriptStore(tmp_path / "history.sqlite3")
    handle = start_dashboard(store, port=0, token=TOKEN)
    try:
        for mode, status, text in (
            ("meeting", "saved", "Do not run."),
            ("note", "cancelled", "Private draft"),
            ("dictation", "failed", "Unfinished"),
            ("dictation", "saved", "x" * 12001),
        ):
            key = store.save(
                mode=mode,
                text=text,
                audio_path=None,
                note_path=None,
                metadata={},
                status=status,
            )
            with pytest.raises(HTTPError) as error:
                _read_json(f"{handle.url}api/transcripts/{key}/written")
            assert error.value.code == 400
        with pytest.raises(HTTPError) as missing:
            _read_json(f"{handle.url}api/transcripts/999/written")
        assert missing.value.code == 404
    finally:
        handle.shutdown()


def checked_service(store: TranscriptStore) -> SimpleNamespace:
    return SimpleNamespace(
        store=store, _copy=Mock(), _writing_lock=Lock(), _privacy_lock=Lock(), _deleting=set()
    )


def test_check_copy_rereads_privacy_and_requires_same_transcript(tmp_path: Path) -> None:
    from talkies import earlier_text

    store = TranscriptStore(tmp_path / "history.sqlite3")
    text = "Use port eight zero eight zero. Ask jules@example.org"
    key = store.save(
        mode="note",
        status="saved",
        text=text,
        metadata={"private": True},
        audio_path=None,
        note_path=None,
    )
    service = checked_service(store)
    row = store.get(key)
    request = {"command": "copy_checked", "transcript_id": key, "shown": earlier_text.shown(row)}
    assert window_home.run(service, {**request, "written": True})["ok"]
    service._copy.assert_called_once_with(row, "Use port 8080. Ask jules@example.org")
    service._copy.reset_mock()
    assert window_home.run(service, {**request, "detail": "jules@example.org"})["ok"]
    service._copy.assert_called_once_with(row, "jules@example.org")
    service._copy.reset_mock()
    for invalid in ({"detail": "invented"}, {"detail": " "}, {"written": True, "shown": ""}):
        assert not window_home.run(service, {**request, **invalid})["ok"]
    store.update_text(key, "Use port nine zero nine zero.")
    assert not window_home.run(service, {**request, "written": True})["ok"]
    assert not window_home.run(service, {**request, "detail": "jules@example.org"})["ok"]
    service._copy.assert_not_called()


def test_copy_snippet_keeps_indentation() -> None:
    injector = Mock()
    service = SimpleNamespace(injector=injector)
    name, _ = window_home.WRITES["/api/clipboard"]
    text = "    if ready:\n        return value\n"
    assert window_home.run(service, {"command": name, "text": text})["ok"]
    assert not window_home.run(service, {"command": name, "text": "  "})["ok"]
    injector.inject.assert_called_once_with(text, paste=False)


def test_privacy_change_or_removal_during_preview_is_respected(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from talkies import earlier_text, written
    from talkies.store import is_private

    store = TranscriptStore(tmp_path / "history.sqlite3")
    key = store.save(
        mode="note",
        status="saved",
        text="Use port eight zero eight zero",
        metadata={},
        audio_path=None,
        note_path=None,
    )
    service = checked_service(store)
    request = {
        "command": "copy_checked",
        "transcript_id": key,
        "written": True,
        "shown": earlier_text.shown(store.get(key)),
    }
    preview = written.preview

    def make_private(row):
        store.update_metadata(key, {"private": True})
        return preview(row)

    monkeypatch.setattr(written, "preview", make_private)
    assert window_home.run(service, request)["ok"]
    assert is_private(service._copy.call_args.args[0])
    service._copy.reset_mock()
    service._deleting.add(key)
    assert not window_home.run(service, request)["ok"]
    service._deleting.clear()

    def replace_text(row):
        store.update_text(key, "Changed")
        return preview(row)

    monkeypatch.setattr(written, "preview", replace_text)
    assert not window_home.run(service, request)["ok"]
    service._copy.assert_not_called()
