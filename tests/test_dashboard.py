from __future__ import annotations

import json
import re
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import quote, urlparse
from urllib.request import Request, urlopen

import pytest

from talkies.dashboard import start_dashboard
from talkies.store import TranscriptStore

# The dashboard's key for these tests: every /api/ request carries it, as the page's do.
TOKEN = "test-key-0123456789abcdefghijklmnopqrstuv"
KEY = {"X-Talkies-Token": TOKEN}


class FakeTranscriptionConfig:
    model = "fake-model"


class FakeBehaviorConfig:
    paste = True
    keep_dictation_audio = True


class FakeConfig:
    transcription = FakeTranscriptionConfig()
    behavior = FakeBehaviorConfig()
    replacements = {"wispr": "Wispr", "talkies": "Talkies"}


class FakeService:
    def __init__(self, store: TranscriptStore) -> None:
        self.store = store
        self.config = FakeConfig()
        self.config.replacements = dict(self.config.replacements)
        self.config.snippets = {}
        self.config.styles = {"messages": "casual", "email": "as-said"}
        self.config.behavior = FakeBehaviorConfig()  # switches change it
        self.requests: list[dict[str, object]] = []

    def status(self) -> dict[str, object]:
        return {"ok": True, "state": "idle", "model": "fake-model"}

    def handle(self, request: dict[str, object]) -> dict[str, object]:
        self.requests.append(request)
        if request["command"] == "set_replacement":
            self.config.replacements[str(request["phrase"])] = str(request["replacement"])
        if request["command"] == "remove_replacement":
            self.config.replacements.pop(str(request["phrase"]), None)
        if request["command"] == "set_style":
            self.config.styles[str(request["category"])] = str(request["style"])
        if request["command"] == "set_option":
            setattr(self.config.behavior, str(request["key"]), request["value"])
        if request["command"] == "set_snippet":
            self.config.snippets[str(request["trigger"])] = str(request["expansion"])
        if request["command"] == "remove_snippet":
            self.config.snippets.pop(str(request["trigger"]), None)
        return {"ok": True, "command": request["command"]}


class FakeHotkeyService(FakeService):
    def __init__(self, store: TranscriptStore) -> None:
        super().__init__(store)
        self.binding = "Control_R"
        self.capture = {"state": "idle"}

    def hotkey_info(self) -> dict[str, object]:
        return {
            "binding": self.binding,
            "available": True,
            "recommendation": "Detect Copilot key",
            "recommendation_reason": "Press the key once to identify it.",
        }

    def start_hotkey_capture(self) -> dict[str, object]:
        self.capture = {"state": "waiting"}
        return self.capture

    def hotkey_capture_status(self) -> dict[str, object]:
        return self.capture

    def set_hotkey(self, binding: str) -> None:
        if not binding:
            raise ValueError("Binding is required")
        self.binding = binding


def test_dashboard_serves_static_app_and_history_api(tmp_path: Path) -> None:
    store = TranscriptStore(tmp_path / "history.sqlite3")
    transcript_id = store.save(
        mode="dictation",
        text="hello dashboard",
        audio_path=None,
        note_path=None,
        metadata={"model": "fake"},
        status="pasted",
        duration_seconds=6.0,
    )
    handle = start_dashboard(store, port=0, token=TOKEN)
    try:
        html = _read_text(handle.url)
        assert "Talkies" in html

        history = _read_json(f"{handle.url}api/history?query=dashboard")
        assert history["ok"] is True
        assert history["items"][0]["id"] == transcript_id
        assert history["items"][0]["status"] == "pasted"

        stats = _read_json(f"{handle.url}api/stats")
        assert stats["stats"]["words_today"] == 2
        assert stats["stats"]["words_per_minute"] == 20
    finally:
        handle.shutdown()


def test_dashboard_history_pages_by_cursor(tmp_path: Path) -> None:
    store = TranscriptStore(tmp_path / "history.sqlite3")
    ids = [
        store.save(
            mode="dictation",
            text=f"entry {index}",
            audio_path=None,
            note_path=None,
            metadata={},
        )
        for index in range(3)
    ]
    handle = start_dashboard(store, port=0, token=TOKEN)
    try:
        first = _read_json(f"{handle.url}api/history?limit=2")
        assert [item["id"] for item in first["items"]] == ids[:0:-1]
        assert first["has_more"] is True
        older = _read_json(f"{handle.url}api/history?limit=2&before_id={first['next_before_id']}")
        assert [item["id"] for item in older["items"]] == [ids[0]]
        assert older["has_more"] is False
        # With the date sent back, as the window does.
        at = quote(first["next_before_at"])
        cursor = f"before_id={first['next_before_id']}&before_at={at}"
        dated = _read_json(f"{handle.url}api/history?limit=2&{cursor}")
        assert [item["id"] for item in dated["items"]] == [ids[0]]
    finally:
        handle.shutdown()


def test_dashboard_serves_retained_audio_by_transcript_id(tmp_path: Path) -> None:
    store = TranscriptStore(tmp_path / "history.sqlite3")
    audio_path = tmp_path / "clip.wav"
    audio_path.write_bytes(b"RIFFfake-audio")
    transcript_id = store.save(
        mode="note",
        text="with retained audio",
        audio_path=audio_path,
        note_path=None,
        metadata={},
        status="saved",
    )
    handle = start_dashboard(store, port=0, token=TOKEN)
    try:
        audio = _read_bytes(f"{handle.url}api/transcripts/{transcript_id}/audio")
        assert audio == b"RIFFfake-audio"
    finally:
        handle.shutdown()


def test_dashboard_updates_text_and_status_through_store(tmp_path: Path) -> None:
    store = TranscriptStore(tmp_path / "history.sqlite3")
    transcript_id = store.save(
        mode="note",
        text="old words",
        audio_path=None,
        note_path=None,
        metadata={},
        status="saved",
    )
    handle = start_dashboard(store, port=0, token=TOKEN)
    try:
        updated = _send_json(
            f"{handle.url}api/transcripts/{transcript_id}",
            "PATCH",
            {"text": "corrected words"},
        )
        assert updated["item"]["text"] == "corrected words"
        assert store.get(transcript_id)["text"] == "corrected words"

        cancelled = _send_json(
            f"{handle.url}api/transcripts/{transcript_id}/status",
            "POST",
            {"status": "cancelled"},
        )
        assert cancelled["item"]["status"] == "cancelled"
        assert store.get(transcript_id)["status"] == "cancelled"

        origin = handle.url.rstrip("/")
        same_origin = _send_json(
            f"{handle.url}api/transcripts/{transcript_id}",
            "PATCH",
            {"text": "same origin correction"},
            headers={"Origin": origin},
        )
        assert same_origin["item"]["text"] == "same origin correction"
    finally:
        handle.shutdown()


