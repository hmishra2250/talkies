"""Adding a file and saving a transcript over the window's HTTP (dashboard.py)."""

from __future__ import annotations

import http.client
import json
import time
from collections.abc import Iterator
from typing import Any
from urllib.parse import urlparse

import pytest
from test_files import talkies  # noqa: F401 - a fixture

from talkies import files
from talkies.dashboard import MAX_BODY_BYTES, start_dashboard

TOKEN = "t" * 43


class Window:
    def __init__(self, url: str) -> None:
        self.host = urlparse(url).netloc

    def __call__(
        self, method: str, path: str, body: Any = None, **headers: str | None
    ) -> tuple[int, dict[str, Any]]:
        sent = {"X-Talkies-Token": TOKEN, "Origin": f"http://{self.host}"}
        sent["Content-Type"] = "application/json"
        if isinstance(body, bytes):
            sent["Content-Type"] = "application/octet-stream"
        elif body is not None:
            body = json.dumps(body).encode()
        for name, value in headers.items():
            key = name.replace("_", "-")
            sent.pop(key, None)
            if value is not None:
                sent[key] = value
        connection = http.client.HTTPConnection(self.host, timeout=10)
        try:
            connection.request(method, path, body=body, headers=sent)
            answer = connection.getresponse()
            return answer.status, json.loads(answer.read())
        finally:
            connection.close()


@pytest.fixture
def window(talkies) -> Iterator[Window]:  # noqa: F811
    handle = start_dashboard(talkies, port=0, token=TOKEN)
    yield Window(handle.url)
    handle.shutdown()


def add(window: Window, data: bytes = b"sound of voices") -> str:
    code, answer = window("POST", "/api/files", {"name": "Talk.mp4", "bytes": len(data)})
    assert code == 200, answer
    return answer["file"]["id"]


def test_a_file_is_added_followed_and_saved(window, talkies) -> None:  # noqa: F811
    # Larger than any other request may be.
    data = b"sound" + bytes(3 * MAX_BODY_BYTES)
    key = add(window, data)
    code, answer = window("PUT", f"/api/files/{key}", data)
    assert (code, answer["file"]["id"]) == (200, key)
    for _ in range(3000):
        _code, listed = window("GET", "/api/files")
        if listed["files"][0]["state"] == "done":
            break
        time.sleep(0.02)
    row = listed["files"][0]["transcript_id"]
    code, saved = window("GET", f"/api/transcripts/{row}/export?format=srt")
    assert (code, saved["name"]) == (200, "Talk.srt")
    assert saved["text"].startswith("1\n00:00:00,000 --> ")
    code, saved = window("GET", f"/api/transcripts/{row}/export?format=exe")
    assert (code, saved["ok"]) == (400, False)
    assert window("GET", "/api/transcripts/999/export?format=txt")[0] == 404
    assert window("POST", "/api/files/cancel", {"id": key})[0] == 200
    assert window("GET", "/api/files")[1]["files"] == []


@pytest.mark.parametrize(
    ("changed", "code"),
    [
        ({"X_Talkies_Token": None}, 403),
        ({"X_Talkies_Token": "x" * 43}, 403),
        ({"Origin": None}, 403),
        ({"Origin": "https://example.com"}, 403),
        ({"Host": "example.com"}, 403),
        ({"Content_Type": "application/json"}, 415),
        ({"Content_Type": "multipart/form-data"}, 415),
    ],
)
def test_a_file_is_taken_only_from_the_window(window, talkies, changed, code) -> None:  # noqa: F811
    key = add(window)
    assert window("PUT", f"/api/files/{key}", b"sound of voices", **changed)[0] == code
    assert talkies.files.listing()["files"][0]["state"] == "receiving"
    assert list(talkies.files.folder.iterdir()) == []


def test_adding_needs_the_key_too(window) -> None:
    for method, path, body in (
        ("GET", "/api/files", None),
        ("POST", "/api/files", {"name": "a.mp3", "bytes": 3}),
        ("POST", "/api/files/cancel", {"id": "x"}),
        ("GET", "/api/transcripts/1/export", None),
    ):
        assert window(method, path, body, X_Talkies_Token=None)[0] == 403


def test_refusals_are_said(window) -> None:
    code, answer = window("POST", "/api/files", {"name": "a.mp4", "bytes": files.MAX_BYTES + 1})
    assert code == 400 and "the most Talkies takes is 4 GB" in answer["error"]
    assert window("PUT", "/api/files/unknown", b"sound")[0] == 400
    key = add(window)
    code, answer = window("PUT", f"/api/files/{key}", b"another length")
    assert code == 400 and "changed" in answer["error"]
    code, answer = window("PUT", f"/api/files/{key}", b"", Content_Length="-5")
    assert code == 400


def test_a_window_that_stops_sending_is_let_go(window, talkies, monkeypatch) -> None:  # noqa: F811
    monkeypatch.setattr(files, "STALL_SECONDS", 0.3)
    key = add(window)
    connection = http.client.HTTPConnection(window.host, timeout=10)
    connection.putrequest("PUT", f"/api/files/{key}")
    for name, value in (
        ("X-Talkies-Token", TOKEN),
        ("Origin", f"http://{window.host}"),
        ("Content-Type", "application/octet-stream"),
        ("Content-Length", "15"),
    ):
        connection.putheader(name, value)
    connection.endheaders()
    connection.send(b"sound")
    answer = json.loads(connection.getresponse().read())
    connection.close()
    assert "didn’t arrive" in answer["error"]
    assert talkies.files.listing()["files"][0]["state"] == "failed"
    assert list(talkies.files.folder.iterdir()) == []
