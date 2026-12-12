import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from batch import fingerprint
from supplement import compare
from try_profile import resolve, transcribe, verify_fallbacks


def test_tampered_profile():
    choice = dict(engine="v3", audio="raw", rule="guard")
    data = {"profiles": {"v3": dict(choice, id=fingerprint(choice)[:16])}}
    assert resolve("v3", data) == choice
    data["profiles"]["v3"]["audio"] = "peak6"
    with pytest.raises(ValueError):
        resolve("v3", data)


def test_reject_wrong_sample_rate(tmp_path, monkeypatch):
    import json
    import wave

    import try_profile

    monkeypatch.setattr(try_profile, "DOC", tmp_path)
    choice = dict(engine="v3", audio="raw", rule="off")
    (tmp_path / "profiles.json").write_text(
        json.dumps({"profiles": {"v3": dict(choice, id=fingerprint(choice)[:16])}})
    )
    path = tmp_path / "example.wav"
    with wave.open(str(path), "wb") as wav:
        wav.setparams((1, 2, 8000, 0, "NONE", "not compressed"))
        wav.writeframes(bytes(16000))
    with pytest.raises(ValueError, match="16000"):
        transcribe(path, "v3")


@pytest.mark.parametrize(
    "before,after,reason",
    [
        ("Add --force", "Add", "CODE_CHANGED"),
        ("Use /tmp", "Use tmp", "CODE_CHANGED"),
        ("Set fifteen", "Set fifty", "QUANTITY_CHANGED"),
        ("Allow this", "Do not allow this", "NEGATION_CHANGED"),
    ],
)
def test_supplement(before, after, reason):
    rows = [dict(reference=before, slice="C")]
    result = compare(rows, [(before, 1)], [(after, 1)], "off")
    assert result["added"][reason] == 1
    assert result["lines_with_added_categories"] == 1


def test_fallback_exception_even_if_status_ok():
    verify_fallbacks([{}, {"engine_meta": {"fallback_failures": 0}}])
    with pytest.raises(ValueError, match="fallback failed"):
        verify_fallbacks([{"status": "ok", "engine_meta": {"fallback_failures": 1}}])


def test_level_preserves_source_and_refuses_mutation(tmp_path):
    import wave

    import numpy as np
    from level import DB, attenuate

    src, dst = tmp_path / "src.wav", tmp_path / "dst.wav"
    with wave.open(str(src), "wb") as wav:
        wav.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        wav.writeframes(np.array([-12345, 0, 5432], dtype="<i2").tobytes())
    original = src.read_bytes()
    assert attenuate(src, dst) == attenuate(src, dst)
    assert src.read_bytes() == original
    with wave.open(str(dst)) as wav:
        data = np.frombuffer(wav.readframes(wav.getnframes()), "<i2")
    assert len(data) == 3 and min(data) == -round(32768 * 10 ** (DB / 20))
    dst.write_bytes(original)
    with pytest.raises(ValueError, match="Changed stress signal"):
        attenuate(src, dst)