def test_dashboard_settings_include_dictionary_and_repaste_uses_service(tmp_path: Path) -> None:
    store = TranscriptStore(tmp_path / "history.sqlite3")
    transcript_id = store.save(
        mode="dictation",
        text="paste this again",
        audio_path=None,
        note_path=None,
        metadata={},
        status="cancelled",
    )
    service = FakeService(store)
    handle = start_dashboard(service, port=0, token=TOKEN)
    try:
        settings = _read_json(f"{handle.url}api/settings")["settings"]
        assert settings["model"] == "fake-model"
        assert settings["replacements"] == [
            {"phrase": "talkies", "replacement": "Talkies", "used": 0},
            {"phrase": "wispr", "replacement": "Wispr", "used": 0},
        ]

        response = _send_json(f"{handle.url}api/transcripts/{transcript_id}/paste", "POST", {})
        assert response["ok"] is True
        assert service.requests == [
            {"command": "paste_transcript", "transcript_id": transcript_id, "what": "text"}
        ]
        _send_json(f"{handle.url}api/transcripts/{transcript_id}/paste", "POST", {"what": "notes"})
        assert service.requests[-1]["what"] == "notes"
        service.requests.pop()
        added = _send_json(
            f"{handle.url}api/replacements",
            "POST",
            {"phrase": "linux", "replacement": "Linux"},
        )
        assert {"phrase": "linux", "replacement": "Linux", "used": 0} in (
            added["settings"]["replacements"]
        )
        removed = _send_json(
            f"{handle.url}api/replacements",
            "POST",
            {"phrase": "linux", "replacement": None},
        )
        assert {"phrase": "linux", "replacement": "Linux", "used": 0} not in (
            removed["settings"]["replacements"]
        )
        styled = _send_json(
            f"{handle.url}api/styles", "POST", {"category": "email", "style": "formal"}
        )
        assert styled["settings"]["styles"] == {"messages": "casual", "email": "formal"}
        for style in ("formal", None):  # one app's own, and taken away again
            _send_json(f"{handle.url}api/styles", "POST", {"app": "Slack", "style": style})
            assert service.requests[-1] == {
                "command": "set_app_style",
                "app": "Slack",
                "style": style,
            }
        switched = _send_json(f"{handle.url}api/options", "POST", {"key": "paste", "value": False})
        assert switched["settings"]["switches"]["paste"] is False
        assert service.requests[-1] == {"command": "set_option", "key": "paste", "value": False}
        snippet = {"trigger": "my address", "expansion": "1 Main St\nSpringfield"}
        added = _send_json(f"{handle.url}api/snippets", "POST", snippet)
        assert added["settings"]["snippets"] == [snippet]
        removed = _send_json(
            f"{handle.url}api/snippets", "POST", {"trigger": "my address", "expansion": None}
        )
        assert removed["settings"]["snippets"] == []
    finally:
        handle.shutdown()


def test_dashboard_rejects_cross_origin_write(tmp_path: Path) -> None:
    store = TranscriptStore(tmp_path / "history.sqlite3")
    transcript_id = store.save(
        mode="note",
        text="safe words",
        audio_path=None,
        note_path=None,
        metadata={},
    )
    handle = start_dashboard(store, port=0, token=TOKEN)
    try:
        request = Request(
            f"{handle.url}api/transcripts/{transcript_id}",
            data=json.dumps({"text": "blocked"}).encode("utf-8"),
            method="PATCH",
            headers={"Content-Type": "application/json", "Origin": "https://example.com", **KEY},
        )
        try:
            urlopen(request, timeout=2)
        except HTTPError as exc:
            assert exc.code == 403
        else:
            raise AssertionError("cross-origin write should fail")
        assert store.get(transcript_id)["text"] == "safe words"
    finally:
        handle.shutdown()


def test_dashboard_can_capture_and_update_hotkey(tmp_path: Path) -> None:
    service = FakeHotkeyService(TranscriptStore(tmp_path / "history.sqlite3"))
    handle = start_dashboard(service, port=0, token=TOKEN)
    try:
        assert _read_json(f"{handle.url}api/hotkey")["hotkey"]["binding"] == "Control_R"
        started = _send_json(f"{handle.url}api/hotkey/capture", "POST", {})
        assert started["capture"]["state"] == "waiting"
        service.capture = {"state": "captured", "binding": "Super_L+Shift_L+F23"}
        captured = _read_json(f"{handle.url}api/hotkey/capture")
        assert captured["capture"]["binding"] == "Super_L+Shift_L+F23"
        saved = _send_json(f"{handle.url}api/hotkey", "PUT", {"binding": "Super_L+Shift_L+F23"})
        assert saved["hotkey"]["binding"] == "Super_L+Shift_L+F23"
    finally:
        handle.shutdown()


def test_dashboard_rejects_non_localhost_host_reads(tmp_path: Path) -> None:
    store = TranscriptStore(tmp_path / "history.sqlite3")
    handle = start_dashboard(store, port=0, token=TOKEN)
    try:
        request = Request(f"{handle.url}api/history", headers={"Host": "attacker.example", **KEY})
        try:
            urlopen(request, timeout=2)
        except HTTPError as exc:
            assert exc.code == 403
        else:
            raise AssertionError("non-localhost Host should fail")
    finally:
        handle.shutdown()


def _read_text(url: str) -> str:
    with urlopen(Request(url, headers=KEY), timeout=2) as response:
        return response.read().decode("utf-8")


def _read_json(url: str) -> dict[str, object]:
    return json.loads(_read_text(url))


def _read_bytes(url: str) -> bytes:
    with urlopen(Request(url, headers=KEY), timeout=2) as response:
        return response.read()


def _send_json(
    url: str,
    method: str,
    payload: dict[str, object],
    headers: dict[str, str] | None = None,
) -> dict[str, object]:
    parsed = urlparse(url)
    request = Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        method=method,
        headers={
            "Content-Type": "application/json",
            "Host": parsed.netloc,
            # As the page sends it: a write from anywhere else is refused.
            "Origin": f"http://{parsed.netloc}",
            **KEY,
            **(headers or {}),
        },
    )
    with urlopen(request, timeout=2) as response:
        return json.loads(response.read().decode("utf-8"))


def test_dashboard_retry_routes_to_service_and_returns_item(tmp_path: Path) -> None:
    store = TranscriptStore(tmp_path / "history.sqlite3")
    transcript_id = store.save(
        mode="dictation",
        text="",
        audio_path=tmp_path / "lost.wav",
        note_path=None,
        metadata={"error": "Transcription was interrupted; audio recovered"},
        status="failed",
    )
    service = FakeService(store)
    handle = start_dashboard(service, port=0, token=TOKEN)
    try:
        response = _send_json(f"{handle.url}api/transcripts/{transcript_id}/retry", "POST", {})
        assert response["ok"] is True
        assert response["item"]["id"] == transcript_id
        assert service.requests == [{"command": "retry_transcript", "transcript_id": transcript_id}]
    finally:
        handle.shutdown()


def test_dashboard_script_targets_exist_in_markup(tmp_path: Path) -> None:
    store = TranscriptStore(tmp_path / "history.sqlite3")
    handle = start_dashboard(store, port=0, token=TOKEN)
    try:
        html = _read_text(handle.url)
        sources = re.findall(r'<script src="([^"]+)"', html)
        script = "\n".join(_read_text(f"{handle.url}{source}") for source in sources)
        css = _read_text(f"{handle.url}app.css")
    finally:
        handle.shutdown()
    ids = set(re.findall(r'querySelector\("#([A-Za-z][\w-]*)"\)', script))
    assert ids, "expected the scripts to bind elements by id"
    missing = sorted(name for name in ids if f'id="{name}"' not in html)
    assert missing == []
    icons = set(re.findall(r'"(i-[\w-]+)"', script))
    missing_icons = sorted(name for name in icons if f'<symbol id="{name}"' not in html)
    assert missing_icons == []
    assert "prefers-color-scheme: dark" in css
    assert "prefers-reduced-motion" in css


