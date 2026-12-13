import sys
import wave
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import listen_prepare as prep


def wav(path, value=10, n=8000):
    with wave.open(str(path), "wb") as audio:
        audio.setparams((1, 2, 16000, n, "NONE", ""))
        audio.writeframes(value.to_bytes(2, "little") * n)


def test_freeze_private_unique_eligible_only(tmp_path, capsys):
    root = tmp_path / "study"
    source = tmp_path / "one-dictation.wav"
    wav(source)
    wav(tmp_path / "two-dictation.wav")
    wav(tmp_path / "short-dictation.wav", n=7999)
    wav(tmp_path / "silent-dictation.wav", value=0)
    wav(tmp_path / "long-dictation.wav", n=960001)
    wav(tmp_path / "meeting.wav", value=1)
    (tmp_path / "broken-dictation.wav").write_bytes(b"bad")
    (tmp_path / "link-dictation.wav").symlink_to(source)
    prep.freeze(root, tmp_path)
    assert source.name not in capsys.readouterr().out
    (row,) = prep.load(root / "cases.jsonl")
    assert row["duration"] == 0.5 and row["level"] is None
    assert Path(row["audio"]).read_bytes() == source.read_bytes()
    assert (root.stat().st_mode & 0o077) == 0
    with pytest.raises(FileExistsError):
        prep.freeze(root, tmp_path)
    Path(row["audio"]).write_bytes(b"changed")
    with pytest.raises(ValueError, match="Changed audio"):
        prep.replay(root)
    (root / "cases.jsonl").write_bytes(b"")
    with pytest.raises(ValueError, match="manifest changed"):
        prep.replay(root)


def test_empty_and_partial_audio_do_not_create_a_study(tmp_path):
    root = tmp_path / "study"
    path = tmp_path / "partial-dictation.wav"
    wav(path)
    path.write_bytes(path.read_bytes()[:-2])
    with pytest.raises(ValueError, match="No eligible"):
        prep.freeze(root, tmp_path)
    assert not root.exists()
