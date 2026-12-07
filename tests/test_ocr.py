"""The Mac's screen reading helper (ocr.py, native/ocr.swift), with fakes: no screen is read."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

from test_service import service

from talkies import daemon, ocr, systap


def test_the_helper_is_built_like_systap(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(systap, "supported", lambda version=None: True)
    monkeypatch.setattr(ocr, "data_dir", lambda: tmp_path)
    monkeypatch.setattr(systap.shutil, "which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(systap, "_developer_tools", lambda: True)
    built: list[list[str]] = []

    def fake_run(command, **_kwargs):
        built.append(command)
        Path(command[-1]).write_text("binary")
        return SimpleNamespace(returncode=0, stderr="")

    monkeypatch.setattr(systap.subprocess, "run", fake_run)
    path = ocr.build()
    assert path == tmp_path / "bin" / "talkies-ocr" and path.exists()
    assert built[0][-3].endswith("talkies-ocr.swift")
    assert ocr.build() == path and len(built) == 1  # unchanged source: not built again


def test_reading_runs_the_helper_for_the_app_and_takes_its_lines(tmp_path, monkeypatch) -> None:
    helper = tmp_path / "talkies-ocr"
    helper.write_text("")
    monkeypatch.setattr(ocr, "IS_MACOS", True)
    monkeypatch.setattr(ocr, "helper_path", lambda: helper)
    calls: list[list[str]] = []

    def run(command, **_kwargs):
        calls.append(command)
        return SimpleNamespace(returncode=0, stdout=json.dumps(["Priya Raman", "", "OK"]))

    monkeypatch.setattr(ocr.subprocess, "run", run)
    assert ocr.read("4242", 77) == ["Priya Raman", "OK"]
    assert calls == [[str(helper), "--pid", "4242", "--window", "77"]]
    assert ocr.read("4242", None) == [] and len(calls) == 1  # no window known: nothing read

    def denied(command, **_kwargs):  # no Screen Recording: [] and exit 3
        return SimpleNamespace(returncode=3, stdout="[]\n")

    monkeypatch.setattr(ocr.subprocess, "run", denied)
    assert ocr.read("4242", 77) == []
    helper.unlink()
    assert ocr.read("4242", 77) == [] and ocr.permission() == "unknown"


def test_too_little_accessibility_text_means_the_title_and_a_few_words() -> None:
    assert ocr.too_little([], "")
    assert ocr.too_little(["Team chat"], "Team chat")
    assert ocr.too_little(["Send", "Team chat"], "Team chat")
    assert not ocr.too_little(["Thanks Priya, the Zephyrine build is green and ready."], "")


def test_screen_reading_is_off_by_default_and_turning_it_on_asks_once(
    tmp_path: Path, monkeypatch
) -> None:
    from talkies.config import BehaviorConfig, load_config

    assert BehaviorConfig().screen_ocr is False
    instance = service(tmp_path, monkeypatch)
    asked: list[bool] = []
    monkeypatch.setattr(daemon.screen_ocr, "request_permission", lambda: asked.append(True))
    monkeypatch.setattr(daemon, "IS_MACOS", True)
    monkeypatch.setattr(daemon, "_mac_permissions", lambda: {})
    monkeypatch.setattr(daemon, "_screen_recording", lambda: "denied")
    assert "screen_recording" not in instance.status()
    assert instance.handle({"command": "set_option", "key": "screen_ocr", "value": True})["ok"]
    assert load_config().behavior.screen_ocr is True
    for _ in range(100):
        if asked:
            break
        __import__("time").sleep(0.01)
    assert asked == [True]
    assert instance.status()["screen_recording"] == "denied"
