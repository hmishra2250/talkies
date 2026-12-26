"""The file CLI adds local speaker attribution only when explicitly requested."""

import json
import wave
from pathlib import Path
from unittest.mock import create_autospec

import pytest

from talkies import cli, diarize, transcriber


def wav(path: Path) -> None:
    with wave.open(str(path), "wb") as sound:
        sound.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        sound.writeframes(b"\0\0" * 96000)


class Recognizer:
    def transcribe_samples(self, samples):
        return [(0.0, 6.0, "Hello there everyone we meet today. Good morning to each of you.")]

    def transcribe_words(self, samples):
        return [
            (
                0.0,
                6.0,
                "Hello there everyone we meet today. Good morning to each of you.",
                [n / 2 for n in range(12)],
            )
        ]


@pytest.fixture
def local(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setattr(transcriber, "make_transcriber", lambda *_a, **_k: Recognizer())
    monkeypatch.setattr(diarize, "available", lambda *_a, **_k: True)
    calls = []

    def separate(path, channel, **options):
        calls.append((path, channel, options))
        assert path.exists()
        return {"turns": [[0.0, 3.0, 7], [3.0, 6.0, 3]], "voices": {"7": {}, "3": {}}}

    monkeypatch.setattr(diarize, "run", create_autospec(diarize.run, side_effect=separate))
    source = tmp_path / "meeting.wav"
    wav(source)
    return source, calls


@pytest.mark.parametrize("fmt", ["txt", "srt", "vtt", "json"])
def test_cli_speakers_split_real_word_boundaries_and_export(local, capsys, fmt):
    source, calls = local
    assert cli.main(["transcribe", str(source), "--speakers", "--format", fmt]) == 0
    result = capsys.readouterr().out
    if fmt == "json":
        lines = json.loads(result)
        assert [(line["start"], line["end"], line["speaker"], line["text"]) for line in lines] == [
            (0.0, 3.0, "Speaker 1", "Hello there everyone we meet today."),
            (3.0, 6.0, "Speaker 2", "Good morning to each of you."),
        ]
        assert [line["voice"] for line in lines] == ["them-1", "them-2"]
        assert all("embedding" not in line and "words" not in line for line in lines)
    else:
        assert "Speaker 1" in result and "Speaker 2" in result
        assert (
            "Hello there everyone we meet today." in result
            and "Good morning to each of you." in result
        )
        if fmt == "vtt":
            assert result.startswith("WEBVTT")
        if fmt == "srt":
            assert "00:00:03,000 --> 00:00:06,000" in result
    assert len(calls) == 1 and calls[0][1:] == (0, {"offline": True, "method": "auto"})
    assert not calls[0][0].exists()


def test_default_json_has_no_speaker_fields_and_never_separates(local, capsys):
    source, calls = local
    assert cli.main(["transcribe", str(source), "--format", "json"]) == 0
    assert json.loads(capsys.readouterr().out) == [
        {
            "start": 0.0,
            "end": 6.0,
            "text": "Hello there everyone we meet today. Good morning to each of you.",
        }
    ]
    assert calls == []


def test_missing_models_says_how_to_download_and_preserves_existing_output(
    local, monkeypatch, capsys
):
    source, calls = local
    monkeypatch.setattr(diarize, "available", lambda *_a, **_k: False)
    target = source.with_suffix(".txt")
    target.write_text("Keep this transcript")
    assert cli.main(["transcribe", str(source), "--speakers", "-o", str(target)]) == 1
    assert "talkies download-model voices" in capsys.readouterr().err
    assert target.read_text() == "Keep this transcript"
    assert calls == []


def test_failure_does_not_report_unlabeled_output_as_success(local, monkeypatch, capsys):
    source, _calls = local
    monkeypatch.setattr(
        diarize, "run", lambda *_a, **_k: (_ for _ in ()).throw(RuntimeError("broken model"))
    )
    target = source.with_suffix(".srt")
    assert cli.main(["transcribe", str(source), "--speakers", "-o", str(target)]) == 1
    assert "broken model" in capsys.readouterr().err
    assert not target.exists()


def test_engine_without_word_times_keeps_real_segment_boundaries(local, monkeypatch, capsys):
    source, _calls = local
    engine = Recognizer()
    engine.transcribe_words = None
    monkeypatch.setattr(transcriber, "make_transcriber", lambda *_a, **_k: engine)
    assert cli.main(["transcribe", str(source), "--speakers", "-f", "json"]) == 0
    lines = json.loads(capsys.readouterr().out)
    assert (
        len(lines) == 1
        and lines[0]["text"] == "Hello there everyone we meet today. Good morning to each of you."
    )
    assert lines[0]["speaker"] == "Unknown"  # equal overlapping evidence is left unattributed


def test_empty_transcription_has_valid_json_and_does_not_run_separation(local, monkeypatch, capsys):
    source, calls = local
    engine = Recognizer()
    engine.transcribe_words = lambda _samples: []
    monkeypatch.setattr(transcriber, "make_transcriber", lambda *_a, **_k: engine)
    assert cli.main(["transcribe", str(source), "--speakers", "-f", "json"]) == 0
    assert json.loads(capsys.readouterr().out) == []
    assert calls == []


def test_failure_cleans_the_temporary_decoded_file(local, monkeypatch):
    source, _calls = local
    decoded = []

    def broken(path, *_args, **_options):
        decoded.append(path)
        assert path.exists()
        raise RuntimeError("failed speaker model")

    monkeypatch.setattr(diarize, "run", broken)
    assert cli.main(["transcribe", str(source), "--speakers"]) == 1
    assert len(decoded) == 1 and not decoded[0].exists()


def test_file_speakers_uses_the_real_diarization_process_boundary(tmp_path, monkeypatch):
    from subprocess import CompletedProcess

    from talkies import decode, file_speakers

    source = tmp_path / "meeting.wav"
    wav(source)
    monkeypatch.setattr(diarize, "available", lambda _method: True)
    monkeypatch.setattr(
        decode, "to_wav", lambda source, target, **_options: target.write_bytes(source.read_bytes())
    )
    calls = []

    def complete(command, **options):
        calls.append((command, options))
        return CompletedProcess(
            command,
            0,
            json.dumps({"turns": [[0.0, 3.0, 7], [3.0, 6.0, 3]], "voices": {"7": {}, "3": {}}}),
            "",
        )

    monkeypatch.setattr(diarize.subprocess, "run", complete)
    lines, voices = file_speakers.transcribe(source, Recognizer(), str.strip, method="auto")
    assert len(lines) == 2 and len(voices) == 2
    assert len(calls) == 1
    command, options = calls[0]
    assert command[command.index("--channel") + 1] == "0"
    assert command[command.index("--method") + 1] == "auto"
    assert "--download" not in command
    assert options["capture_output"] and options["timeout"] > 0
