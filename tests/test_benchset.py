import wave
from pathlib import Path

from talkies import benchset
from talkies.benchset import Bucket
from talkies.store import TranscriptStore

BUCKETS = (Bucket("short", 0, 10, 2), Bucket("long", 10, 60, 2))


def _wav(path: Path, seconds: float, tone: int) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(16000)
        audio.writeframes(bytes([tone % 256, 0]) * int(16000 * seconds))
    return path


def _store(tmp_path: Path) -> TranscriptStore:
    store = TranscriptStore(tmp_path / "history.sqlite3")
    rows = [
        (2, "move ZPM-357 to review"),
        (3, "short note"),
        (4, "another short one"),
        (20, "ticket 412 needs QA"),
        (25, "a longer dictation"),
        (30, "and one more long clip"),
    ]
    for index, (seconds, text) in enumerate(rows):
        store.save(
            mode="dictation",
            text=text,
            audio_path=_wav(tmp_path / "rec" / f"{index}.wav", seconds, index + 1),
            note_path=None,
            metadata={"model": "small.en"},
            duration_seconds=seconds,
        )
    store.save(
        mode="dictation", text="", audio_path=_wav(tmp_path / "rec" / "x.wav", 3, 99),
        note_path=None, metadata={}, status="failed", duration_seconds=3,
    )
    return store


def test_build_is_deterministic_hashes_audio_and_survives_source_deletion(tmp_path: Path) -> None:
    store = _store(tmp_path)
    first = benchset.build_set(store, buckets=BUCKETS, root=tmp_path / "sets")
    again = benchset.build_set(store, buckets=BUCKETS, root=tmp_path / "sets")
    assert first == again
    manifest = benchset.load_manifest(first)
    assert len(manifest["clips"]) == 4
    assert all(clip["source"]["transcript_id"] != 7 for clip in manifest["clips"])
    assert {clip["bucket"] for clip in manifest["clips"]} == {"short", "long"}
    assert all(clip["reference"]["source"] == "none" for clip in manifest["clips"])
    for clip in manifest["clips"]:
        Path(clip["source"]["original_path"]).unlink()
    assert benchset.verify_set(first) == []


def test_verify_detects_changed_audio(tmp_path: Path) -> None:
    directory = benchset.build_set(_store(tmp_path), buckets=BUCKETS, root=tmp_path / "sets")
    clip = benchset.load_manifest(directory)["clips"][0]
    (directory / clip["file"]).write_bytes(b"tampered")
    assert any("hash changed" in problem for problem in benchset.verify_set(directory))


def test_refresh_promotes_history_corrections_and_rebuild_keeps_references(
    tmp_path: Path,
) -> None:
    store = _store(tmp_path)
    directory = benchset.build_set(store, buckets=BUCKETS, root=tmp_path / "sets")
    manifest = benchset.load_manifest(directory)
    first = manifest["clips"][0]
    benchset.set_reference(first, text="draft", source="model:large-v3", revision="r@1")
    benchset.write_manifest(directory, manifest)
    store.update_text(first["source"]["transcript_id"], "Human corrected text")

    assert benchset.refresh_from_history(directory, store) == 1
    assert benchset.refresh_from_history(directory, store) == 0
    reference = benchset.load_manifest(directory)["clips"][0]["reference"]
    assert reference["source"] == "human"
    assert reference["text"] == "Human corrected text"

    benchset.build_set(store, buckets=BUCKETS, root=tmp_path / "sets")
    kept = benchset.load_manifest(directory)["clips"][0]["reference"]
    assert kept["text"] == "Human corrected text"


def test_jargon_detection() -> None:
    assert benchset.has_jargon("move ZPM-357 to done")
    assert benchset.has_jargon("ticket 412")
    assert not benchset.has_jargon("nothing technical here")