def test_dashboard_serves_insights_and_filters_history_by_mode(tmp_path: Path) -> None:
    store = TranscriptStore(tmp_path / "history.sqlite3")
    store.save(
        mode="dictation",
        text="ship the Talkies release",
        audio_path=None,
        note_path=None,
        metadata={},
        status="pasted",
        duration_seconds=2.0,
        app_name="Mail",
        raw_text="ship the talkies release",
    )
    note_id = store.save(
        mode="note",
        text="a voice note",
        audio_path=None,
        note_path=None,
        metadata={},
    )
    service = FakeService(store)
    handle = start_dashboard(service, port=0, token=TOKEN)
    try:
        insights = _read_json(f"{handle.url}api/insights?days=30")["insights"]
        assert insights["words"] == 7
        assert insights["dictations"] == 1
        assert insights["apps"][0] == {"name": "Mail", "words": 4}
        notes = _read_json(f"{handle.url}api/history?mode=note")
        assert [item["id"] for item in notes["items"]] == [note_id]
        everything = _read_json(f"{handle.url}api/history")["items"]
        assert everything[-1]["raw_text"] == "ship the talkies release"
        assert everything[-1]["edited"] is False
        settings = _read_json(f"{handle.url}api/settings")["settings"]
        assert {"phrase": "talkies", "replacement": "Talkies", "used": 1} in (
            settings["replacements"]
        )
        try:
            _read_json(f"{handle.url}api/history?mode=bogus")
        except HTTPError as error:
            assert error.code == 400
        else:  # pragma: no cover - the request above must fail
            raise AssertionError("expected a 400 for an unknown mode")
    finally:
        handle.shutdown()


def test_meeting_page_endpoints_reach_the_service(tmp_path: Path) -> None:
    service = FakeService(TranscriptStore(tmp_path / "history.sqlite3"))
    handle = start_dashboard(service, port=0, token=TOKEN)
    try:
        assert _read_json(f"{handle.url}api/live")["command"] == "live_transcript"
        assert service.requests[-1] == {"command": "live_transcript", "include_partial": True}
        assert _read_json(f"{handle.url}api/notes-model")["command"] == "notes_model"
        for path, payload, expected in (
            ("start", {}, {"command": "record_meeting"}),
            (
                "notes",
                {"text": "ask about pricing", "started_at": "2026-12-07T09:00:00-05:00"},
                {
                    "command": "meeting_notes",
                    "text": "ask about pricing",
                    "started_at": "2026-12-07T09:00:00-05:00",
                },
            ),
            (
                "ask",
                {"assistant": "claude", "preset": "catch_up"},
                {"command": "ask", "assistant": "claude", "preset": "catch_up"},
            ),
            ("copy", {"minutes": 5}, {"command": "copy_context", "minutes": 5}),
            (
                "write-up",
                {"template": "standup", "transcript_id": 3},
                {"command": "write_up", "template": "standup", "transcript_id": 3},
            ),
            (
                "private",
                {"private": True, "transcript_id": 3},
                {"command": "set_private", "private": True, "transcript_id": 3},
            ),
        ):
            assert _send_json(f"{handle.url}api/meeting/{path}", "POST", payload)["ok"] is True
            assert service.requests[-1] == expected
        # Stop: the meeting under way, by its name; never a dictation begun since.
        meeting = {"ok": True, "state": "recording", "mode": "meeting", "recording_id": "A"}
        service.status = lambda: meeting
        assert _send_json(f"{handle.url}api/meeting/stop", "POST", {})["ok"] is True
        assert service.requests[-1] == {"command": "stop", "recording": "A"}
        meeting["mode"] = "dictation"
        with pytest.raises(HTTPError):
            _send_json(f"{handle.url}api/meeting/stop", "POST", {})
        assert len([r for r in service.requests if r["command"] == "stop"]) == 1
        # Ask about your meetings: the question, in which folder, and whether only to find them.
        asked = {"question": "When do we launch?", "preview": True, "folder": 3}
        assert _send_json(f"{handle.url}api/meetings/ask", "POST", asked)["ok"] is True
        assert service.requests[-1] == {"command": "ask_meetings", **asked}
    finally:
        handle.shutdown()


def test_a_meetings_chat_is_read_asked_stopped_copied_and_cleared(tmp_path: Path) -> None:
    service = FakeService(TranscriptStore(tmp_path / "h.sqlite3"))
    handle = start_dashboard(service, port=0, token=TOKEN)
    try:
        _read_json(f"{handle.url}api/meeting/chat?transcript_id=3")
        assert service.requests[-1] == {"command": "chat_thread", "transcript_id": 3}
        _read_json(f"{handle.url}api/meeting/chat?started_at=2026-12-07T09%3A00%3A00-05%3A00")
        assert service.requests[-1] == {
            "command": "chat_thread",
            "started_at": "2026-12-07T09:00:00-05:00",
        }
        with pytest.raises(HTTPError) as error:
            _read_json(f"{handle.url}api/meeting/chat?transcript_id=..%2F1")
        assert error.value.code == 400
        for path, payload, command in (
            ("ask", {"transcript_id": 3, "preset": "catch_up", "consent": True}, "chat_turn"),
            ("ask", {"started_at": "x", "question": "When?"}, "chat_turn"),
            ("cancel", {"transcript_id": 3}, "chat_cancel"),
            ("copy", {"transcript_id": 3, "index": 1}, "chat_copy"),
            ("clear", {"transcript_id": 3}, "chat_clear"),
        ):
            assert _send_json(f"{handle.url}api/meeting/chat/{path}", "POST", payload)["ok"]
            assert service.requests[-1] == {"command": command, **payload}
    finally:
        handle.shutdown()


def test_a_failed_meeting_command_is_a_400(tmp_path: Path) -> None:
    class Refusing(FakeService):
        def handle(self, request):
            return {"ok": False, "error": "No meeting to share yet"}

    handle = start_dashboard(Refusing(TranscriptStore(tmp_path / "h.sqlite3")), port=0, token=TOKEN)
    try:
        with pytest.raises(HTTPError) as error:
            _send_json(f"{handle.url}api/meeting/copy", "POST", {})
        assert error.value.code == 400
    finally:
        handle.shutdown()


def test_fixing_a_word_suggests_a_dictionary_entry(tmp_path: Path) -> None:
    store = TranscriptStore(tmp_path / "history.sqlite3")
    transcript_id = store.save(
        mode="dictation",
        text="I pushed the fix to Jithub and wispr.",
        audio_path=None,
        note_path=None,
        metadata={},
        status="saved",
    )
    handle = start_dashboard(FakeService(store), port=0, token=TOKEN)
    try:
        response = _send_json(
            f"{handle.url}api/transcripts/{transcript_id}",
            "PATCH",
            {"text": "I pushed the fix to GitHub and Wispr."},
        )
        assert response["item"]["text"] == "I pushed the fix to GitHub and Wispr."
        # wispr -> Wispr is in the dictionary already.
        assert response["learned"] == [{"heard": "Jithub", "written": "GitHub"}]
    finally:
        handle.shutdown()


