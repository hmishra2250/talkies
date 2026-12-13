"""Synthetic audio only. Tests private listening state and HTTP boundaries."""

import hashlib
import http.client
import json
import os
import threading
import wave
from pathlib import Path

import pytest
from listen import Study, make_server


def panel(tmp_path, texts=None):
    texts = texts or [
        ("old words", "right words", "right words"),
        ("Hello.", "hello", "another"),
        ("same", "same", "same"),
        ("first", "first", ""),
    ]
    audio = tmp_path / "audio"
    audio.mkdir()
    rows = []
    for index, (stock, corrected, nano) in enumerate(texts):
        key = f"{index:024x}"
        path = audio / (key + ".wav")
        with wave.open(str(path), "wb") as stream:
            stream.setnchannels(1)
            stream.setsampwidth(2)
            stream.setframerate(16000)
            stream.writeframes(b"\x00\x00" * 160)
        rows.append(
            {
                "id": key,
                "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                "stock": stock,
                "corrected": corrected,
                "nano": nano,
            }
        )
    (tmp_path / "panel.jsonl").write_text("\n".join(json.dumps(row) for row in rows) + "\n")
    return rows


def vote(study, key, engines, **values):
    selected = [
        chr(97 + index)
        for index, group in enumerate(study.state["layout"][key])
        if set(group) & set(engines)
    ]
    study.save(key, {"selected": selected, **values})


def test_blind_layout_deduplicates_and_resumes(tmp_path):
    rows = panel(tmp_path)
    study = Study(tmp_path)
    public = study.public()
    assert public["total"] == 4
    assert public["disagreements"] == 3
    assert len(public["items"]) == 3
    assert public["items"][0]["id"] == rows[0]["id"]
    assert len(public["items"][0]["options"]) == 2
    assert all("engine" not in option for item in public["items"] for option in item["options"])
    assert any(option["text"] == "" for item in public["items"] for option in item["options"])
    vote(study, rows[0]["id"], ["corrected"], verified=True, transcript="verified words")
    reloaded = Study(tmp_path)
    assert reloaded.state == study.state
    assert reloaded.public()["verified"] == 1
    assert len(reloaded.public(agreements=True)["items"]) == 4
    assert os.stat(tmp_path).st_mode & 0o777 == 0o700
    assert os.stat(tmp_path / "audio").st_mode & 0o777 == 0o700
    for name in ("panel.jsonl", "listening.json", "audio/" + rows[0]["id"] + ".wav"):
        assert os.stat(tmp_path / name).st_mode & 0o777 == 0o600


def test_paired_counts_include_matching_and_unjudged_outputs(tmp_path):
    rows = panel(
        tmp_path,
        [
            ("a", "b", "b"),
            ("c", "c", "d"),
            ("e", "f", "g"),
            ("h", "h", "h"),
        ],
    )
    study = Study(tmp_path)
    vote(study, rows[0]["id"], ["corrected"])
    vote(study, rows[1]["id"], ["stock"])
    vote(study, rows[2]["id"], [], neither=True)
    result = study.summary()
    assert result["reviewed"] == 3 and result["verified"] == 0
    assert result["complete"] is False
    pair = result["comparisons"]["stock_vs_corrected"]
    assert pair == {
        "first_wins": 0,
        "second_wins": 1,
        "ties": 1,
        "neither": 1,
        "third_wins": 0,
        "unjudged": 1,
        "identical_outputs": 2,
    }
    vote(study, rows[3]["id"], [], skipped=True)
    assert study.summary()["comparisons"]["stock_vs_nano"]["unjudged"] == 1
    vote(study, rows[3]["id"], ["stock"])
    assert study.summary()["complete"] is True


def test_verified_reference_requires_explicit_confirmation(tmp_path):
    rows = panel(tmp_path)
    study = Study(tmp_path)
    key = rows[0]["id"]
    vote(study, key, ["stock"], transcript="unchecked")
    assert study.state["reviews"][key]["transcript"] == ""
    assert study.summary()["verified"] == 0
    vote(study, key, [], neither=True, verified=True, transcript="")
    assert study.state["reviews"][key]["verified"] is True
    assert study.summary()["verified"] == 1


@pytest.mark.parametrize(
    "value",
    [
        {},
        {"selected": ["z"]},
        {"selected": ["a", "a"]},
        {"selected": ["a"], "neither": True},
        {"skipped": True, "verified": True},
        {"selected": ["a"], "verified": "true"},
        {"selected": ["a"], "transcript": 12},
    ],
)
def test_rejects_ambiguous_or_invalid_votes(tmp_path, value):
    rows = panel(tmp_path)
    study = Study(tmp_path)
    with pytest.raises(ValueError):
        study.save(rows[0]["id"], value)
    assert not study.state["reviews"]


