"""Other sound while dictating: what is changed, and that exactly that is put back."""

import json
import subprocess
import time

import pytest

from talkies import hush, media
from talkies.config import Config, load_config

SPOTIFY = "org.mpris.MediaPlayer2.spotify"
FIREFOX = "org.mpris.MediaPlayer2.firefox.instance_1_42"


class Desktop:
    """A Linux desktop's sound: one sink and some players, behind pactl and busctl."""

    def __init__(self, volumes=(43690, 40000), muted=False, players=None) -> None:
        self.sinks = {"speakers": {"volumes": list(volumes), "muted": muted}}
        self.default = "speakers"
        self.players = dict(players or {})
        self.commands: list[list[str]] = []

    def __call__(self, command: list[str]) -> subprocess.CompletedProcess[str]:
        self.commands.append(command)
        out = self.pactl(*command[1:]) if command[0] == "pactl" else self.busctl(*command[4:])
        return subprocess.CompletedProcess(command, 0 if out is not None else 1, out or "", "")

    def pactl(self, what, sink="", *values):
        if what == "get-default-sink":
            return self.default + "\n"
        if sink not in self.sinks:
            return None
        state = self.sinks[sink]
        if what == "get-sink-mute":
            return f"Mute: {'yes' if state['muted'] else 'no'}\n"
        if what == "set-sink-mute":
            state["muted"] = values == ("1",)
        if what == "set-sink-volume":
            state["volumes"] = [int(value) for value in values]
        channels = zip(("front-left", "front-right"), state["volumes"], strict=True)
        return "Volume: " + ",   ".join(
            f"{name}: {v} /  {round(v / 655.36)}% / -10.57 dB" for name, v in channels
        )

    def busctl(self, *arguments):
        if arguments[-1] == "list":
            return "".join(f"{name}  12 player\n" for name in [":1.7", *self.players])
        player, member = arguments[1], arguments[4]
        if player not in self.players:
            return None
        if arguments[0] == "get-property":
            return f's "{self.players[player]}"\n'
        self.players[player] = {"Pause": "Paused", "Play": "Playing"}[member]
        return ""


@pytest.fixture
def speakers(tmp_path, monkeypatch):
    def install(desktop) -> media.Speakers:
        monkeypatch.setattr(media, "_run", desktop)
        monkeypatch.setattr(hush.shutil, "which", lambda name: f"/usr/bin/{name}")
        return media.Speakers(tmp_path / "muted.json")

    return install


def test_lower_turns_each_channel_down_and_puts_its_own_volume_back(speakers) -> None:
    desktop = Desktop(volumes=(43690, 40000))
    talkies = speakers(desktop)
    talkies.hush("lower").result()
    assert desktop.sinks["speakers"]["volumes"] == [10922, 10000]  # a quarter, balance kept
    talkies.hush("lower").result()  # a second start does not lower it again
    assert desktop.sinks["speakers"]["volumes"] == [10922, 10000]
    talkies.restore().result()
    assert desktop.sinks["speakers"] == {"volumes": [43690, 40000], "muted": False}
    assert not talkies.marker.exists()


def test_a_volume_the_user_moved_meanwhile_stays(speakers) -> None:
    desktop = Desktop()
    talkies = speakers(desktop)
    talkies.hush("lower").result()
    desktop.sinks["speakers"]["volumes"] = [30000, 30000]
    talkies.restore().result()
    assert desktop.sinks["speakers"]["volumes"] == [30000, 30000]


def test_the_output_that_was_lowered_is_the_one_put_back(speakers) -> None:
    desktop = Desktop()
    desktop.sinks["headset"] = {"volumes": [60000, 60000], "muted": False}
    talkies = speakers(desktop)
    talkies.hush("lower").result()
    desktop.default = "headset"  # plugged in mid-dictation
    talkies.restore().result()
    assert desktop.sinks["speakers"]["volumes"] == [43690, 40000]
    assert desktop.sinks["headset"]["volumes"] == [60000, 60000]


def test_an_output_unplugged_meanwhile_is_put_back_once_it_returns(speakers) -> None:
    desktop = Desktop(players={SPOTIFY: "Playing"})
    talkies = speakers(desktop)
    talkies.hush("pause").result()
    headset = desktop.sinks.pop("speakers")
    talkies.restore().result()
    assert desktop.players[SPOTIFY] == "Playing"  # the music doesn't wait for it
    assert talkies.marker.exists()
    desktop.players[SPOTIFY] = "Paused"  # by the user, later on
    desktop.sinks["speakers"] = headset
    talkies.restore().result()
    assert headset["muted"] is False and not talkies.marker.exists()
    assert desktop.players[SPOTIFY] == "Paused"