def test_naming_a_voice_goes_to_the_service_and_returns_the_meeting(tmp_path: Path) -> None:
    store = TranscriptStore(tmp_path / "history.sqlite3")
    meeting = store.save(
        mode="meeting", text="hi", audio_path=None, note_path=None, metadata={"voices": {}}
    )
    service = FakeService(store)
    handle = start_dashboard(service, port=0, token=TOKEN)
    try:
        url = f"{handle.url}api/transcripts/{meeting}/voices"
        named = _send_json(url, "POST", {"voice": "them-2", "name": "Priya"})
        assert named["ok"] and named["item"]["id"] == meeting
        _send_json(url, "POST", {"again": True})
        assert service.requests[-2:] == [
            {"command": "name_voice", "transcript_id": meeting, "voice": "them-2", "name": "Priya"},
            {"command": "separate_voices", "transcript_id": meeting},
        ]
    finally:
        handle.shutdown()


def test_the_people_known_by_voice_can_be_listed_and_forgotten(tmp_path: Path) -> None:
    service = FakeService(TranscriptStore(tmp_path / "history.sqlite3"))
    handle = start_dashboard(service, port=0, token=TOKEN)
    try:
        _send_json(f"{handle.url}api/people/forget", "POST", {"name": "Priya"})
        with urlopen(Request(f"{handle.url}api/people", headers=KEY), timeout=5) as response:
            assert response.status == 200
        assert service.requests[-2:] == [
            {"command": "forget_person", "name": "Priya"},
            {"command": "people"},
        ]
        _send_json(f"{handle.url}api/people/forget-own", "POST", {})
        assert service.requests[-1] == {"command": "forget_own_voice"}
    finally:
        handle.shutdown()


def test_the_window_gets_no_word_times_or_voiceprints() -> None:
    from talkies.dashboard import _normalise_transcript

    metadata = {
        "segments": [{"start": 0, "end": 1, "text": "hi", "speaker": "them", "words": [0.0]}],
        "voices": {"them-1": {"name": "Priya", "seconds": 40.0, "embedding": [0.1, 0.2]}},
        "model": "parakeet",
    }
    item = _normalise_transcript(
        {"id": 1, "mode": "meeting", "metadata_json": json.dumps(metadata)}
    )
    assert item["metadata"] == {
        "segments": [{"start": 0, "end": 1, "text": "hi", "speaker": "them"}],
        "voices": {"them-1": {"name": "Priya", "seconds": 40.0}},
        "model": "parakeet",
    }


def test_health_carries_the_window_build_so_an_open_window_reloads_after_an_update(
    tmp_path: Path,
) -> None:
    from talkies import dashboard

    handle = start_dashboard(TranscriptStore(tmp_path / "history.sqlite3"), port=0, token=TOKEN)
    try:
        health = _read_json(f"{handle.url}api/health")
        assert health["build"] == dashboard.WEB_BUILD
        assert len(health["build"]) == 12
    finally:
        handle.shutdown()
    app = dashboard.web_script()
    assert "response.build !== S.build" in app and "window.location.reload()" in app
    assert "staleLists();" in app  # new dictations reach History when it next opens


def test_long_meeting_notes_reach_the_service(tmp_path: Path) -> None:
    service = FakeService(TranscriptStore(tmp_path / "history.sqlite3"))
    handle = start_dashboard(service, port=0, token=TOKEN)
    try:
        notes = "é agenda line\n" * 7000  # past the general 64 KB body limit
        result = _send_json(f"{handle.url}api/meeting/notes", "POST", {"text": notes})
        assert result["ok"] is True and service.requests[-1]["text"] == notes
        with pytest.raises(HTTPError) as error:  # other requests keep the small limit
            _send_json(f"{handle.url}api/meeting/ask", "POST", {"preset": notes})
        assert error.value.code == 400
    finally:
        handle.shutdown()


