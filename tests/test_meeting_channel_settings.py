"""The policy is chosen when capture starts. A retry uses the current settings."""

from __future__ import annotations

import json

import pytest
from test_service import LiveTranscriber, StereoMeetingRecorder, _all_speech, service
from test_web_app import NODE, run_page
from test_web_settings import PAGE

from talkies.config import load_config, save_setting


def test_legacy_settings_keep_the_existing_policy(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text("[behavior]\nseparate_channels = true\n")
    assert not load_config(path).behavior.adaptive_channels
    save_setting("behavior", "adaptive_channels", True, path=path)
    config = load_config(path)
    assert config.behavior.adaptive_channels and config.behavior.separate_channels


@pytest.mark.parametrize(
    ("separate", "adaptive", "expected"),
    [(False, True, "mixed"), (True, True, "adaptive"), (True, False, "separate")],
)
def test_stereo_choice_survives_stop_and_retry(tmp_path, monkeypatch, separate, adaptive, expected):
    monkeypatch.setattr("talkies.daemon.publish", lambda _state: None)
    monkeypatch.setattr("talkies.daemon.save_setting", lambda *args: None)
    monkeypatch.setattr("talkies.live.find_speech", _all_speech)
    monkeypatch.setattr("talkies.audio.default_monitor_source", lambda: "speakers.monitor")
    instance = service(tmp_path, monkeypatch)
    instance.recorder = StereoMeetingRecorder()
    instance.transcriber = LiveTranscriber()
    instance.set_option("separate_channels", separate)
    instance.set_option("adaptive_channels", adaptive)
    instance.handle({"command": "start", "mode": "meeting"})
    live = instance.active.live
    assert live.by_channel is (expected == "separate")
    assert live.adaptive_channels is (expected == "adaptive")
    finished = instance.handle({"command": "stop"})
    meeting = finished["transcript_id"]

    def saved():
        return json.loads(instance.store.get(meeting)["metadata_json"])

    metadata = saved()
    assert metadata["channels"] == expected
    if expected == "adaptive":
        assert metadata["adaptive_chunks"] == 0
        assert isinstance(metadata["adaptive_echo"], bool)
    instance.set_option("separate_channels", True)
    instance.set_option("adaptive_channels", expected != "adaptive")
    instance.handle({"command": "retry_transcript", "transcript_id": meeting})
    after = saved()
    assert after["channels"] == ("separate" if expected == "adaptive" else "adaptive")
    assert ("adaptive_chunks" in after) == (expected != "adaptive")


@pytest.mark.skipif(NODE is None, reason="node runs the dashboard")
@pytest.mark.parametrize("shell", ["?shell=native", "?shell=gnome"])
def test_interruption_choice_is_nested_in_channel_separation(tmp_path, shell):
    result = run_page(
        tmp_path,
        PAGE
        + """
const rows = () => switchRows(S.settings.switches, "transcript").join("");
const before = rows();
S.settings.switches.separate_channels = false;
const off = rows();
S.settings.switches.separate_channels = true;
delete S.settings.switches.adaptive_channels;
return {before, off, legacy: rows()};
""",
        search=shell,
    )
    key = 'data-key="adaptive_channels"'
    assert result["before"].count(key) == 1
    assert key not in result["off"] and key not in result["legacy"]
    assert 'data-key="separate_channels"' in result["off"]


@pytest.mark.skipif(NODE is None, reason="node runs the dashboard")
def test_transcript_reports_actual_adaptive_work_and_echo(tmp_path):
    result = run_page(
        tmp_path,
        """
const label = (metadata) => channelNote({mode: "meeting", metadata});
const adaptive = {channels: "adaptive", adaptive_chunks: 2};
return {
  none: label({}),
  mixed: label({channels: "mixed"}),
  split: label(adaptive),
  echo: label({...adaptive, adaptive_echo: true}),
  onlyEcho: label({...adaptive, adaptive_chunks: 0, adaptive_echo: true}),
  unsafe: label({...adaptive, adaptive_chunks: "<script>"}),
};
""",
    )
    assert not result["none"] and not result["mixed"]
    assert "2 passages" in result["split"] and "echo" not in result["split"]
    assert "2 passages" in result["echo"] and "echo" in result["echo"]
    assert "echo" in result["onlyEcho"] and "0 passages" not in result["onlyEcho"]
    assert "<script>" not in result["unsafe"]
