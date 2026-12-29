import subprocess

import pytest

from talkies import hush, media


class Shell:
    def __init__(self, replies: dict[str, str]) -> None:
        self.replies = replies
        self.commands: list[list[str]] = []

    def __call__(self, command: list[str]) -> subprocess.CompletedProcess[str]:
        self.commands.append(command)
        said = " ".join(command[1:3]) if command[0] == "pactl" else command[2].strip()
        reply = next((out for key, out in self.replies.items() if said.startswith(key)), "")
        return subprocess.CompletedProcess(command, 0, reply, "")


class Done:
    def poll(self) -> int:
        return 0


def linux(monkeypatch, replies: dict[str, str]) -> Shell:
    shell = Shell(replies)
    monkeypatch.setattr(media, "_run", shell)
    monkeypatch.setattr(media, "_spawn", lambda command: shell.commands.append(command) or Done())
    monkeypatch.setattr(media.shutil, "which", lambda _name: "/usr/bin/pactl")
    return shell


def test_linux_mutes_the_default_sink_and_unmutes_that_sink(tmp_path, monkeypatch) -> None:
    shell = linux(
        monkeypatch,
        {"get-default-sink": "speakers\n", "get-sink-mute speakers": "Mute: no\n"},
    )
    muter = media.Speakers(tmp_path / "muted.json")
    muter.hush("mute").result()
    assert ["pactl", "set-sink-mute", "speakers", "1"] in shell.commands
    muter.hush("mute").result()  # a second start while muted changes nothing
    assert shell.commands.count(["pactl", "set-sink-mute", "speakers", "1"]) == 1
    muter.restore().result()
    assert shell.commands[-1] == ["pactl", "set-sink-mute", "speakers", "0"]
    assert not (tmp_path / "muted.json").exists()


def test_already_muted_speakers_stay_muted(tmp_path, monkeypatch) -> None:
    shell = linux(
        monkeypatch,
        {"get-default-sink": "speakers\n", "get-sink-mute speakers": "Mute: yes\n"},
    )
    muter = media.Speakers(tmp_path / "muted.json")
    muter.hush("mute").result()
    muter.restore().result()
    assert not any("set-sink-mute" in command for command in shell.commands)


def test_a_mute_left_by_a_crash_is_undone(tmp_path, monkeypatch) -> None:
    shell = linux(monkeypatch, {})
    (tmp_path / "muted.json").write_text('{"device": "hdmi"}', encoding="utf-8")
    media.Speakers(tmp_path / "muted.json").restore().result()
    assert shell.commands == [["pactl", "set-sink-mute", "hdmi", "0"]]


@pytest.mark.macos
def test_macos_unmutes_only_what_it_muted(tmp_path, monkeypatch) -> None:
    def unknown():
        raise OSError("Core Audio did not say which output is in use")

    monkeypatch.setattr(media, "IS_MACOS", True)
    monkeypatch.setattr(hush, "MacOutputs", unknown)
    for found, unmuted in (("false", True), ("true", False), ("missing value", False)):
        shell = Shell({"set found to output": found})
        monkeypatch.setattr(media, "_run", shell)
        muter = media.Speakers(tmp_path / f"{found}.json")
        muter.hush("mute").result()
        muter.restore().result()
        assert (["osascript", "-e", hush.MAC_UNMUTE] in shell.commands) is unmuted


def test_failures_never_reach_the_recording(tmp_path, monkeypatch) -> None:
    def broken(_command):
        raise subprocess.TimeoutExpired("pactl", 5)

    monkeypatch.setattr(media, "_run", broken)
    monkeypatch.setattr(media.shutil, "which", lambda _name: "/usr/bin/pactl")
    media.Speakers(tmp_path / "muted.json").hush("mute").result()


def test_cues_are_soft_short_wavs_written_once(tmp_path, monkeypatch) -> None:
    import wave

    played: list[list[str]] = []
    monkeypatch.setattr(media, "_spawn", lambda command: played.append(command) or Done())
    monkeypatch.setattr(
        media.shutil, "which", lambda name: f"/usr/bin/{name}" if name == "paplay" else None
    )
    speakers = media.Speakers(tmp_path / "muted.json", tmp_path / "sounds")
    speakers.play("start").result()
    speakers.play("start").result()
    path = tmp_path / "sounds" / f"start-v{media.CUE_VERSION}.wav"
    assert played == [["paplay", str(path)], ["paplay", str(path)]]
    with wave.open(str(path)) as cue:
        assert cue.getframerate() == 44100 and cue.getnframes() / 44100 < 0.2
        samples = memoryview(cue.readframes(cue.getnframes())).cast("h")
        assert max(abs(sample) for sample in samples) < 0.2 * 32767
        assert abs(samples[0]) < 100 and abs(samples[-1]) < 100  # faded: no click