def test_pause_stops_what_plays_and_mutes_the_rest(speakers) -> None:
    phone = "org.mpris.MediaPlayer2.kdeconnect.mpris_000001"
    proxy = "org.mpris.MediaPlayer2.playerctld"
    vlc = "org.mpris.MediaPlayer2.vlc"
    before = {SPOTIFY: "Playing", FIREFOX: "Playing", vlc: "Paused", phone: "Playing"}
    desktop = Desktop(players={**before, proxy: "Playing"})
    talkies = speakers(desktop)
    talkies.hush("pause").result()
    assert desktop.sinks["speakers"]["muted"] is True
    assert desktop.players[SPOTIFY] == desktop.players[FIREFOX] == "Paused"
    assert desktop.players[phone] == "Playing"  # a phone's music is not this computer's sound
    talkies.restore().result()
    assert desktop.players == {**before, proxy: "Playing"}  # VLC was paused, and still is
    assert desktop.sinks["speakers"]["muted"] is False


def test_a_player_closed_or_stopped_meanwhile_is_not_started(speakers) -> None:
    desktop = Desktop(players={SPOTIFY: "Playing", FIREFOX: "Playing"})
    talkies = speakers(desktop)
    talkies.hush("pause").result()
    del desktop.players[SPOTIFY]
    desktop.players[FIREFOX] = "Stopped"
    talkies.restore().result()
    assert desktop.players == {FIREFOX: "Stopped"}


def test_speakers_muted_by_the_user_stay_muted_while_music_resumes(speakers) -> None:
    desktop = Desktop(muted=True, players={SPOTIFY: "Playing"})
    talkies = speakers(desktop)
    talkies.hush("pause").result()
    talkies.restore().result()
    assert desktop.sinks["speakers"]["muted"] is True
    assert desktop.players[SPOTIFY] == "Playing"


def test_nothing_to_change_leaves_nothing_behind(speakers) -> None:
    desktop = Desktop(volumes=(0, 0), muted=True)
    talkies = speakers(desktop)
    for how in ("leave", "lower", "mute", "pause"):
        talkies.hush(how).result()
        assert not talkies.marker.exists(), how
    talkies.restore().result()
    assert not any("set" in word for command in desktop.commands for word in command[1:2])


@pytest.mark.parametrize(("minutes", "resumes"), [(1, True), (60, False)])
def test_after_a_crash_the_sound_is_put_back_and_recent_music_resumed(
    speakers, tmp_path, minutes, resumes
) -> None:
    desktop = Desktop(players={SPOTIFY: "Playing"})
    crashed = speakers(desktop)
    crashed.hush("pause").result()
    left = json.loads(crashed.marker.read_text())
    crashed.marker.write_text(json.dumps({**left, "at": time.time() - minutes * 60}))
    media.Speakers(tmp_path / "muted.json").restore().result()  # the next Talkies
    assert desktop.sinks["speakers"]["muted"] is False
    # An hour later, music starting by itself would be a fright.
    assert desktop.players[SPOTIFY] == ("Playing" if resumes else "Paused")


def test_what_was_done_is_on_disk_before_the_volume_changes(speakers, monkeypatch) -> None:
    desktop = Desktop()
    talkies = speakers(desktop)

    def killed(command):
        if command[1] == "set-sink-volume":
            raise subprocess.TimeoutExpired("pactl", 5)
        return desktop(command)

    monkeypatch.setattr(media, "_run", killed)
    talkies.hush("lower").result()
    assert json.loads(talkies.marker.read_text())["volume"] == [43690, 40000]


def test_a_damaged_file_is_cleared(speakers) -> None:
    desktop = Desktop()
    talkies = speakers(desktop)
    for text in ("", "[1]", "{"):
        talkies.marker.write_text(text)
        talkies.restore().result()
        assert not talkies.marker.exists()
    assert desktop.commands == []


# ---- macOS ----------------------------------------------------------------------------------


