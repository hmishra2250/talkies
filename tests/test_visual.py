"""Visual packets use chosen files and never become an automatic sharing channel."""

import base64
import json
from types import SimpleNamespace

import pytest

from talkies import cli, ocr, visual

PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+cGZkAAAAASUVORK5CYII="
)


@pytest.fixture
def args(tmp_path):
    image = tmp_path / "source.png"
    image.write_bytes(PNG)
    return cli.build_parser().parse_args(
        [
            "visual",
            "--image",
            str(image),
            "--output",
            str(tmp_path / "packet.html"),
            "--instruction",
            "<script>alert(1)</script>",
            "--mark",
            "0,0,1,1",
        ]
    )


def test_packet_is_local_escaped_annotated_and_does_not_overwrite(args):
    assert visual.run(args) == 0
    body = args.output.read_text()
    assert "data:image/png;base64," in body and '<rect x="0.0"' in body
    assert "<script>alert" not in body and "&lt;script&gt;" in body
    assert "default-src 'none'" in body
    assert args.output.stat().st_mode & 0o777 == 0o600
    assert visual.run(args) == 1
    assert args.output.read_text() == body
    assert len(list(args.output.parent.iterdir())) == 2


def test_saved_dictation_and_time_referenced_meeting_leave_history_untouched(args):
    args.dictation, args.meeting, args.at = 1, 2, 15
    rows = {
        1: {"mode": "dictation", "status": "saved", "text": "Make this button red."},
        2: {
            "mode": "meeting",
            "status": "saved",
            "metadata_json": json.dumps(
                {
                    "segments": [
                        {"start": 0, "end": 10, "text": "Before."},
                        {"start": 16, "end": 20, "text": "Budget is $42."},
                        {"start": 60, "end": 63, "text": "Unrelated later words."},
                    ]
                }
            ),
        },
    }
    assert visual.run(args, SimpleNamespace(get=rows.get)) == 0
    body = args.output.read_text()
    assert "Make this button red." in body and "Budget is $42." in body
    assert "Before." not in body and "Unrelated later words." not in body
    assert "Meeting 2, 15 seconds" in body
    assert rows[1] == {"mode": "dictation", "status": "saved", "text": "Make this button red."}


@pytest.mark.parametrize("value", ["nan,0,1,1", "0,0,0,1", "0,0,2,2", "1,2", "<script>"])
def test_unsafe_marks_are_rejected_before_output(args, value):
    args.mark = [value]
    assert visual.run(args) == 1
    assert not args.output.exists()


def test_invalid_and_oversized_images_are_rejected(args, monkeypatch):
    args.image.write_text('<svg onload="evil()"/>')
    assert visual.run(args) == 1 and not args.output.exists()
    args.image.write_bytes(PNG)
    monkeypatch.setattr(visual, "MAX_IMAGE", 10)
    assert visual.run(args) == 1 and not args.output.exists()


def test_local_ocr_is_only_requested_explicitly(args, monkeypatch):
    reads = []
    monkeypatch.setattr(visual, "IS_MACOS", True)
    monkeypatch.setattr(ocr, "read_file", lambda path: reads.append(path) or ["Revenue 42"])
    assert visual.run(args) == 0 and reads == []
    args.output.unlink()
    args.ocr = True
    assert visual.run(args) == 0 and reads == [args.image]
    assert "Revenue 42" in args.output.read_text()


def test_capture_cancel_never_creates_packet(args, monkeypatch):
    args.capture = True
    monkeypatch.setattr(visual, "IS_MACOS", True)
    calls = []

    def cancel(command, **kwargs):
        calls.append(command)
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(visual.subprocess, "run", cancel)
    assert visual.run(args) == 1 and not args.output.exists()
    assert calls[0][:4] == ["/usr/sbin/screencapture", "-i", "-t", "png"]


def test_visual_cli_does_not_start_talkies(args, monkeypatch):
    def unexpected(*_args, **_kwargs):
        pytest.fail("A local packet must not start a recorder or change setup")

    monkeypatch.setattr(cli, "_first_run", unexpected)
    monkeypatch.setattr(cli, "_start_daemon", unexpected)
    assert cli.main(["visual", "--image", str(args.image), "--output", str(args.output)]) == 0