def test_no_player_means_no_cue(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(media.shutil, "which", lambda _name: None)
    media.Speakers(tmp_path / "muted.json").play("stop").result()  # _run would refuse


def test_the_start_cue_plays_before_the_mute(tmp_path, monkeypatch) -> None:
    shell = linux(
        monkeypatch,
        {"get-default-sink": "speakers\n", "get-sink-mute speakers": "Mute: no\n"},
    )
    speakers = media.Speakers(tmp_path / "muted.json", tmp_path / "sounds")
    speakers.play("start")
    speakers.hush("mute")
    speakers.restore()
    speakers.play("stop").result()
    sounds = tmp_path / "sounds"
    assert shell.commands == [
        ["pw-play", str(sounds / f"start-v{media.CUE_VERSION}.wav")],
        ["pactl", "get-default-sink"],
        ["pactl", "get-sink-mute", "speakers"],
        ["pactl", "set-sink-mute", "speakers", "1"],
        ["pactl", "set-sink-mute", "speakers", "0"],
        ["pw-play", str(sounds / f"stop-v{media.CUE_VERSION}.wav")],
    ]


@pytest.mark.macos
def test_macos_plays_cues_in_process_and_keeps_them(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(media, "IS_MACOS", True)
    made: list[str] = []

    class Sound:
        def __init__(self, path):
            made.append(path.name)
            self.plays = 0

        def stop(self):
            pass

        def play(self):
            self.plays += 1
            return True

    monkeypatch.setattr(media, "_mac_sound", Sound)
    waited: list[float] = []
    monkeypatch.setattr(media.time, "sleep", waited.append)
    speakers = media.Speakers(tmp_path / "muted.json", tmp_path / "sounds")
    speakers.play("start").result()
    speakers.play("start").result()
    assert made == [f"start-v{media.CUE_VERSION}.wav"]
    assert speakers._mac_sounds["start"].plays == 2
    assert len(waited) == 2 and sum(waited) < 0.6  # the cue's length, not afplay's 0.85 s


def test_explicit_tone_preview_uses_the_normal_start_stop_sounds(tmp_path, monkeypatch):
    monkeypatch.setattr(media, "IS_MACOS", False)
    monkeypatch.setattr(media, "player", lambda: ["pw-play"])
    played = []
    monkeypatch.setattr(media.subprocess, "run", lambda command, **kw: played.append(command))
    monkeypatch.setattr(media.time, "sleep", lambda _: None)
    speakers = media.Speakers(tmp_path / "marker")
    speakers.preview_tones().result()
    assert [command[0] for command in played] == ["pw-play", "pw-play"]
    assert [command[-1].rsplit("/", 1)[-1] for command in played] == [
        f"start-v{media.CUE_VERSION}.wav",
        f"stop-v{media.CUE_VERSION}.wav",
    ]
    assert not speakers.marker.exists()


def test_explicit_tone_preview_reports_unavailable_linux_playback(tmp_path, monkeypatch):
    monkeypatch.setattr(media, "IS_MACOS", False)
    monkeypatch.setattr(media, "player", lambda: None)
    speakers = media.Speakers(tmp_path / "marker")
    with pytest.raises(OSError, match="audio player"):
        speakers.preview_tones().result()
    speakers.play("start").result()  # Feedback failure must not fail recording.


def test_explicit_tone_preview_reports_mac_output_refusal(tmp_path, monkeypatch):
    monkeypatch.setattr(media, "IS_MACOS", True)

    class Refused:
        def stop(self):
            pass

        def play(self):
            return False

    monkeypatch.setattr(media, "_mac_sound", lambda _: Refused())
    speakers = media.Speakers(tmp_path / "marker")
    with pytest.raises(OSError, match="audio output"):
        speakers.preview_tones().result()
    speakers.play("stop").result()


def test_linux_preview_reports_a_player_that_exits_unsuccessfully(tmp_path, monkeypatch):
    monkeypatch.setattr(media, "IS_MACOS", False)
    monkeypatch.setattr(media, "player", lambda: ["/usr/bin/false"])
    with pytest.raises(OSError, match="audio output"):
        media.Speakers(tmp_path / "marker").preview_tones().result()
