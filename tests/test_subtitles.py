import json
import struct
import wave
from pathlib import Path

import pytest

from talkies.subtitles import Cue, cues, render, to_srt, to_vtt, transcribe_file


def test_cues_keep_short_segments_and_split_long_ones() -> None:
    long = (
        "This is a long stretch of speech that goes on and on, with several clauses, and then "
        "another sentence follows here. And one more short one, to finish."
    )
    items = cues([(0.0, 4.0, "Hello there."), (5.0, 25.0, long)])
    assert items[0] == Cue(0.0, 4.0, "Hello there.")
    rest = items[1:]
    assert " ".join(cue.text for cue in rest) == long  # nothing lost or reordered
    assert all(len(cue.text) <= 84 and cue.end - cue.start <= 6.0 for cue in rest)
    assert all(len(cue.text.split()) > 1 for cue in rest)  # no lone words
    assert rest[0].start == 5.0 and rest[-1].end == 25.0
    assert all(a.end == b.start for a, b in zip(rest, rest[1:], strict=False))


def test_srt_and_vtt_timestamps() -> None:
    items = [Cue(0.0, 1.5, "One."), Cue(3661.25, 3662.0, "Two.")]
    assert to_srt(items) == (
        "1\n00:00:00,000 --> 00:00:01,500\nOne.\n\n2\n01:01:01,250 --> 01:01:02,000\nTwo.\n\n"
    )
    assert to_vtt(items).startswith("WEBVTT\n\n00:00:00.000 --> 00:00:01.500\nOne.\n\n")


def test_text_starts_a_paragraph_after_a_pause() -> None:
    segments = [(0.0, 1.0, "One."), (1.5, 2.0, "Two."), (5.0, 6.0, "Three.")]
    assert render(segments, "txt") == "One. Two.\n\nThree.\n"
    assert json.loads(render(segments, "json"))[2] == {"start": 5.0, "end": 6.0, "text": "Three."}
    with pytest.raises(ValueError):
        render(segments, "docx")


def _wav(path: Path, seconds: float) -> None:
    with wave.open(str(path), "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(16000)
        out.writeframes(struct.pack("<h", 0) * int(16000 * seconds))


class FakeTranscriber:
    def __init__(self) -> None:
        self.seconds = 0.0

    def transcribe_samples(self, samples):
        self.seconds = len(samples) / 16000
        return [(0.0, 1.0, " um, hello "), (1.0, 2.0, "  ")]


def test_transcribe_file_decodes_and_cleans(tmp_path: Path) -> None:
    path = tmp_path / "talk.wav"
    _wav(path, 2.0)
    fake = FakeTranscriber()
    segments = transcribe_file(path, fake, lambda text: text.replace("um,", "").strip())
    assert abs(fake.seconds - 2.0) < 0.01
    assert segments == [(0.0, 1.0, "hello")]  # the empty one is dropped


def test_cli_writes_subtitles_with_the_local_model(tmp_path: Path, monkeypatch, capsys) -> None:
    from talkies import cli, transcriber

    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))  # defaults, not the user's
    first, second = tmp_path / "a.wav", tmp_path / "b.wav"
    _wav(first, 1.0)
    _wav(second, 1.0)
    monkeypatch.setattr(transcriber, "make_transcriber", lambda *_a, **_k: FakeTranscriber())
    assert cli.main(["transcribe", str(first), "-o", str(tmp_path / "a.srt")]) == 0
    assert (tmp_path / "a.srt").read_text().startswith("1\n00:00:00,000 --> 00:00:01,000\nHello")
    assert cli.main(["transcribe", str(first), str(second), "-f", "vtt"]) == 0
    assert (tmp_path / "b.vtt").read_text().startswith("WEBVTT")
    assert cli.main(["transcribe", str(first)]) == 0
    assert capsys.readouterr().out == "Hello\n"  # um removed, as configured
    assert cli.main(["transcribe", str(tmp_path / "missing.wav")]) == 1