def test_ocr_file_uses_explicit_path_without_capture(tmp_path, monkeypatch):
    monkeypatch.setattr(ocr, "IS_MACOS", True)
    monkeypatch.setattr(ocr, "available", lambda: tmp_path / "ocr")
    calls = []

    def read(command, **kwargs):
        calls.append(command)
        return SimpleNamespace(returncode=0, stdout='["Slide 8", "42"]')

    monkeypatch.setattr(ocr.subprocess, "run", read)
    assert ocr.read_file(tmp_path / "chosen.png") == ["Slide 8", "42"]
    assert calls == [[str(tmp_path / "ocr"), "--file", str(tmp_path / "chosen.png")]]


@pytest.mark.parametrize("at", [float("nan"), float("inf"), -1])
def test_bad_meeting_times_never_create_packets(args, at):
    args.meeting, args.at = 4, at
    row = {"mode": "meeting", "status": "saved", "metadata_json": "{}"}
    assert visual.run(args, SimpleNamespace(get=lambda _key: row)) == 1
    assert not args.output.exists()


def test_destination_symlink_is_never_followed(args, tmp_path):
    target = tmp_path / "original.txt"
    target.write_text("Keep this")
    args.output.symlink_to(target)
    assert visual.run(args) == 1
    assert target.read_text() == "Keep this"


def test_a_meeting_passage_includes_the_line_crossing_its_start():
    row = {
        "mode": "meeting",
        "text": "Budget is 42.",
        "metadata_json": json.dumps(
            {
                "segments": [
                    {"start": 10, "end": 20, "text": "Budget is 42."},
                ]
            }
        ),
    }
    assert visual.meeting_passage(row, 15) == "Budget is 42."
    with pytest.raises(ValueError, match="No timed lines"):
        visual.meeting_passage(row, 80)


def test_edited_text_is_never_paired_with_stale_timed_lines():
    row = {
        "mode": "meeting",
        "text": "Budget is 52.",
        "edited_at": "2026-12-26",
        "metadata_json": json.dumps(
            {
                "segments": [
                    {"start": 10, "end": 20, "text": "Budget is 42."},
                ]
            }
        ),
    }
    with pytest.raises(ValueError, match="matching timed lines"):
        visual.meeting_passage(row, 15)


@pytest.mark.parametrize("kind", ["dictation", "meeting"])
@pytest.mark.parametrize(
    "status,private", [("failed", False), ("cancelled", False), ("saved", True)]
)
def test_visual_does_not_export_unavailable_history(args, kind, status, private):
    setattr(args, kind, 1)
    row = {
        "mode": kind,
        "status": status,
        "text": "sensitive",
        "metadata_json": json.dumps(
            {"private": private, "segments": [{"start": 0, "end": 10, "text": "sensitive"}]}
        ),
    }
    assert visual.run(args, SimpleNamespace(get=lambda _id: row)) == 1
    assert not args.output.exists()


def test_reading_text_from_a_picture_is_said_to_need_a_mac(args, monkeypatch, capsys):
    monkeypatch.setattr(visual, "IS_MACOS", False)
    args.ocr = True
    assert visual.run(args) == 1 and not args.output.exists()
    assert capsys.readouterr().err == (
        "talkies: Talkies reads the text in a picture on a Mac only. Leave out --ocr\n"
    )


def test_a_packet_that_cannot_be_written_is_said_in_words(args, tmp_path, capsys):
    args.output.write_text("mine")
    assert visual.run(args) == 1
    args.output = tmp_path / "nowhere" / "packet.html"
    assert visual.run(args) == 1
    args.image = tmp_path / "gone.png"
    assert visual.run(args) == 1
    assert capsys.readouterr().err.splitlines() == [
        f"talkies: There is already something at {tmp_path / 'packet.html'}. Choose a new name",
        f"talkies: There is no folder at {tmp_path / 'nowhere'}",
        f"talkies: {tmp_path / 'gone.png'} isn’t there",
    ]
