"""Optional speaker attribution for the file CLI, using the meeting models offline."""

from __future__ import annotations

import json
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

from . import decode, diarize, exports
from .live import speaker_label


def transcribe(
    path: Path, engine: Any, clean: Callable[[str], str], *, method: str
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    if not diarize.available(method):
        raise ValueError(
            "Speaker separation needs local models and sherpa-onnx. "
            "Run talkies download-model voices, or run talkies doctor to check the runtime."
        )
    with tempfile.TemporaryDirectory(prefix="talkies-file-speakers-") as folder:
        sound = Path(folder) / "sound.wav"
        decode.to_wav(path, sound, max_seconds=6 * 3600)
        samples = diarize.read_channel(sound, 0, pad=False)
        hear = getattr(engine, "transcribe_words", None) or engine.transcribe_samples
        segments = []
        for heard in hear(samples):
            start, end, text = heard[:3]
            if not str(text).strip():
                continue
            line = {
                "start": float(start),
                "end": float(end),
                "text": str(text),
                "speaker": "them",
            }
            if len(heard) > 3 and heard[3]:
                line["words"] = list(heard[3])
            segments.append(line)
        if not segments:
            return [], {}
        result = diarize.run(sound, channel=0, offline=True, method=method)
        lines, voices = diarize.label(segments, result)
    # Names are local to this file, never guesses of real identities. Do not export voiceprints.
    voices = {key: {"name": f"Speaker {key.rsplit('-', 1)[-1]}"} for key in voices}
    out = []
    for line in lines:
        text = clean(line["text"])
        if not text:
            continue
        voice = line.get("voice")
        if not voice:
            voice = "unknown"
            voices[voice] = {"name": "Unknown"}
        out.append({**{key: line[key] for key in ("start", "end")}, "text": text, "voice": voice})
    return out, voices


def render(lines: list[dict[str, Any]], voices: dict[str, Any], fmt: str) -> str:
    if fmt == "json":
        return (
            json.dumps(
                [{**line, "speaker": speaker_label(line, voices)} for line in lines],
                ensure_ascii=False,
                indent=2,
            )
            + "\n"
        )
    if not lines:
        from .subtitles import render as render_plain

        return render_plain([], fmt)
    row = {
        "text": " ".join(line["text"] for line in lines),
        "metadata_json": json.dumps({"voices": voices}),
    }
    return exports.export(row, fmt, lines=lines)