def test_rejects_panel_changes_and_audio_tampering(tmp_path):
    rows = panel(tmp_path)
    Study(tmp_path)
    path = tmp_path / "panel.jsonl"
    path.write_text(path.read_text().replace("old words", "changed"))
    with pytest.raises(ValueError, match="Panel changed"):
        Study(tmp_path)
    path.write_text("\n".join(json.dumps(row) for row in rows) + "\n")
    audio = tmp_path / "audio" / (rows[0]["id"] + ".wav")
    audio.write_bytes(b"changed")
    with pytest.raises(ValueError, match="fingerprint"):
        Study(tmp_path)


def test_rejects_audio_symlink_and_duplicate_id(tmp_path):
    rows = panel(tmp_path)
    audio = tmp_path / "audio" / (rows[0]["id"] + ".wav")
    copy = tmp_path / "copy.wav"
    audio.rename(copy)
    audio.symlink_to(copy)
    with pytest.raises(ValueError):
        Study(tmp_path)
    audio.unlink()
    copy.rename(audio)
    with (tmp_path / "panel.jsonl").open("a") as stream:
        stream.write(json.dumps(rows[0]) + "\n")
    with pytest.raises(ValueError, match="duplicate"):
        Study(tmp_path)


def test_http_blinding_host_origin_csrf_and_validation(tmp_path):
    rows = panel(tmp_path)
    study = Study(tmp_path)
    server = make_server(study, 0)
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()

    def request(method, path, data=None, **headers):
        connection = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=5)
        body = json.dumps(data) if data is not None else None
        connection.request(method, path, body, headers)
        response = connection.getresponse()
        status, body, response_headers = response.status, response.read(), response.headers
        connection.close()
        return status, body, response_headers

    try:
        assert server.server_address[0] == "127.0.0.1"
        assert request("GET", "/api/panel", Host="hostile.example")[0] == 403
        assert request("GET", "/api/panel", Origin="https://hostile.example")[0] == 403
        assert request("GET", "/api/panel", **{"Sec-Fetch-Site": "cross-site"})[0] == 403
        status, body, headers = request("GET", "/api/panel")
        assert status == 200
        assert headers["Cache-Control"] == "no-store"
        assert "frame-ancestors 'none'" in headers["Content-Security-Policy"]
        public = json.loads(body)
        assert "stock" not in public and "layout" not in public
        key = rows[0]["id"]
        assert request("GET", f"/api/audio/{key}.wav")[0] == 200
        assert request("GET", "/api/audio/../../panel.jsonl")[0] == 404
        assert request("GET", "/panel.jsonl")[0] == 404
        assert request("GET", "/api/summary")[0] == 404
        value = {"id": key, "selected": ["a"]}
        assert request("POST", "/api/review", value)[0] == 403
        token = {"X-Study-Token": public["token"]}
        assert request("POST", "/api/review", value, **token)[0] == 200
        assert request("POST", "/api/review", {"id": key}, **token)[0] == 400
        assert request("POST", "/api/review", {"id": [], "selected": ["a"]}, **token)[0] == 400
        assert Study(tmp_path).state["reviews"][key]["selected"] == ["a"]
        status, body, _ = request("GET", "/")
        assert status == 200
        assert b"(No text returned)" in body
        assert Path(__file__).with_name("listen.html").read_bytes() == body
    finally:
        server.shutdown()
        server.server_close()
        worker.join(timeout=5)


def test_pair_third_winner_is_separate_from_neither(tmp_path):
    rows = panel(tmp_path, [("a", "b", "c"), ("a", "b", "c")])
    study = Study(tmp_path)
    vote(study, rows[0]["id"], ["nano"])
    vote(study, rows[1]["id"], [], neither=True)
    result = study.summary()["comparisons"]["stock_vs_corrected"]
    assert result["third_wins"] == result["neither"] == 1
    assert study.summary()["disagreements_complete"] is True


def test_disagreements_complete_does_not_require_identical_rows(tmp_path):
    rows = panel(tmp_path, [("a", "b", "c"), ("a", "a", "a")])
    study = Study(tmp_path)
    vote(study, rows[0]["id"], ["stock", "corrected"])
    result = study.summary()
    assert result["disagreements_complete"] is True
    assert result["complete"] is False
    assert result["comparisons"]["stock_vs_corrected"]["ties"] == 1


def test_failed_write_does_not_mark_review_saved(tmp_path, monkeypatch):
    import listen

    rows = panel(tmp_path)
    study = Study(tmp_path)

    def fail(*_args):
        raise OSError("Disk full")

    monkeypatch.setattr(listen, "atomic_json", fail)
    with pytest.raises(OSError):
        vote(study, rows[0]["id"], ["stock"])
    assert not study.state["reviews"]


def test_only_one_writer_server_per_study(tmp_path):
    panel(tmp_path)
    study = Study(tmp_path)
    server = make_server(study, 0)
    try:
        with pytest.raises(BlockingIOError):
            make_server(Study(tmp_path), 0)
    finally:
        server.server_close()
    replacement = make_server(Study(tmp_path), 0)
    replacement.server_close()
