import json
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import capture
import personal_offset as study
from offset_infer import apply_gain, prepare
from offset_run import check_predictions
from offset_score import comparison, failures


def test_gain_scales_only_quiet_changing_audio():
    quiet = np.zeros(32000, dtype=np.float32)
    quiet[16000:] = 0.012
    for x in (quiet * 0, quiet * 10, quiet / 100, np.full(3200, 0.01)):
        assert apply_gain(x)[1] is False
    for db in (-20.2, -26.7):
        x = prepare(quiet, db)
        assert 20 * np.log10(abs(x).max()) == pytest.approx(db, abs=0.01)
        y, used = apply_gain(x)
        assert used and y.dtype == np.float32
        assert abs(y).max() == pytest.approx(10 ** (-6 / 20), abs=0.001)
    assert np.max(apply_gain(quiet / 10)[0]) <= 0.0012 * 10 ** (32 / 20) + 1e-6


def test_score_blank_and_false_speech():
    def pred(text):
        return dict(text=text, ms=123, boosted=False)

    rows = [
        dict(reference="Read this", slice="owner-fresh", cohort="personal", duration=15),
        dict(reference="", slice="silence", cohort="personal", duration=5),
    ]
    result = comparison(rows, [pred("Read this"), pred("")], [pred(""), pred("noise")])
    assert result["new_false_speech"] == result["new_blank"] == 1
    assert result["errors"] == result["words"] == 2
    assert result["p95_ms"] == 123


def test_inconclusive_and_regression_block():
    row = dict(
        errors=4,
        delta_ci95=[-0.6, 0.1],
        p95_ms=100,
        terms=10,
        new_blank=0,
        new_critical=0,
        new_false_speech=0,
    )
    panel = {"stock": dict(row, errors=5), "offset": row}
    checks = failures(
        dict(natural=panel, low=dict(panel, offset=dict(row, errors=6))), "stock", "offset"
    )
    assert checks == ["natural WER improvement unconfirmed", "low WER"]


def test_wrong_offset_is_rejected(tmp_path):
    f = tmp_path / "output"
    f.write_text(json.dumps({"runtime": {}}))
    with pytest.raises(ValueError, match="Unexpected frontend"):
        check_predictions(f, "offset", [])


def test_personal_panel_contract():
    rows = [
        v for name in study.SESSIONS for v in capture.load_script(study.PROMPTS / (name + ".jsonl"))
    ]
    assert len({r["id"] for r in rows}) == 48
    assert sum(r.get("slice") == "silence" for r in rows) == 8
    assert len({t for r in rows for t in r["terms"] if t in r["text"]}) == 40


def test_private_capture_to_panel_with_synthetic_wavs(tmp_path, monkeypatch):
    import itertools
    import wave

    counter = itertools.count(1)

    class Fake:
        endings = []

        def start(self, path, include_system_audio):
            assert not include_system_audio
            self.path = path

        def stop(self):
            with wave.open(str(self.path), "wb") as f:
                f.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
                f.writeframes(np.full(3200, next(counter), dtype="<i2").tobytes())

    monkeypatch.setattr(study, "ROOT", tmp_path)
    monkeypatch.setattr(capture.audio, "input_devices", lambda: [])
    monkeypatch.setattr(capture.audio, "recorder_kind", lambda cfg: "fake")
    monkeypatch.setattr(capture.audio, "make_recorder", lambda cfg: Fake())
    for name in study.SESSIONS:
        script = study.PROMPTS / (name + ".jsonl")
        answers = iter(["", "", "yes"] * 24)
        capture.capture_session(
            tmp_path / name,
            capture.AudioConfig(),
            capture.load_script(script),
            capture.digest(script),
            ask=lambda _, answers=answers: next(answers),
            say=lambda _: None,
        )
    rows = study.panel()
    assert len(rows) == 48
    assert len({r["session"] for r in rows}) == 2
    wav = Path(rows[0]["audio"])
    wav.write_bytes(wav.read_bytes() + b"x")
    with pytest.raises(ValueError, match="WAV changed"):
        study.panel()
