import importlib.util
import json
import struct
import sys
import wave
from pathlib import Path

import pytest

SPEC = importlib.util.spec_from_file_location(
    "study_capture", Path(__file__).with_name("capture.py")
)
C = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(C)


def write_wav(path, values=(1000, -1000), rate=16000):
    with wave.open(str(path), "wb") as wav:
        wav.setparams((1, 2, rate, 0, "NONE", "not compressed"))
        wav.writeframes(struct.pack("<" + "h" * len(values), *values))


def fake_capture(monkeypatch):
    called = []

    class FakeRecorder:
        endings = []

        def start(self, path, *, include_system_audio):
            assert not include_system_audio
            called.append(("start", path))
            write_wav(path)
            self.path = path

        def stop(self):
            called.append(("stop", self.path))
            return self.path

    monkeypatch.setattr(C.audio, "input_devices", lambda: [dict(value="Test mic", kind="builtin")])
    monkeypatch.setattr(C.audio, "make_recorder", lambda cfg: FakeRecorder())
    monkeypatch.setattr(C.audio, "recorder_kind", lambda cfg: "test-backend")
    return called


def test_levels_include_silence_without_invalid_json(tmp_path):
    path = tmp_path / "voice.wav"
    write_wav(path, (0, 32767, -32768, 0))
    level = C.levels(path)
    assert level["peak_dbfs"] == 0
    assert level["full_scale_samples"] == 2
    assert level["duration"] == 4 / 16000
    write_wav(path, (0, 0))
    level = C.levels(path)
    assert level["silence"] and level["rms_dbfs"] is None
    json.dumps(level, allow_nan=False)


def test_resolves_automatic_and_marks_default_unknown():
    config, data = C.resolve_microphone(
        C.AudioConfig(microphone="auto"), [dict(value="Test mic", kind="builtin")]
    )
    assert config.microphone == "Test mic" and data["identity_known"]
    config, data = C.resolve_microphone(C.AudioConfig(microphone="default"), [])
    assert config.microphone == "default" and not data["identity_known"]
    with pytest.raises(C.audio.AudioError):
        C.resolve_microphone(
            C.AudioConfig(microphone="auto"), [dict(value="Virtual input", kind="virtual")]
        )


def test_script_rejects_duplicate_ids_and_nonempty_silence_allowed(tmp_path):
    script = tmp_path / "script.jsonl"
    row = dict(id="line1", text="", slice="silence", terms=[])
    script.write_text(json.dumps(row))
    assert C.load_script(script) == [row]
    script.write_text(json.dumps(row) + "\n" + json.dumps(row))
    with pytest.raises(ValueError, match="unique"):
        C.load_script(script)
    script.write_text(json.dumps(dict(id="line1", text="", terms=[])))
    with pytest.raises(ValueError, match="speech line"):
        C.load_script(script)


def test_declining_start_does_not_open_microphone(tmp_path, monkeypatch):
    calls = fake_capture(monkeypatch)
    config = C.AudioConfig(microphone="auto")
    output = tmp_path / "session"
    cases = C.capture_session(output, config, ask=lambda _: "q", say=lambda _: None)
    assert cases == calls == []
    assert not (output / "cases.jsonl").exists()
    assert json.loads((output / "session.json").read_text())["accepted"] == 0
    assert config.microphone == "auto"
    assert output.stat().st_mode & 0o777 == 0o700
    with pytest.raises(FileExistsError):
        C.capture_session(output, config, ask=lambda _: "q", say=lambda _: None)


def test_accept_reject_fingerprints_and_no_overwrite(tmp_path, monkeypatch):
    calls = fake_capture(monkeypatch)
    answers = iter(["", "", "", "", "", "yes"])
    output = tmp_path / "session"
    row = dict(id="s1", text="An invented line.", terms=["Invented"])
    cases = C.capture_session(
        output,
        C.AudioConfig(),
        [row],
        "f" * 64,
        ask=lambda _: next(answers),
        say=lambda _: None,
    )
    assert len(cases) == 1 and len(calls) == 4
    takes = list(output.glob("take-*"))
    assert len(takes) == 2
    statuses = [json.loads((d / "capture.json").read_text())["status"] for d in takes]
    assert sorted(statuses) == ["accepted", "rejected"]
    case = cases[0]
    assert case["id"] == "s1" and case["reference"] == row["text"]
    assert case["label"] == "owner-scripted" and case["target_terms"] == ["Invented"]
    manifest = Path(case["audio"]).parent / "capture.json"
    assert C.digest(manifest) == case["capture_manifest_sha256"]
    assert C.digest(Path(case["audio"])) == case["sha256"]
    meta = json.loads(manifest.read_text())
    assert meta["script_sha256"] == "f" * 64
    assert meta["prompt_confirmed"] and meta["microphone"]["identity_known"]
    assert Path(case["audio"]).stat().st_mode & 0o777 == 0o600
    assert json.loads((output / "cases.jsonl").read_text()) == case
    assert json.loads((output / "session.json").read_text())["complete"]


def test_interruption_stops_and_keeps_take_private(tmp_path, monkeypatch):
    calls = fake_capture(monkeypatch)
    answers = iter(["", KeyboardInterrupt()])

    def ask(_):
        value = next(answers)
        if isinstance(value, BaseException):
            raise value
        return value

    output = tmp_path / "session"
    assert C.capture_session(output, C.AudioConfig(), ask=ask, say=lambda _: None) == []
    assert [c[0] for c in calls] == ["start", "stop"]
    meta = json.loads(next(output.glob("take-*/capture.json")).read_text())
    assert meta["status"] == "interrupted"
    assert not (output / "cases.jsonl").exists()


def test_output_must_stay_outside_checkout_and_cli_is_interactive(monkeypatch):
    with pytest.raises(ValueError, match="outside"):
        C.prepare_output(C.REPO / "untracked-recordings")
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False)
    with pytest.raises(SystemExit):
        C.main(["--output", "/unused/private-recordings"])


def test_resume_keeps_accepted_recordings(tmp_path, monkeypatch):
    fake_capture(monkeypatch)
    output = tmp_path / "session"
    script = [dict(id="A", text="First"), dict(id="B", text="Second")]
    answers = iter(["", "", "yes", "q", "", "", "yes"])
    args = (output, C.AudioConfig(), script, "a" * 64, lambda _: next(answers), lambda _: None)
    first = C.capture_session(*args)
    assert len(first) == 1
    finished = C.capture_session(*args, resume=True)
    assert finished[0] == first[0] and len(finished) == 2
    with pytest.raises(ValueError, match="already complete"):
        C.capture_session(*args, resume=True)