class Mac:
    """A Mac's outputs (Core Audio) and players (osascript)."""

    VOLUME, MUTED = "vmvc", "mute"

    def __init__(self, players=None) -> None:
        self.volumes = {"BuiltIn": 0.9375, "AirPods": 0.5}
        self.muted = {"BuiltIn": 0, "AirPods": 0}
        self.default = "BuiltIn"
        self.players = dict(players or {})

    def current(self) -> str:
        return self.default

    def get(self, uid, what):
        if uid not in self.volumes:
            raise OSError(f"The output {uid} is not connected")
        return (self.volumes if what == self.VOLUME else self.muted)[uid]

    def set(self, uid, what, to) -> None:
        self.get(uid, what)
        if what == self.VOLUME:
            to = round(to * 16) / 16  # a Bluetooth headset's steps
        (self.volumes if what == self.VOLUME else self.muted)[uid] = to

    def run(self, command) -> subprocess.CompletedProcess[str]:
        said = ""
        if command[1:3] == ["-e", hush.MAC_MUTE]:
            said = "true" if self.muted[self.default] else "false"
            self.muted[self.default] = 1
        elif command[1:3] == ["-e", hush.MAC_UNMUTE]:
            self.muted[self.default] = 0
        else:
            state, what, *asked = command[command.index(hush.MAC_TELL_PLAYERS) + 1 :]
            told = [name for name in asked if self.players.get(name) == state]
            self.players |= dict.fromkeys(told, {"pause": "paused", "play": "playing"}[what])
            said = json.dumps(told)
        return subprocess.CompletedProcess(command, 0, said + "\n", "")


@pytest.fixture
def on_a_mac(tmp_path, monkeypatch):
    def install(mac) -> media.Speakers:
        monkeypatch.setattr(media, "IS_MACOS", True)
        monkeypatch.setattr(media, "_run", mac.run)
        monkeypatch.setattr(hush, "MacOutputs", lambda: mac)
        return media.Speakers(tmp_path / "muted.json")

    return install


@pytest.mark.macos
def test_mac_volume_comes_back_to_the_step_it_was_at(on_a_mac) -> None:
    mac = Mac()
    talkies = on_a_mac(mac)
    talkies.hush("lower").result()
    assert mac.volumes["BuiltIn"] == 0.25  # as near a quarter of it as the output has
    talkies.restore().result()
    assert mac.volumes["BuiltIn"] == 0.9375  # not AppleScript's 94%


@pytest.mark.macos
def test_mac_volume_moved_by_the_user_stays(on_a_mac) -> None:
    mac = Mac()
    talkies = on_a_mac(mac)
    talkies.hush("lower").result()
    mac.volumes["BuiltIn"] = 0.5
    talkies.restore().result()
    assert mac.volumes["BuiltIn"] == 0.5


@pytest.mark.macos
@pytest.mark.parametrize("how", ["mute", "lower"])
def test_mac_puts_back_the_output_it_changed(on_a_mac, how) -> None:
    mac = Mac()
    talkies = on_a_mac(mac)
    talkies.hush(how).result()
    mac.default = "AirPods"  # put on mid-dictation
    talkies.restore().result()
    assert mac.muted == {"BuiltIn": 0, "AirPods": 0}
    assert mac.volumes == {"BuiltIn": 0.9375, "AirPods": 0.5}


@pytest.mark.macos
def test_mac_pauses_only_what_plays_and_mutes_the_rest(on_a_mac) -> None:
    before = {"com.apple.Music": "playing", "com.spotify.client": "paused"}
    mac = Mac(players=before)
    talkies = on_a_mac(mac)
    talkies.hush("pause").result()
    assert mac.muted["BuiltIn"] == 1
    assert set(mac.players.values()) == {"paused"}
    talkies.restore().result()
    assert mac.players == before and mac.muted["BuiltIn"] == 0


@pytest.mark.macos
def test_a_mac_output_without_a_volume_is_left_alone(on_a_mac) -> None:
    mac = Mac()
    mac.default = "HDMI"
    talkies = on_a_mac(mac)
    talkies.hush("lower").result()
    assert not talkies.marker.exists()
    assert mac.volumes == {"BuiltIn": 0.9375, "AirPods": 0.5}


# ---- the setting ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("behavior", "expected"),
    [
        ("", "leave"),
        ("mute_while_dictating = false", "leave"),
        ("mute_while_dictating = true", "mute"),  # from before there was a choice
        ('mute_while_dictating = true\nother_sound = "leave"', "leave"),
        ('other_sound = "pause"', "pause"),
        ('other_sound = "quieter"', "leave"),
        ("other_sound = 3", "leave"),
    ],
)
def test_the_old_mute_switch_keeps_its_meaning(tmp_path, behavior, expected) -> None:
    path = tmp_path / "config.toml"
    path.write_text(f"[behavior]\n{behavior}\n", encoding="utf-8")
    assert load_config(path).behavior.other_sound == expected
    assert Config().behavior.other_sound == "leave"