def test_the_window_background_is_a_setting_saved_to_the_config(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from talkies.config import Config, load_config

    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    service = FakeService(TranscriptStore(tmp_path / "history.sqlite3"))
    service.config = Config()
    handle = start_dashboard(service, port=0, token=TOKEN)
    try:
        assert _read_json(f"{handle.url}api/settings")["settings"]["background"] == "rich"
        result = _send_json(f"{handle.url}api/appearance", "POST", {"background": "subtle"})
        assert result["settings"]["background"] == "subtle"
        assert service.config.window.background == "subtle"
        assert _read_json(f"{handle.url}api/settings")["settings"]["background"] == "subtle"
        with pytest.raises(HTTPError) as error:
            _send_json(f"{handle.url}api/appearance", "POST", {"background": "neon"})
        assert error.value.code == 400
    finally:
        handle.shutdown()
    saved = load_config(tmp_path / "config" / "talkies" / "config.toml")
    assert saved.window.background == "subtle"


def test_a_store_alone_reports_the_default_background(tmp_path: Path) -> None:
    handle = start_dashboard(TranscriptStore(tmp_path / "history.sqlite3"), port=0, token=TOKEN)
    try:
        assert _read_json(f"{handle.url}api/settings")["settings"]["background"] == "rich"
        with pytest.raises(HTTPError) as error:
            _send_json(f"{handle.url}api/appearance", "POST", {"background": "off"})
        assert error.value.code == 501
    finally:
        handle.shutdown()


def test_the_bundled_fonts_are_served_to_the_window(tmp_path: Path) -> None:
    handle = start_dashboard(TranscriptStore(tmp_path / "history.sqlite3"), port=0, token=TOKEN)
    try:
        css = _read_text(f"{handle.url}app.css")
        for name in ("AtkinsonHyperlegibleNext.ttf", "FunnelDisplay.ttf"):
            assert f"fonts/{name}" in css
            assert _read_bytes(f"{handle.url}fonts/{name}")[:4] == b"\x00\x01\x00\x00"
    finally:
        handle.shutdown()
    # Only the bundled files: nothing in the window loads a font from the network.
    assert "@import" not in css and "googleapis" not in css and "https:" not in css


def test_stats_count_notes_and_meetings_for_the_sidebar(tmp_path: Path) -> None:
    # The sidebar (the page's and the native shells') shows how many voice notes and meetings.
    store = TranscriptStore(tmp_path / "history.sqlite3")
    for mode, text in [
        ("dictation", "one"),
        ("dictation", ""),  # an empty dictation isn't one, as stats() counts
        ("note", "a note"),
        ("meeting", "a meeting"),
        ("meeting", "another"),
    ]:
        store.save(mode=mode, text=text, audio_path=None, note_path=None, metadata={})
    handle = start_dashboard(store, port=0, token=TOKEN)
    try:
        stats = _read_json(f"{handle.url}api/stats")["stats"]
        assert stats["by_mode"] == {"dictation": 1, "note": 1, "meeting": 2}
        assert stats["count"] == sum(stats["by_mode"].values())
    finally:
        handle.shutdown()


def test_the_voice_notes_page_starts_and_stops_a_note(tmp_path: Path) -> None:
    service = FakeService(TranscriptStore(tmp_path / "h.sqlite3"))
    handle = start_dashboard(service, port=0, token=TOKEN)
    try:
        assert _send_json(f"{handle.url}api/note/start", "POST", {})["ok"] is True
        assert service.requests[-1] == {"command": "record_note"}
        assert _send_json(f"{handle.url}api/note/stop", "POST", {})["ok"] is True
        assert service.requests[-1] == {"command": "stop_note"}
    finally:
        handle.shutdown()


def test_dashboard_download_button_asks_the_service_for_the_model(tmp_path: Path) -> None:
    store = TranscriptStore(tmp_path / "history.sqlite3")
    service = FakeService(store)
    handle = start_dashboard(service, port=0, token=TOKEN)
    try:
        response = _send_json(f"{handle.url}api/model/download", "POST", {})
    finally:
        handle.shutdown()
    assert response["ok"] is True
    assert service.requests == [{"command": "download_model"}]


def _status(request: Request) -> tuple[int, dict[str, object], dict[str, str]]:
    try:
        with urlopen(request, timeout=2) as response:
            return response.status, json.loads(response.read()), dict(response.headers)
    except HTTPError as exc:
        return exc.code, json.loads(exc.read()), dict(exc.headers)


def test_every_api_request_needs_the_dashboard_key(tmp_path: Path) -> None:
    store = TranscriptStore(tmp_path / "history.sqlite3")
    audio = tmp_path / "a.wav"
    audio.write_bytes(b"RIFF....WAVE")
    transcript_id = store.save(
        mode="note", text="private words", audio_path=audio, note_path=None, metadata={}
    )
    service = FakeService(store)
    handle = start_dashboard(service, port=0, token=TOKEN)
    try:
        for path in (
            "api/history",
            "api/live",
            f"api/transcripts/{transcript_id}/audio",
            f"api/transcripts/{transcript_id}/state",
        ):
            code, body, _ = _status(Request(f"{handle.url}{path}"))
            assert (code, body["auth"]) == (403, "missing")
            assert "private words" not in json.dumps(body)
            wrong = {"X-Talkies-Token": TOKEN[:-1] + "x"}
            code, body, _ = _status(Request(f"{handle.url}{path}", headers=wrong))
            assert (code, body["auth"]) == (403, "wrong")
        code, body, _ = _status(
            Request(
                f"{handle.url}api/meeting/start",
                data=b"{}",
                method="POST",
                headers={"Content-Type": "application/json", "Origin": handle.url.rstrip("/")},
            )
        )
        assert code == 403 and body["auth"] == "missing"
        assert service.requests == []
        # The page itself (no key yet: the fragment brings it) loads without one.
        assert "<html" in _read_text(handle.url).lower()
    finally:
        handle.shutdown()


def test_writes_need_the_page_origin_and_a_json_body(tmp_path: Path) -> None:
    service = FakeService(TranscriptStore(tmp_path / "history.sqlite3"))
    handle = start_dashboard(service, port=0, token=TOKEN)
    url = f"{handle.url}api/meeting/start"
    origin = handle.url.rstrip("/")
    try:
        cases = [
            ({"Content-Type": "application/json", **KEY}, 403),  # no Origin
            ({"Content-Type": "application/json", "Origin": "null", **KEY}, 403),
            ({"Content-Type": "text/plain", "Origin": origin, **KEY}, 415),
            ({"Content-Type": "application/x-www-form-urlencoded", "Origin": origin, **KEY}, 415),
        ]
        for headers, expected in cases:
            request = Request(url, data=b"{}", method="POST", headers=headers)
            assert _status(request)[0] == expected, headers
        assert service.requests == []
        request = Request(
            url,
            data=b"{}",
            method="POST",
            headers={"Content-Type": "application/json; charset=utf-8", "Origin": origin, **KEY},
        )
        assert _status(request)[0] == 200
        assert service.requests == [{"command": "record_meeting"}]
    finally:
        handle.shutdown()


def test_health_says_nothing_private_without_the_key_and_proves_it_holds_it(
    tmp_path: Path,
) -> None:
    import hashlib
    import hmac

    handle = start_dashboard(
        FakeService(TranscriptStore(tmp_path / "history.sqlite3")), port=0, token=TOKEN
    )
    try:
        code, public, _ = _status(Request(f"{handle.url}api/health?nonce=abc123"))
        assert code == 200
        assert set(public) == {"ok", "build", "proof"}
        # The proof covers the port this server is bound to: a listener on another port that
        # relays the check gets a proof for this port, which a window asking it won't accept.
        port = handle.server.server_address[1]
        message = f"abc123:{port}".encode()
        expected = hmac.new(TOKEN.encode(), message, hashlib.sha256).hexdigest()
        assert public["proof"] == expected
        code, keyed, _ = _status(Request(f"{handle.url}api/health", headers=KEY))
        assert keyed["service"]["state"] == "idle" and "proof" not in keyed
        wrong = {"X-Talkies-Token": "nope"}
        assert _status(Request(f"{handle.url}api/health", headers=wrong))[1]["auth"] == "wrong"
    finally:
        handle.shutdown()


def test_the_host_header_must_name_this_server_exactly(tmp_path: Path) -> None:
    handle = start_dashboard(TranscriptStore(tmp_path / "history.sqlite3"), port=0, token=TOKEN)
    port = handle.server.server_address[1]
    try:
        for host in (
            f"localhost:1@evil.com:{port}",
            f"[::1]evil.com:{port}",
            "localhost:1",
            f"127.0.0.1:{port}.evil.com",
            "localhost",
        ):
            request = Request(f"{handle.url}api/stats", headers={"Host": host, **KEY})
            assert _status(request)[0] == 403, host
        for host in (f"127.0.0.1:{port}", f"localhost:{port}", f"[::1]:{port}"):
            request = Request(f"{handle.url}api/stats", headers={"Host": host, **KEY})
            assert _status(request)[0] == 200, host
    finally:
        handle.shutdown()


def test_every_answer_refuses_framing_sniffing_and_other_origins(tmp_path: Path) -> None:
    store = TranscriptStore(tmp_path / "history.sqlite3")
    audio = tmp_path / "a.wav"
    audio.write_bytes(b"RIFF....WAVE")
    transcript_id = store.save(mode="note", text="x", audio_path=audio, note_path=None, metadata={})
    handle = start_dashboard(store, port=0, token=TOKEN)
    try:
        answers = [
            urlopen(Request(handle.url), timeout=2).headers,
            urlopen(
                Request(f"{handle.url}api/transcripts/{transcript_id}/audio", headers=KEY),
                timeout=2,
            ).headers,
            _status(Request(f"{handle.url}api/history"))[2],
        ]
        for headers in answers:
            assert headers["X-Content-Type-Options"] == "nosniff"
            assert headers["Cross-Origin-Resource-Policy"] == "same-origin"
            policy = headers["Content-Security-Policy"]
            assert "frame-ancestors 'none'" in policy and "connect-src 'self'" in policy
            assert "default-src 'none'" in policy  # nothing from anywhere else
            assert headers["X-Frame-Options"] == "DENY"
    finally:
        handle.shutdown()


def test_the_page_keeps_the_key_from_the_fragment_and_sends_it() -> None:
    from talkies import dashboard

    app = dashboard.web_script()
    assert 'hash.startsWith("t=")' in app and "window.history.replaceState" in app
    assert "sessionStorage.setItem(KEY_ITEM" in app
    assert '"X-Talkies-Token": key' in app
    # Recordings are fetched with the key and played from memory, never by a keyed address.
    assert "URL.createObjectURL(blob)" in app
    assert "nodes.player.src = audioUrl" not in app


def test_settings_offer_who_writes_up_notes_and_switch_it(tmp_path: Path, monkeypatch) -> None:
    from talkies import dashboard

    real = dashboard.notes_providers
    monkeypatch.setattr(
        "talkies.dashboard.notes_providers",
        lambda current: real(current, find=lambda name: "/x/claude" if name == "claude" else None),
    )
    service = FakeService(TranscriptStore(tmp_path / "history.sqlite3"))
    handle = start_dashboard(service, port=0, token=TOKEN)
    try:
        settings = _read_json(f"{handle.url}api/settings")["settings"]
        assert settings["notes_provider"] == "local"
        assert [choice["id"] for choice in settings["notes_providers"]] == ["local", "claude-cli"]
        changed = _send_json(
            f"{handle.url}api/options", "POST", {"key": "notes_provider", "value": "claude-cli"}
        )
        assert service.requests[-1] == {
            "command": "set_option",
            "key": "notes_provider",
            "value": "claude-cli",
        }
        assert changed["settings"]["notes_provider"] == "claude-cli"
    finally:
        handle.shutdown()


def test_settings_offer_words_as_you_speak_off_until_switched_on(tmp_path: Path) -> None:
    from talkies.config import BehaviorConfig

    service = FakeService(TranscriptStore(tmp_path / "history.sqlite3"))
    service.config.behavior = BehaviorConfig()
    handle = start_dashboard(service, port=0, token=TOKEN)
    try:
        settings = _read_json(f"{handle.url}api/settings")["settings"]
        assert settings["switches"]["live_words"] is False
        changed = _send_json(
            f"{handle.url}api/options", "POST", {"key": "live_words", "value": True}
        )
        assert service.requests[-1] == {"command": "set_option", "key": "live_words", "value": True}
        assert changed["settings"]["switches"]["live_words"] is True
    finally:
        handle.shutdown()
    from talkies import dashboard

    app = dashboard.web_script()
    assert '["live_words", "Shows words as you speak"' in app  # in "While you dictate"


def test_settings_add_change_duplicate_and_delete_templates(tmp_path: Path) -> None:
    store = TranscriptStore(tmp_path / "history.sqlite3")
    handle = start_dashboard(FakeService(store), port=0, token=TOKEN)
    url = f"{handle.url}api/templates"
    try:
        listed = _read_json(url)["templates"]
        assert [t["id"] for t in listed][:2] == ["general", "standup"]
        made = _send_json(
            url, "POST", {"name": "Retro", "instructions": "", "sections": ["Went well", ""]}
        )
        assert made["template"]["id"] == "retro" and made["template"]["builtin"] is False
        assert made["templates"][-1]["sections"] == ["Went well"]
        code, refused, _ = _status(_post(url, {"name": "General", "instructions": "x"}))
        assert code == 400 and refused["fields"] == {"name": "Already used"}
        copied = _send_json(url, "POST", {"action": "duplicate", "id": "standup"})
        assert copied["template"]["label"] == "Standup copy"
        saved = _send_json(
            url, "POST", {"id": "retro", "name": "Retrospective", "instructions": "Brief."}
        )
        assert saved["template"] == {**saved["template"], "id": "retro", "label": "Retrospective"}
        code, refused, _ = _status(_post(url, {"action": "delete", "id": "general"}))
        assert code == 400 and "can't be deleted" in refused["error"]
        left = _send_json(url, "POST", {"action": "delete", "id": "retro"})["templates"]
        assert [t["id"] for t in left if not t["builtin"]] == ["standup-copy"]
    finally:
        handle.shutdown()


def _post(url: str, payload: dict[str, object]) -> Request:
    netloc = urlparse(url).netloc
    return Request(
        url,
        data=json.dumps(payload).encode(),
        method="POST",
        headers={"Content-Type": "application/json", "Origin": f"http://{netloc}", **KEY},
    )


def test_folders_are_made_filled_filtered_and_deleted_from_the_window(tmp_path: Path) -> None:
    store = TranscriptStore(tmp_path / "history.sqlite3")

    def save(mode: str, text: str, **kwargs: object) -> int:
        return store.save(
            mode=mode, text=text, audio_path=None, note_path=None, metadata={}, **kwargs
        )

    dictation, meeting = save("dictation", "hello"), save("meeting", "sync", app_name="Zoom")
    handle = start_dashboard(FakeService(store), port=0, token=TOKEN)
    url = f"{handle.url}api/folders"
    try:
        made = _send_json(url, "POST", {"action": "create", "name": "Work", "move": [dictation]})
        work = made["folder"]["id"]
        assert made["moved"] == 1 and made["folders"][0]["count"] == 1
        code, refused, _ = _status(_post(url, {"action": "create", "name": "work"}))
        assert code == 400 and refused["error"] == "There is already a folder called Work"
        history = _read_json(f"{handle.url}api/history?folder={work}")
        assert [item["id"] for item in history["items"]] == [dictation]
        assert history["items"][0]["folder"] == "Work"
        assert history["items"][0]["folder_id"] == work
        unfiled = _read_json(f"{handle.url}api/history?folder=none")
        assert [item["id"] for item in unfiled["items"]] == [meeting]
        code, _, _ = _status(Request(f"{handle.url}api/history?folder=x", headers=KEY))
        assert code == 400

        moved = _send_json(f"{url}/move", "POST", {"ids": [dictation, meeting], "folder_id": work})
        assert moved["moved"] == 2 and moved["folders"][0]["count"] == 2
        _send_json(f"{url}/move", "POST", {"ids": [meeting], "folder_id": None})

        # A rule, then a title that matches it: the meeting is filed.
        _send_json(url, "POST", {"action": "create", "name": "Acme", "rule": "acme"})
        titled = _send_json(
            f"{handle.url}api/transcripts/{meeting}/title", "POST", {"title": " ACME  weekly "}
        )
        assert titled["item"]["metadata"]["title"] == "ACME weekly"
        assert titled["item"]["folder"] == "Acme"
        code, refused, _ = _status(
            _post(f"{handle.url}api/transcripts/{dictation}/title", {"title": "x"})
        )
        assert code == 400 and "Only meetings and notes" in refused["error"]

        renamed = _send_json(url, "POST", {"action": "update", "id": work, "name": "Clients"})
        assert renamed["folder"]["name"] == "Clients"
        left = _send_json(url, "POST", {"action": "delete", "id": work})
        assert left["moved"] == 1 and [f["name"] for f in left["folders"]] == ["Acme"]
        assert _read_json(f"{handle.url}api/transcripts/{dictation}")["item"]["folder"] is None
    finally:
        handle.shutdown()


def test_a_meetings_crm_ids_go_to_the_service_and_come_back_with_it(tmp_path: Path) -> None:
    store = TranscriptStore(tmp_path / "history.sqlite3")
    meeting = store.save(mode="meeting", text="hi", audio_path=None, note_path=None, metadata={})

    class Linker(FakeService):
        def handle(self, request: dict[str, object]) -> dict[str, object]:
            if request["command"] != "crm_link":
                return super().handle(request)
            if "email" in request["crm"]:
                return {"ok": False, "error": "CRM links accept only deal_id"}
            store.update_metadata(request["transcript_id"], {"crm": request["crm"]})
            return {"ok": True, "crm": request["crm"], "sync_key": "k"}

    handle = start_dashboard(Linker(store), port=0, token=TOKEN)
    url = f"{handle.url}api/transcripts/{meeting}/crm"
    try:
        made = _send_json(url, "POST", {"crm": {"deal_id": "D-1"}})
        assert made["item"]["metadata"]["crm"] == {"deal_id": "D-1"}
        code, refused, _ = _status(_post(url, {"crm": {"email": "a@b"}}))
        assert (code, refused["error"]) == (400, "CRM links accept only deal_id")
    finally:
        handle.shutdown()


def test_destinations_are_shown_without_secrets_and_sends_go_to_the_service(
    tmp_path: Path,
) -> None:
    store = TranscriptStore(tmp_path / "history.sqlite3")
    meeting = store.save(mode="meeting", text="hi", audio_path=None, note_path=None, metadata={})
    answers = {
        "send_preview": {"ok": True, "preview": {"method": "POST"}},
        "send_to": {"ok": False, "error": "Slack answered 404 Not Found", "retry": True},
    }

    class Sender(FakeService):
        def handle(self, request: dict[str, object]) -> dict[str, object]:
            if request["command"] in answers:
                self.requests.append(request)
                return answers[str(request["command"])]
            return super().handle(request)

    service = Sender(store)
    handle = start_dashboard(service, port=0, token=TOKEN)
    url = f"{handle.url}api/destinations"
    secret = "https://hooks.slack.com/services/" + "T0DEMO/B0DEMO/zzzzSECRETzzzz"
    try:
        made = _send_json(url, "POST", {"kind": "slack", "name": "Team", "url": secret})
        assert made["destination"]["where"] == "hooks.slack.com"
        assert "SECRET" not in json.dumps(made) and "SECRET" not in _read_text(url)
        code, refused, _ = _status(_post(url, {"kind": "slack", "name": "X", "url": "nope"}))
        assert code == 400 and refused["fields"] == {"url": "The address starts with https://"}
        dest = made["destination"]["id"]
        auto = _send_json(url, "POST", {"action": "auto", "id": dest, "on": True})
        assert auto["destination"]["auto_send"] is True

        send = f"{handle.url}api/transcripts/{meeting}/send"
        preview = _send_json(send, "POST", {"destination": dest, "parts": ["notes"], "preview": 1})
        assert preview["preview"] == {"method": "POST"}
        code, failed, _ = _status(_post(send, {"destination": dest, "parts": ["notes"]}))
        assert code == 502 and failed == {
            "ok": False,
            "error": "Slack answered 404 Not Found",
            "retry": True,
        }
        assert service.requests[-1] == {
            "command": "send_to",
            "transcript_id": meeting,
            "destination": dest,
            "parts": ["notes"],
            "fingerprint": "",
        }
        _send_json(url, "POST", {"action": "delete", "id": dest})
        assert _read_json(url)["destinations"] == []
    finally:
        handle.shutdown()


def test_settings_reset_puts_the_pill_back(tmp_path: Path) -> None:
    store = TranscriptStore(tmp_path / "history.sqlite3")
    service = FakeService(store)
    handle = start_dashboard(service, port=0, token=TOKEN)
    try:
        response = _send_json(f"{handle.url}api/pill/reset", "POST", {})
    finally:
        handle.shutdown()
    assert response["ok"] is True
    assert service.requests == [{"command": "reset_pill"}]


def test_settings_updates_steps_reach_the_service_only_when_clicked(tmp_path: Path) -> None:
    service = FakeService(TranscriptStore(tmp_path / "history.sqlite3"))
    handle = start_dashboard(service, port=0, token=TOKEN)
    try:
        _read_json(f"{handle.url}api/update")
        for step in ("check", "download", "cancel", "install", "copy", "page"):
            assert _send_json(f"{handle.url}api/update/{step}", "POST", {})["ok"] is True
        # A page elsewhere can't start one: the key and this origin, as for every write.
        bare = Request(f"{handle.url}api/update/install", data=b"{}", method="POST")
        assert _status(bare)[0] in {401, 403}
        assert _status(Request(f"{handle.url}api/update/check"))[0] in {401, 403, 404}
    finally:
        handle.shutdown()
    assert [request["command"] for request in service.requests] == [
        "update_status",
        "update_check",
        "update_download",
        "update_cancel",
        "update_install",
        "update_copy",
        "update_page",
    ]


def test_a_window_gone_mid_request_prints_no_traceback(capsys) -> None:
    from talkies import dashboard

    server = dashboard._DashboardServer.__new__(dashboard._DashboardServer)
    try:
        raise BrokenPipeError(32, "Broken pipe")
    except BrokenPipeError:
        server.handle_error(None, ("127.0.0.1", 1))
    assert capsys.readouterr().err == ""
    try:
        raise ValueError("a real fault")
    except ValueError:
        server.handle_error(None, ("127.0.0.1", 1))
    assert "a real fault" in capsys.readouterr().err


def _recovery_row(
    store: TranscriptStore,
    folder: Path,
    name: str,
    *,
    signal: str = "present",
    reason: str = "no_output",
    mode: str = "dictation",
    text: str = "",
    legacy: bool = False,
    audio: str = "present",
) -> int:
    import wave

    path = folder / f"{name}.wav"
    if audio != "missing":
        with wave.open(str(path), "wb") as recording:
            recording.setnchannels(1)
            recording.setsampwidth(2)
            recording.setframerate(16000)
            recording.writeframes(b"\x01\x00" * (0 if audio == "empty" else 160))
    metadata = {"error": "Recognition returned no words"}
    if not legacy:
        metadata["recovery"] = {
            "reason": reason,
            "signal": signal,
            "audio_seconds": 0.01,
            "wall_seconds": 0.02,
            "bytes": path.stat().st_size if path.exists() else 0,
        }
    return store.save(
        mode=mode,
        text=text,
        raw_text=name,
        audio_path=path,
        note_path=None,
        metadata=metadata,
        status="failed",
    )


def test_recovery_filters_separate_signal_quiet_and_recognition_errors(tmp_path: Path) -> None:
    store = TranscriptStore(tmp_path / "history.sqlite3")
    signal_id = _recovery_row(store, tmp_path, "signal")
    quiet_id = _recovery_row(store, tmp_path, "quiet", signal="quiet")
    silent_id = _recovery_row(store, tmp_path, "silent", signal="silent")
    error_id = _recovery_row(store, tmp_path, "error", reason="transcription_error")
    unknown_id = _recovery_row(store, tmp_path, "unknown", signal="unknown")
    legacy_id = _recovery_row(store, tmp_path, "legacy", legacy=True)
    _recovery_row(store, tmp_path, "missing", audio="missing")
    _recovery_row(store, tmp_path, "empty", audio="empty")
    # A paste failure already has usable words and is outside transcription recovery.
    _recovery_row(store, tmp_path, "paste", text="Retained transcript", legacy=True)
    expected = {
        "all": [legacy_id, unknown_id, error_id, silent_id, quiet_id, signal_id],
        "signal": [signal_id],
        "quiet": [silent_id, quiet_id],
        "error": [legacy_id, unknown_id, error_id],
    }
    counts = {"all": 6, "signal": 1, "quiet": 2, "error": 3}
    handle = start_dashboard(store, port=0, token=TOKEN)
    try:
        for category, ids in expected.items():
            body = _read_json(f"{handle.url}api/history?recovery={category}")
            assert [row["id"] for row in body["items"]] == ids
            assert body["recovery_counts"] == counts
        with pytest.raises(HTTPError) as error:
            _read_json(f"{handle.url}api/history?recovery=speech")
        assert error.value.code == 400
    finally:
        handle.shutdown()


def test_recovery_filter_precedes_pagination_and_counts_stay_global(tmp_path: Path) -> None:
    store = TranscriptStore(tmp_path / "history.sqlite3")
    first_id = _recovery_row(store, tmp_path, "target-old")
    _recovery_row(store, tmp_path, "quiet", signal="quiet")
    second_id = _recovery_row(store, tmp_path, "target-middle")
    _recovery_row(store, tmp_path, "error", reason="processing_error")
    third_id = _recovery_row(store, tmp_path, "target-new")
    _recovery_row(store, tmp_path, "note", mode="note")
    store.save(mode="dictation", text="New success", audio_path=None, note_path=None, metadata={})
    handle = start_dashboard(store, port=0, token=TOKEN)
    try:
        query = "recovery=signal&query=target&mode=dictation&limit=2"
        first = _read_json(f"{handle.url}api/history?{query}")
        assert [row["id"] for row in first["items"]] == [third_id, second_id]
        assert first["count"] == 2 and first["has_more"] is True
        assert first["recovery_counts"] == {"all": 6, "signal": 4, "quiet": 1, "error": 1}
        cursor = f"before_id={first['next_before_id']}&before_at={quote(first['next_before_at'])}"
        older = _read_json(f"{handle.url}api/history?{query}&{cursor}")
        assert [row["id"] for row in older["items"]] == [first_id]
        assert older["has_more"] is False and older["next_before_id"] is None
        assert older["recovery_counts"] == first["recovery_counts"]
    finally:
        handle.shutdown()


def test_successful_retry_removes_failure_without_creating_another_row(tmp_path: Path) -> None:
    store = TranscriptStore(tmp_path / "history.sqlite3")
    transcript_id = _recovery_row(store, tmp_path, "recover")

    class RetryingService(FakeService):
        def handle(self, request: dict[str, object]) -> dict[str, object]:
            if request["command"] == "retry_transcript":
                self.store.update_transcription(
                    int(request["transcript_id"]),
                    text="Recovered words",
                    raw_text="Recovered words",
                    metadata={"retried": True},
                    status="saved",
                    note_path=None,
                )
            return super().handle(request)

    handle = start_dashboard(RetryingService(store), port=0, token=TOKEN)
    try:
        before = _read_json(f"{handle.url}api/history?recovery=all")
        assert before["recovery_counts"]["all"] == 1
        response = _send_json(f"{handle.url}api/transcripts/{transcript_id}/retry", "POST", {})
        assert response["ok"] and response["item"]["text"] == "Recovered words"
        assert response["item"]["status"] == "saved"
        after = _read_json(f"{handle.url}api/history?recovery=all")
        assert after["items"] == []
        assert after["recovery_counts"] == {"all": 0, "signal": 0, "quiet": 0, "error": 0}
        all_items = _read_json(f"{handle.url}api/history")["items"]
        assert [row["id"] for row in all_items] == [transcript_id]
        assert "recovery" not in all_items[0]["metadata"]
    finally:
        handle.shutdown()


def test_missing_audio_remains_visible_as_failed_without_retry_audio(tmp_path: Path) -> None:
    store = TranscriptStore(tmp_path / "history.sqlite3")
    transcript_id = _recovery_row(store, tmp_path, "missing", audio="missing")
    handle = start_dashboard(store, port=0, token=TOKEN)
    try:
        failures = _read_json(f"{handle.url}api/history?status=failed")
        assert [row["id"] for row in failures["items"]] == [transcript_id]
        assert failures["items"][0]["audio_path"] is None
        assert failures["recovery_counts"]["all"] == 0
        retryable = _read_json(f"{handle.url}api/history?recovery=all")
        assert retryable["items"] == []
    finally:
        handle.shutdown()


def test_the_window_pauses_a_recording_and_shows_where_it_was_paused(tmp_path: Path) -> None:
    store = TranscriptStore(tmp_path / "history.sqlite3")
    segments = [
        {"start": 0.0, "end": 2.0, "text": "Before.", "speaker": "you", "words": [["Before.", 0]]},
        {"start": 7.0, "end": 9.0, "text": "After.", "speaker": "you"},
    ]
    metadata = {"segments": segments, "pauses": [{"at": 6.0, "seconds": 300.0}]}
    store.save(mode="meeting", text="x", audio_path=None, note_path=None, metadata=metadata)
    service = FakeService(store)
    handle = start_dashboard(service, port=0, token=TOKEN)
    try:
        for command in ("pause", "resume"):
            url = f"{handle.url}api/meeting/{command}"
            assert _status(_post(url, {}))[0] == 200
            assert service.requests[-1]["command"] == command
            # Another page, or another program, has no key and can do neither.
            count = len(service.requests)
            bare = Request(url, data=b"{}", method="POST")
            bare.add_header("Content-Type", "application/json")
            assert _status(bare)[0] in {401, 403} and len(service.requests) == count
        [item] = _read_json(f"{handle.url}api/history?mode=meeting")["items"]
        shown = item["metadata"]["segments"]
        assert [line.get("after_pause") for line in shown] == [None, 300.0]
        assert "words" not in shown[0]
    finally:
        handle.shutdown()


def test_saved_history_state_omits_content_and_keeps_published_warning_after_delete(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from talkies import collections

    store = TranscriptStore(tmp_path / "history.sqlite3")
    transcript_id = store.save(
        mode="meeting",
        text="private transcript",
        audio_path=tmp_path / "private.wav",
        note_path=tmp_path / "private.md",
        metadata={"private": True, "voices": {"person": "private voiceprint"}},
        status="cancelled",
    )
    pages = {"said": "~/project.html still shows it."}
    monkeypatch.setattr(collections, "showing", lambda item: pages if item == transcript_id else {})
    handle = start_dashboard(store, port=0, token=TOKEN)
    try:
        url = f"{handle.url}api/transcripts/{transcript_id}/state"
        assert _read_json(url) == {
            "ok": True,
            "exists": True,
            "status": "cancelled",
            "pages": pages,
        }
        assert store.delete_discarded(transcript_id)
        assert _read_json(url) == {"ok": True, "exists": False, "pages": pages}
    finally:
        handle.shutdown()
