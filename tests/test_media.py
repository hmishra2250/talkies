import subprocess

import pytest

from talkies import media


class Shell:
    def __init__(self, replies: dict[str, str]) -> None:
        self.replies = replies
        self.commands: list[list[str]] = []

    def __call__(self, command: list[str]) -> subprocess.CompletedProcess[str]:
        self.commands.append(command)
        said = " ".join(command[1:3]) if command[0] == "pactl" else command[2].strip()
        reply = next((out for key, out in self.replies.items() if said.startswith(key)), "")
        return subprocess.CompletedProcess(command, 0, reply, "")


def linux(monkeypatch, replies: dict[str, str]) -> Shell:
    shell = Shell(replies)
    monkeypatch.setattr(media, "_run", shell)
    monkeypatch.setattr(media.shutil, "which", lambda _name: "/usr/bin/pactl")
    return shell


def test_linux_mutes_the_default_sink_and_unmutes_that_sink(tmp_path, monkeypatch) -> None:
    shell = linux(
        monkeypatch,
        {"get-default-sink": "speakers\n", "get-sink-mute speakers": "Mute: no\n"},
    )
    muter = media.OutputMuter(tmp_path / "muted.json")
    muter.mute().result()
    assert ["pactl", "set-sink-mute", "speakers", "1"] in shell.commands
    muter.mute().result()  # a second start while muted changes nothing
    assert shell.commands.count(["pactl", "set-sink-mute", "speakers", "1"]) == 1
    muter.restore().result()
    assert shell.commands[-1] == ["pactl", "set-sink-mute", "speakers", "0"]
    assert not (tmp_path / "muted.json").exists()


def test_already_muted_speakers_stay_muted(tmp_path, monkeypatch) -> None:
    shell = linux(
        monkeypatch,
        {"get-default-sink": "speakers\n", "get-sink-mute speakers": "Mute: yes\n"},
    )
    muter = media.OutputMuter(tmp_path / "muted.json")
    muter.mute().result()
    muter.restore().result()
    assert not any("set-sink-mute" in command for command in shell.commands)


def test_a_mute_left_by_a_crash_is_undone(tmp_path, monkeypatch) -> None:
    shell = linux(monkeypatch, {})
    (tmp_path / "muted.json").write_text('{"device": "hdmi"}', encoding="utf-8")
    media.OutputMuter(tmp_path / "muted.json").restore().result()
    assert shell.commands == [["pactl", "set-sink-mute", "hdmi", "0"]]


@pytest.mark.macos
def test_macos_unmutes_only_what_it_muted(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(media, "IS_MACOS", True)
    for found, unmuted in (("false", True), ("true", False), ("missing value", False)):
        shell = Shell({"set found to output": found})
        monkeypatch.setattr(media, "_run", shell)
        muter = media.OutputMuter(tmp_path / f"{found}.json")
        muter.mute().result()
        muter.restore().result()
        assert (["osascript", "-e", media._MAC_UNMUTE] in shell.commands) is unmuted


def test_failures_never_reach_the_recording(tmp_path, monkeypatch) -> None:
    def broken(_command):
        raise subprocess.TimeoutExpired("pactl", 5)

    monkeypatch.setattr(media, "_run", broken)
    monkeypatch.setattr(media.shutil, "which", lambda _name: "/usr/bin/pactl")
    media.OutputMuter(tmp_path / "muted.json").mute().result()