def test_cli_never_writes_over_an_input_or_one_output_twice(tmp_path: Path, monkeypatch) -> None:
    from talkies import cli, transcriber

    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setattr(transcriber, "make_transcriber", lambda *_a, **_k: FakeTranscriber())
    source = tmp_path / "interview.wav"
    _wav(source, 1.0)
    audio = source.read_bytes()
    assert cli.main(["transcribe", str(source), "-o", str(source)]) == 2
    assert source.read_bytes() == audio  # the recording is untouched
    # Two recordings with one name would both be written to interview.txt.
    other = tmp_path / "interview.mp3"
    other.write_bytes(audio)
    assert cli.main(["transcribe", str(source), str(other)]) == 2
    assert not (tmp_path / "interview.txt").exists()
    # A transcript named like its input (notes.txt in, txt out) would replace it.
    notes = tmp_path / "notes.txt"
    notes.write_bytes(audio)
    assert cli.main(["transcribe", str(notes), str(source), "-f", "txt"]) == 2
    assert notes.read_bytes() == audio
    assert cli.main(["transcribe", str(source), "-o", str(tmp_path / "out.txt")]) == 0


def test_a_file_that_is_there_is_left_unless_it_was_named(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    from talkies import cli

    heard: list[str] = []

    def hear(path, *_args):
        heard.append(path.name)
        return [(0.0, 1.0, "Hello")]

    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setattr("talkies.transcriber.make_transcriber", lambda *_a, **_k: None)
    monkeypatch.setattr("talkies.subtitles.transcribe_file", hear)
    monkeypatch.setattr(cli, "_first_run", lambda _command: None)
    sounds = [tmp_path / name for name in ("interview.wav", "call.wav")]
    for sound in sounds:
        sound.write_bytes(b"x")
    notes = tmp_path / "interview.txt"
    notes.write_text("typed for an hour")
    names = [str(sound) for sound in sounds]
    assert cli.main(["transcribe", *names]) == 1
    assert notes.read_text() == "typed for an hour" and heard == ["call.wav"]
    assert (tmp_path / "call.txt").read_text() == "Hello\n"
    error = capsys.readouterr().err
    assert f"talkies: {notes} is there already, so interview.wav was left out" in error
    assert "--replace" in error
    assert cli.main(["transcribe", *names, "--replace"]) == 0
    assert notes.read_text() == "Hello\n"
    notes.write_text("old")
    assert cli.main(["transcribe", names[0], "-o", str(notes)]) == 0  # a file they named
    assert notes.read_text() == "Hello\n"


@pytest.mark.parametrize("speakers", [False, True])
@pytest.mark.parametrize("written", [False, True])
def test_cli_written_files_format_code_and_numbers_without_spoken_commands(
    tmp_path: Path, monkeypatch, capsys, speakers, written
) -> None:
    from talkies import cli, diarize, transcriber

    said = "um, open src slash index dot ts. Use port eighty eighty. New paragraph is just speech."

    class Recognizer:
        def transcribe_samples(self, _samples):
            return [(0.0, 6.0, said)]

        def transcribe_words(self, _samples):
            return [(0.0, 6.0, said, [n * 6 / len(said.split()) for n in range(len(said.split()))])]

    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setattr(transcriber, "make_transcriber", lambda *_a, **_k: Recognizer())
    monkeypatch.setattr(diarize, "available", lambda *_a, **_k: True)
    monkeypatch.setattr(
        diarize,
        "run",
        lambda *_a, **_k: {"turns": [[0.0, 6.0, 7]], "voices": {"7": {}}},
    )
    source = tmp_path / "dictation.wav"
    _wav(source, 6.0)
    args = ["transcribe", str(source), "--format", "json"]
    if speakers:
        args.append("--speakers")
    if written:
        args.append("--written")
    assert cli.main(args) == 0
    lines = json.loads(capsys.readouterr().out)
    assert len(lines) == 1
    assert lines[0]["text"] == (
        "Open src/index.ts. Use port 8080. New paragraph is just speech."
        if written
        else "Open src slash index dot ts. Use port eighty eighty. New paragraph is just speech."
    )
    assert (lines[0]["start"], lines[0]["end"]) == (0.0, 6.0)
    assert ("speaker" in lines[0]) == speakers
