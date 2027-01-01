"""Telling the voices in a meeting apart, on this machine.

A meeting is recorded in stereo: the microphone on the left, what the computer plays on the
right. The channel already says whether a line was the user's ("you") or the call's ("them");
this module tells the people on the call apart. It runs pyannote segmentation 3.0 and a
speaker-embedding model through sherpa-onnx, clusters the voices it hears, and gives each one
an average voiceprint, so a name given once can be recognised in later meetings. Where
Nemotron-3-Diarization is downloaded it finds who spoke when instead (see ``METHODS``), and the
same voiceprints split any speaker it ran together.

It runs in a short-lived process of its own (``python -m talkies.diarize``): sherpa-onnx ends
its whole process on some inputs (k2-fsa/sherpa-onnx#4288), and the models' memory goes back
when the process ends. The input is padded to whole analysis windows, which avoids that exit.
"""

from __future__ import annotations

import argparse
import bisect
import json
import logging
import math
import os
import subprocess
import sys
import time
import wave
from collections.abc import Callable
from dataclasses import dataclass
from importlib.util import find_spec
from pathlib import Path
from typing import Any

from . import outbound
from .platform import give_way, python_command

LOG = logging.getLogger(__name__)

SAMPLE_RATE = 16000
# Hugging Face mirrors of the sherpa-onnx models, pinned to a revision.
SEGMENTATION = (
    "csukuangfj/sherpa-onnx-pyannote-segmentation-3-0",
    "9403a6902bb58e3d5ae8c7e77c3422de279db2e0",
    "model.int8.onnx",
)
EMBEDDING = (
    "csukuangfj/speaker-embedding-models",
    "a8055d6daef723a6a4ecf4de233708575bf4994f",
    "3dspeaker_speech_campplus_sv_en_voxceleb_16k.onnx",
)
WINDOW_SECONDS = 10  # pyannote segmentation 3.0 looks at 10 s at a time
WINDOW_SHIFT = 0.1  # and moves on by a tenth of that
# Cosine distance at which two stretches count as different people (sherpa's "threshold").
# On two 4-person AMI meetings, 0.9 with CAM++ made 15.7% and 16.2% diarization errors; sherpa's
# default, 0.5, found 31 people where there were 4.
THRESHOLD = 0.9
# Voiceprints at least this alike are one person (see merge_similar). With 15 s or more of
# speech each, different people matched at up to 0.78 and halves of one person at 0.80-0.92:
# merging only above 0.85 leaves a rare split (named alike by the user) rather than joining two
# people into one.
MERGE_SIMILARITY = 0.85
# Clustering leaves small extra "voices": a few seconds of one person over another, a laugh, a
# cough. A voice heard for less than this is folded into the main voices, turn by turn, each
# turn to the voice it sounds most like. On six 4-person AMI meetings this found 4 people in 4
# of them (6-8 before, never fewer than 4) and cut the diarization error from 10.5% to 9.6%
# (mix-ups between people by a fifth); 45 s folded a quiet but real fourth person away.
FRAGMENT_SECONDS = 30.0
# A small voice unlike every main voice is someone who said little, not a fragment: kept.
FRAGMENT_KEEP_BELOW = 0.3
# Two people talking over each other can come out as a voice of its own, too long to be a
# fragment: its print then sounds like both. Different people's prints matched at 0.44 at most
# (a minute each or more); on six AMI meetings and four calls made from them, the one voice
# under two minutes matching two bigger voices at 0.55 or more was such a mixture (0.73 and
# 0.67, 48% one person and 40% another). Handing its turns back took that meeting from 9.33%
# to 8.27% diarization errors (the six: 9.06 -> 8.88%) and changed nothing else. A quiet real
# person matched two others at 0.50 and 0.40, as did a mixture in another meeting, so the
# rule stops well above that: a mixture left alone costs less than a person folded away.
MIXED_SECONDS = 120.0
MIXED_SIMILARITY = 0.55
REASSIGN_ROUNDS = 5
TURN_PRINT_MIN = 0.5  # seconds of a turn heard alone, at least, to say whose it is
CENTROID_MIN = 1.0  # and to count towards a voice's centre
MIN_SPEECH_ON = 0.3
MIN_SPEECH_OFF = 0.5
VOICEPRINT_SECONDS = 30.0  # the clearest speech averaged into a voice's print
VOICEPRINT_MIN_TURN = 1.0  # turns shorter than this are too short to say much
# The most audio given to the speaker-embedding model at once (see ``_embed``). Measured with
# CAM++ on AMI audio: one 120 s turn took 580 MB above the loaded model whole, 63 MB in 10 s
# pieces, as much as an 8 s turn.
EMBED_SECONDS = 10.0
TIMEOUT_SECONDS = 1800
CHILD_LOG = "talkies.diarize"  # how the separating process marks its warnings on stderr
# Both channels of a meeting (the call, then the room on the microphone) are told apart in one
# process, one after the other, the models loaded once. Two processes at once, one a channel,
# each loaded both models (about 0.6 GB apiece) and fought over the cores: on a 20-core Linux
# laptop, hot and in a call, a 16-minute meeting took 159 s that way.
#
# ONNX Runtime gets a quarter of the logical CPUs, 2 at least and 6 at most: on Apple silicon
# Nemotron runs on the matrix unit and 4 threads gained nothing over 2 (0.012 vs 0.013 of real
# time); on that Linux laptop 8 threads were 4x faster than 2 (the CPU was throttling, so
# only roughly). numpy's own thread pool is held to one thread: its OpenBLAS starts a thread
# per CPU (28 there) for the small mel product and made the front end 6x slower. The process
# runs at a lower priority (``NICENESS``), so the call and the live transcript always come first.
NICENESS = 10
THREAD_POOLS = (
    "OPENBLAS_NUM_THREADS",
    "OMP_NUM_THREADS",
    "MKL_NUM_THREADS",
    "VECLIB_MAXIMUM_THREADS",
)


def separation_threads() -> int:
    """Threads ONNX Runtime and the voiceprint model use while telling voices apart."""

    return max(2, min(6, (os.cpu_count() or 2) // 4))


def child_environment() -> dict[str, str]:
    """The environment for a separating process: numpy's thread pools held to one thread."""

    return {**os.environ, **dict.fromkeys(THREAD_POOLS, "1")}


# Remembering voices across meetings. Measured on two AMI series (the same four people in three
# meetings each, one series all women): with a minute of speech or more on both sides, the
# same person matched across meetings at 0.81-0.95 and different people at 0.44 at most; with
# 10-30 s the two overlapped (short voices are often a mix of people). So a voice is learned
# from 30 s of speech, named by itself only with a minute and a match of 0.7, and offered as a
# suggestion between 0.55 and 0.7. Named that way, 16 of 16 voices in the later meetings got
# the right name and none a wrong one.
LEARN_SECONDS = 30.0
RECOGNISE_SECONDS = 60.0
RECOGNISE_SIMILARITY = 0.7
SUGGEST_SIMILARITY = 0.55
RECOGNISE_MARGIN = 0.05  # a conservative ambiguity guard; still needs broader calibration
PROFILE_WEIGHT_CAP = 300.0  # one long meeting doesn't outweigh several shorter ones
# People in the room, on the user's microphone. The user's voice comes from their dictations
# (up to a minute); the microphone's voice that matches it is the user, and another voice heard
# for 20 s of the user's lines, not like the user, is someone in the room. Measured on AMI
# (two people's headsets mixed as the microphone, the other two as the call; the user's print
# from a different meeting): 95.8-99.8% of the user's words stayed "You" and 92-99.7% of the
# other person's went to them, in 5 of 5 pairs. With the user alone, no one was found in the
# room in 8 of 8. Guessing the user as the voice heard most picked the other person in 2 of 5,
# so without a print of the user's voice the microphone isn't split at all.
YOU_SIMILARITY = 0.5
ROOM_MIN_SECONDS = 20.0
ENROLL_SECONDS = 60.0
ENROLL_MIN_SECONDS = 1.5

# How voices are told apart: "nemotron" (Nemotron-3-Diarization finds who spoke when, the
# voiceprints above split any speaker it ran together), "classic" (pyannote segmentation and
# clustering through sherpa-onnx, as before), or "auto": Nemotron once it is downloaded.
METHODS = ("auto", "nemotron", "classic")
# Nemotron reports, every 10 ms, how likely each of up to 8 speakers is to be talking. Turning
# that into turns was tuned on two AMI series (ES2004, IS1009), each series' setting picked on
# the other one: on ES the best was threshold 0.3, pad 0.1 s; on IS, 0.6 and 0.05 s; both
# bridged gaps under 1 s. One setting has to serve every meeting: of the 186 tried, only four
# came within 0.3 of the best on both series, all at threshold 0.5, halfway between the two;
# this is the best of them (5.39% errors vs 5.25 on ES, 7.18 vs 6.89 on IS), with the wider
# pad, the same bridge, and the shortest turn the classic way keeps. Bridging matters most:
# without it each pause inside a sentence ends a turn, and errors more than double.
NEMOTRON_FRAME = 0.01  # seconds per row of Nemotron's output
SPEECH_THRESHOLD = 0.5
SPEECH_PAD = 0.1  # seconds added to each side of what Nemotron hears
SPEECH_BRIDGE = 1.0  # a speaker's pauses shorter than this stay inside one turn
SPEECH_SHORTEST = MIN_SPEECH_ON
# Nemotron sometimes hears two quiet people as one speaker (two of four in AMI IS1009a). Each
# of its speakers is cut in two by clustering their turn prints; the halves become two voices
# when both were heard for half a minute (the bar for a voice of its own, as FRAGMENT_SECONDS)
# and their voiceprints match below 0.55. On six AMI meetings the two people run together
# matched at 0.49 (75 s and 72 s) and one person's two halves at 0.59 or more whenever both had
# 30 s: 0.55 sits between them, and is MIXED_SIMILARITY's line too. Every setting tried, 0.5 to
# 0.85 and 15 or 30 s, beat the classic way on all six; 0.6 and above split one person in
# IS1009b (2.84 -> 3.84% errors). Speakers are never merged: Nemotron joining two people is the
# mistake it makes, splitting one person in two is not, and re-clustering every turn joined two
# people in IS1009 (21-25% errors).
SPLIT_SECONDS = 30.0
SPLIT_SIMILARITY = 0.55
SPLIT_MIN_TURNS = 4  # turns with a print, at least, to cut a speaker in two
# Most of what Nemotron misses it scores under 0.1, far below its threshold. The Silero voice
# detector that ships with faster-whisper hears some of it. It listens only in the gaps between
# turns, with a second of the audio on each side for context. A stretch it hears within 0.3 s
# of a turn (counted on the 10 ms grid of turns) gets that turn's voice, and becomes part of
# the turn when they touch. Stretches further from every turn, or shorter than a turn may be,
# are left out: on the meetings this was tuned on, giving them to the voice they sound like
# made no difference. On four AMI meetings used for no choice (EN2002a-d) it cut missed speech
# from 9.96% to 8.87% and diarization error from 12.32% to 11.59%.
FILL_SILENCES = True
FILL_THRESHOLD = 0.3
FILL_CONTEXT = 1.0  # seconds of audio either side of a gap that Silero hears with it
FILL_LONGEST = 60.0  # seconds Silero hears at once, at most: its memory grows with the length
FILL_NEXT_TO = 0.3  # a stretch this close to a turn is that turn's voice


@dataclass(frozen=True, slots=True)
class Turn:
    start: float
    end: float
    voice: int  # 1, 2, 3 ... in order of first speaking


def runtime_installed() -> bool:
    return find_spec("sherpa_onnx") is not None


def _hub_file(repo: str, revision: str, name: str, *, offline: bool) -> Path:
    from huggingface_hub import hf_hub_download

    with outbound.download("the model that tells voices apart", offline=offline):
        return Path(hf_hub_download(repo, name, revision=revision, local_files_only=offline))


def segmentation_file(*, offline: bool = True) -> Path:
    """pyannote segmentation, which only the classic way uses."""

    return _hub_file(*SEGMENTATION, offline=offline)


def embedding_file(*, offline: bool = True, embedding: str = "") -> Path:
    """The speaker-embedding model (CAM++), which both ways use for voiceprints."""

    return _hub_file(EMBEDDING[0], EMBEDDING[1], embedding or EMBEDDING[2], offline=offline)


def model_files(*, offline: bool = True, embedding: str = "") -> tuple[Path, Path]:
    """The segmentation and embedding models, downloading them first unless ``offline``."""

    return (
        segmentation_file(offline=offline),
        embedding_file(offline=offline, embedding=embedding),
    )


def available(method: str = "auto") -> bool:
    """Installed and downloaded, so voices can be told apart without the network.

    What that takes depends on the way ``method`` picks (see ``uses_nemotron``): the
    embedding model always, the segmentation model only for the classic way.
    """

    if not runtime_installed():
        return False
    try:
        embedding_file()
        if not uses_nemotron(method):
            segmentation_file()
    except Exception:
        return False
    return True


def read_channel(path: Path, channel: int, *, pad: bool = True) -> Any:
    """One channel of a 16-bit WAV as float32 samples at 16 kHz, padded (see ``padded``).

    Read a minute at a time into one buffer: an hour-long meeting is 230 MB as float32, and
    holding the stereo file and copies of it beside that doubled the peak.
    """

    import numpy as np

    with wave.open(str(path), "rb") as source:
        channels, rate = source.getnchannels(), source.getframerate()
        if source.getsampwidth() != 2:
            raise ValueError("Only 16-bit recordings are supported")
        frames = source.getnframes()
        resample = rate != SAMPLE_RATE
        out = np.zeros(frames if resample or not pad else padded_length(frames), np.float32)
        done, block = 0, rate * 60
        while done < frames:
            data = np.frombuffer(source.readframes(block), dtype="<i2")
            if not len(data):
                break
            part = data.reshape(-1, channels)[:, min(channel, channels - 1)]
            out[done : done + len(part)] = part
            done += len(part)
    out /= 32768.0
    if resample and done:
        times = np.arange(0, done / rate, 1 / SAMPLE_RATE)
        out = np.interp(times, np.arange(done) / rate, out[:done]).astype(np.float32)
        return padded(out) if pad else out
    return out


def padded_length(length: int) -> int:
    window = WINDOW_SECONDS * SAMPLE_RATE
    shift = int(WINDOW_SHIFT * window)
    length = max(length, window)
    return window + -(-(length - window) // shift) * shift


def padded(samples: Any) -> Any:
    """Zeros added to the end so the analysis windows cover the audio exactly.

    sherpa-onnx pads a short last window itself, and when the segmentation model hears a voice
    only in that padding it ends the process (k2-fsa/sherpa-onnx#4288). Padding here makes the
    zeros part of the audio, so that voice gets real (silent) samples and is dropped instead.
    """

    import numpy as np

    length = padded_length(len(samples))
    if length == len(samples):
        return samples
    return np.concatenate([samples, np.zeros(length - len(samples), dtype=np.float32)])


def _numbered(raw: list[tuple[float, float, int]]) -> list[Turn]:
    """Voices numbered 1, 2, 3 in the order they first speak.

    Sorted by start alone, and stably: turns whose starts round alike keep their order, so
    anything kept per turn (its voiceprint) still lines up after renumbering again.
    """

    order: dict[int, int] = {}
    turns = []
    for start, end, speaker in sorted(raw, key=lambda turn: turn[0]):
        order.setdefault(speaker, len(order) + 1)
        turns.append(Turn(round(start, 2), round(end, 2), order[speaker]))
    return turns


def _alone(turns: list[Turn], index: int) -> list[tuple[float, float]]:
    """The parts of a turn where nobody else is speaking."""

    turn = turns[index]
    parts = [(turn.start, turn.end)]
    for other_index, other in enumerate(turns):
        if other_index == index or other.end <= turn.start or other.start >= turn.end:
            continue
        cut: list[tuple[float, float]] = []
        for start, end in parts:
            if other.end <= start or other.start >= end:
                cut.append((start, end))
                continue
            if other.start > start:
                cut.append((start, other.start))
            if other.end < end:
                cut.append((other.end, end))
        parts = cut
    return [(start, end) for start, end in parts if end - start > 0.05]


def _embed(extractor: Any, piece: Any) -> Any:
    """A unit embedding of ``piece``, or None when the extractor can't say.

    CAM++'s memory grows with the audio it is given, and a turn can be minutes long once
    pauses are bridged. Longer than ``EMBED_SECONDS``, the
    piece is cut into equal parts no longer than that, and their embeddings averaged by
    length; a shorter piece is embedded whole, as before.
    """

    import numpy as np

    limit = int(EMBED_SECONDS * SAMPLE_RATE)
    parts = np.array_split(piece, -(-len(piece) // limit)) if len(piece) > limit else [piece]
    vectors, weights = [], []
    for part in parts:
        stream = extractor.create_stream()
        stream.accept_waveform(SAMPLE_RATE, part)
        stream.input_finished()
        if not extractor.is_ready(stream):
            continue
        vector = np.array(extractor.compute(stream), dtype=np.float32)
        norm = float(np.linalg.norm(vector))
        if norm and np.isfinite(norm):
            vectors.append(vector / norm)
            weights.append(len(part))
    if not vectors:
        return None
    if len(vectors) == 1:
        return vectors[0]
    mean = np.average(np.stack(vectors), axis=0, weights=weights)
    norm = float(np.linalg.norm(mean))
    return mean / norm if norm else None


def _turn_prints(extractor: Any, samples: Any, turns: list[Turn]) -> tuple[Any, list[float]]:
    """A unit voiceprint per turn from the parts heard alone (zeros when too little), and
    how many seconds that was."""

    import numpy as np

    vectors, alone = [], []
    for index in range(len(turns)):
        parts = _alone(turns, index)
        seconds = sum(end - start for start, end in parts)
        alone.append(seconds)
        vector = None
        if seconds >= TURN_PRINT_MIN:
            piece = np.concatenate(
                [samples[int(a * SAMPLE_RATE) : int(b * SAMPLE_RATE)] for a, b in parts]
            )
            vector = _embed(extractor, piece)
        vectors.append(np.zeros(extractor.dim, dtype=np.float32) if vector is None else vector)
    return np.stack(vectors) if vectors else np.zeros((0, extractor.dim)), alone


def refine_turns(turns: list[Turn], prints: Any, alone: list[float]) -> list[Turn]:
    """Fold fragments into the main voices, then move each turn to the voice it sounds most
    like. ``prints`` holds a unit voiceprint per turn, ``alone`` the seconds it was heard alone.
    """

    import numpy as np

    if len(turns) < 2:
        return turns
    voice = np.array([turn.voice for turn in turns])
    starts = np.array([turn.start for turn in turns])
    ends = np.array([turn.end for turn in turns])
    length = ends - starts
    clear = np.array(alone, dtype=np.float32)
    weight = np.where(clear >= CENTROID_MIN, clear, 0.0)
    usable = clear >= TURN_PRINT_MIN

    def centres(exclude: int | None = None, big_only: bool = False) -> dict[int, Any]:
        out = {}
        for key in set(voice.tolist()):
            if key == exclude or (big_only and length[voice == key].sum() < FRAGMENT_SECONDS):
                continue
            mask = (voice == key) & (weight > 0)
            if mask.any():
                centre = (prints[mask] * weight[mask, None]).sum(0)
                norm = float(np.linalg.norm(centre))
                if norm:
                    out[key] = centre / norm
        return out

    kept: set[int] = set()
    while True:
        talk = {key: float(length[voice == key].sum()) for key in set(voice.tolist())}
        small = [key for key, seconds in talk.items() if seconds < FRAGMENT_SECONDS]
        small = [key for key in small if key not in kept]
        main = centres(big_only=True)
        if not small or not main:
            break
        fragment = min(small, key=lambda key: talk[key])
        own = centres().get(fragment)
        if own is not None and max(float(own @ c) for c in main.values()) < FRAGMENT_KEEP_BELOW:
            kept.add(fragment)
            continue
        for index in np.where(voice == fragment)[0]:
            if usable[index]:
                voice[index] = max(main, key=lambda key: float(prints[index] @ main[key]))
            else:  # too little heard alone: whoever spoke nearest in time (seconds apart)
                others = np.where(voice != fragment)[0]
                gaps = np.maximum(
                    np.maximum(starts[others] - ends[index], starts[index] - ends[others]), 0.0
                )
                voice[index] = voice[others[np.argmin(gaps)]]
    for _ in range(REASSIGN_ROUNDS):
        current = centres()
        if len(current) < 2:
            break
        moved = 0
        for index in np.where(usable)[0]:
            best = max(current, key=lambda key: float(prints[index] @ current[key]))
            if best != voice[index]:
                voice[index] = best
                moved += 1
        if not moved:
            break
    return _numbered(
        [(turn.start, turn.end, int(key)) for turn, key in zip(turns, voice, strict=True)]
    )


def speech_turns(
    probs: Any,
    seconds: float,
    *,
    threshold: float = SPEECH_THRESHOLD,
    pad: float = SPEECH_PAD,
    bridge: float = SPEECH_BRIDGE,
    shortest: float = SPEECH_SHORTEST,
    numbered: bool = True,
) -> list[Turn]:
    """Turns from Nemotron's speaker activity (a row per 10 ms, a column per speaker).

    Each speaker's frames above ``threshold`` are runs of speech, widened by ``pad`` on each
    side and kept within the recording's ``seconds``; runs less than ``bridge`` apart are one
    turn, and a turn shorter than ``shortest`` is dropped. Voices are numbered in the order
    they first speak, or, not ``numbered``, by their column (1-8), which a live meeting keeps
    the same as more is heard.
    """

    import numpy as np

    probs = np.asarray(probs, dtype=np.float32)
    if probs.size == 0:
        return []
    probs = probs.reshape(-1, probs.shape[-1])
    # Counted in whole frames, then turned into seconds: in seconds, rounding made the same
    # burst a turn in one place and too short in another, and a gap of exactly ``bridge``
    # sometimes bridged.
    pad_n, bridge_n, shortest_n = (
        round(value / NEMOTRON_FRAME) for value in (pad, bridge, shortest)
    )
    last = int(seconds / NEMOTRON_FRAME + 1e-6)  # the recording's end, in whole frames
    raw: list[tuple[float, float, int]] = []
    for speaker in range(probs.shape[1]):
        edges = np.diff(np.concatenate([[0], (probs[:, speaker] > threshold).astype(int), [0]]))
        joined: list[list[int]] = []
        for start, end in zip(np.where(edges == 1)[0], np.where(edges == -1)[0], strict=True):
            start, end = max(0, int(start) - pad_n), min(last, int(end) + pad_n)
            if joined and start - joined[-1][1] < bridge_n:
                joined[-1][1] = max(joined[-1][1], end)
            else:
                joined.append([start, end])
        raw += [
            (a * NEMOTRON_FRAME, b * NEMOTRON_FRAME, speaker)
            for a, b in joined
            # Speech heard only in the last moment (or past the end) has no audio to print.
            if b - a >= shortest_n and a < last - round(0.05 / NEMOTRON_FRAME)
        ]
    if not numbered:
        return [
            Turn(round(start, 2), round(end, 2), speaker + 1)
            for start, end, speaker in sorted(raw, key=lambda turn: turn[0])
        ]
    return _numbered(raw)


def split_voices(
    turns: list[Turn],
    prints: Any,
    alone: list[float],
    voiceprint: Any = None,
) -> list[Turn]:
    """Each voice cut in two where it is two people (see ``SPLIT_SIMILARITY``); none merged.

    ``prints`` and ``alone`` hold each turn's voiceprint and the seconds it was heard alone.
    A voice's turns with a print are clustered into two halves; the others go with the
    nearest turn of the voice that has one. ``voiceprint(turns)`` gives a half's print (in
    ``separate``, ``_voiceprint`` of the whole turns); without it, its turn prints averaged.
    """

    import numpy as np
    import sherpa_onnx

    if len(turns) < SPLIT_MIN_TURNS or len(prints) != len(turns) or len(alone) != len(turns):
        return turns
    prints = np.asarray(prints, dtype=np.float32)
    clear = np.asarray(alone, dtype=np.float32)
    usable = (clear >= TURN_PRINT_MIN) & np.any(prints != 0, axis=1)
    voice = np.array([turn.voice for turn in turns])
    starts = np.array([turn.start for turn in turns])
    ends = np.array([turn.end for turn in turns])
    length = ends - starts

    def print_of(member: Any) -> Any:
        if voiceprint is not None:
            return voiceprint([turns[i] for i in member])
        centre = (prints[member] * clear[member, None]).sum(0)
        norm = float(np.linalg.norm(centre))
        return centre / norm if norm else None

    label = voice.copy()
    fresh = int(voice.max()) + 1
    for key in sorted(set(voice.tolist())):
        printed = np.where(usable & (voice == key))[0]
        if len(printed) < SPLIT_MIN_TURNS:
            continue
        clustering = sherpa_onnx.FastClustering(
            sherpa_onnx.FastClusteringConfig(num_clusters=2, threshold=THRESHOLD)
        )
        half = np.full(len(turns), -1)
        half[printed] = clustering(np.ascontiguousarray(prints[printed]))
        for index in np.where((voice == key) & ~usable)[0]:
            gaps = np.maximum(
                np.maximum(starts[printed] - ends[index], starts[index] - ends[printed]), 0.0
            )
            half[index] = half[printed[np.argmin(gaps)]]
        members = [np.where((voice == key) & (half == side))[0] for side in (0, 1)]
        if min(float(length[member].sum()) for member in members) < SPLIT_SECONDS:
            continue
        a, b = (print_of(member) for member in members)
        if a is None or b is None or float(np.dot(a, b)) >= SPLIT_SIMILARITY:
            continue
        label[members[1]] = fresh
        fresh += 1
    return _numbered(
        [(turn.start, turn.end, int(key)) for turn, key in zip(turns, label, strict=True)]
    )


def heard_between(
    samples: Any, turns: list[Turn], *, context: float | None = None
) -> list[tuple[float, float]]:
    """Stretches the Silero voice detector hears as speech where no turn is, in seconds.

    Silero listens to each gap of at least ``SPEECH_SHORTEST`` with ``context`` seconds
    (``FILL_CONTEXT``) of audio on either side, ``FILL_LONGEST`` seconds at a time at most.
    Only what falls outside every turn, and lasts ``SPEECH_SHORTEST`` or more as Silero heard
    it, is kept. With no turns at all there is nothing to join, so it doesn't listen.
    """

    import numpy as np
    from faster_whisper.vad import VadOptions, get_speech_timestamps

    hop = round(NEMOTRON_FRAME * SAMPLE_RATE)  # samples in a frame
    frames = len(samples) // hop
    if not turns or frames == 0:
        return []
    context = FILL_CONTEXT if context is None else context
    covered = np.zeros(frames, dtype=bool)
    for turn in turns:
        covered[round(turn.start / NEMOTRON_FRAME) : round(turn.end / NEMOTRON_FRAME)] = True
    shortest, around = round(SPEECH_SHORTEST / NEMOTRON_FRAME), round(context / NEMOTRON_FRAME)
    edges = np.diff(np.concatenate([[1], covered.astype(np.int8), [1]]))
    gaps = [
        (int(start) * hop, int(end) * hop)
        for start, end in zip(np.where(edges == -1)[0], np.where(edges == 1)[0], strict=True)
        if end - start >= shortest
    ]
    windows: list[list[int]] = []
    for start, end in gaps:
        start, end = max(0, start - around * hop), min(frames * hop, end + around * hop)
        if windows and start <= windows[-1][1]:
            windows[-1][1] = end
        else:
            windows.append([start, end])
    # Silero scores 512 samples at a time. A window longer than FILL_LONGEST is heard in pieces
    # of at most that, on the same grid: each piece owns a stretch, hears the context either
    # side of it too, and keeps only what it heard in its own stretch (Silero can't tell how
    # speech ends at the end of what it hears, so a piece's last moments belong to the next).
    longest = max(1, round(FILL_LONGEST * SAMPLE_RATE) // 512) * 512
    overlap = -(-round(context * SAMPLE_RATE) // 512) * 512
    stride = max(512, longest - 2 * overlap)
    options = VadOptions(threshold=FILL_THRESHOLD, min_silence_duration_ms=300, speech_pad_ms=100)
    spans: list[tuple[int, int]] = []
    for start, end in windows:
        if end - start <= longest:
            owned = [(start, end, start, end)]
        else:
            owned = [
                (
                    first,
                    min(end, first + stride),
                    max(start, first - overlap),
                    min(end, first + stride + overlap),
                )
                for first in range(start, end, stride)
            ]
        for own_start, own_end, offset, stop in owned:
            for span in get_speech_timestamps(samples[offset:stop], options):
                a, b = max(offset + span["start"], own_start), min(offset + span["end"], own_end)
                if a < b:
                    spans.append((a, b))
    heard: list[list[int]] = []
    for start, end in sorted(spans):
        if heard and start <= heard[-1][1]:
            heard[-1][1] = max(heard[-1][1], end)
        else:
            heard.append([start, end])
    gap_ends = [gap_end for _, gap_end in gaps]
    stretches = []
    for start, end in heard:
        index = bisect.bisect_right(gap_ends, start)
        while index < len(gaps) and gaps[index][0] < end:
            a, b = max(start, gaps[index][0]), min(end, gaps[index][1])
            index += 1
            # Measured in samples, as heard: whole frames would round a shorter one up.
            if b - a >= shortest * hop:
                stretches.append(
                    (round(a // hop * NEMOTRON_FRAME, 2), round(-(-b // hop) * NEMOTRON_FRAME, 2))
                )
    return stretches


def fill_silences(turns: list[Turn], stretches: list[tuple[float, float]]) -> list[Turn]:
    """``turns`` with each stretch of speech they left out (``heard_between``) given to the
    voice of the nearest turn within ``FILL_NEXT_TO`` of it, and joining a turn of that voice
    it touches. A stretch further from every turn is left out.

    Distances are counted in whole frames, so a stretch exactly ``FILL_NEXT_TO`` away counts.
    Turns that start together keep their order, which says whose a line is on a tie.
    """

    def frame(seconds: float) -> int:
        return round(seconds / NEMOTRON_FRAME)

    if not turns or not stretches:
        return turns
    bounds = [(frame(turn.start), frame(turn.end)) for turn in turns]
    # [start, end, voice, rank]: the rank keeps the turns' own order among equal starts.
    spans = [[turn.start, turn.end, turn.voice, rank] for rank, turn in enumerate(turns)]
    for start, end in stretches:
        a, b = frame(start), frame(end)
        gaps = [max(turn_start - b, a - turn_end, 0) for turn_start, turn_end in bounds]
        # The nearest turn; between two as near, the one before (speech trailing off).
        nearest = min(range(len(turns)), key=gaps.__getitem__)
        if gaps[nearest] <= frame(FILL_NEXT_TO):
            spans.append([start, end, turns[nearest].voice, len(spans)])
    if len(spans) == len(turns):
        return turns
    # A stretch that touches a turn of its voice becomes part of it.
    spans.sort(key=lambda span: (span[2], span[0], span[3]))
    joined: list[list[Any]] = []
    for span in spans:
        if joined and joined[-1][2] == span[2] and frame(span[0]) <= frame(joined[-1][1]):
            joined[-1][1] = max(joined[-1][1], span[1])
            joined[-1][3] = min(joined[-1][3], span[3])
        else:
            joined.append(list(span))
    joined.sort(key=lambda span: (span[0], span[3]))
    return _numbered([(start, end, int(voice)) for start, end, voice, _ in joined])


def uses_nemotron(
    method: str, num_speakers: int = 0, *, threshold: float | None = None, offline: bool = True
) -> bool:
    """Whether ``separate`` finds who spoke when with Nemotron (see ``METHODS``).

    "auto" leaves a known number of speakers, or a clustering threshold given, to the classic
    way, which is the one that uses them. Asked for by name and allowed online, Nemotron is
    downloaded first; not downloaded (or not installed), it gives way to the classic way.
    """

    if method == "classic":
        return False
    if method != "nemotron" and (num_speakers > 0 or threshold is not None):
        return False
    try:
        from . import nemotron

        if method == "nemotron" and not offline:
            try:
                nemotron.model_files(offline=False)
            except Exception as exc:  # noqa: BLE001 - the classic way still works
                LOG.warning("Couldn't download Nemotron (%s)", exc)
        return bool(nemotron.available())
    except Exception as exc:  # noqa: BLE001 - a missing engine means the classic way
        LOG.debug("Nemotron unavailable: %s", exc)
        return False


def nemotron_problem() -> str:
    """Why Nemotron's model doesn't load ("" when it does): a file present can still be
    corrupt, and every meeting would then fall back to the classic way. Loading takes about
    0.2 s, cheap enough for ``talkies doctor``."""

    try:
        from . import nemotron

        nemotron.load(threads=1)
    except Exception as exc:  # noqa: BLE001 - reported, not raised
        return str(exc).strip().splitlines()[0][:200] if str(exc).strip() else type(exc).__name__
    return ""


def configured_method() -> str:
    """The ``[behavior] speaker_separation`` setting, "auto" when unset or not one of ours."""

    from .config import load_config

    try:
        method = str(load_config().behavior.speaker_separation)
    except Exception as exc:  # noqa: BLE001 - an unreadable config still separates voices
        LOG.debug("Couldn't read the speaker separation setting: %s", exc)
        return "auto"
    return method if method in METHODS else "auto"


def separate(
    samples: Any,
    *,
    threshold: float | None = None,
    num_speakers: int = 0,
    threads: int = 2,
    offline: bool = True,
    embedding_model: str = "",
    method: str = "auto",
    progress: Callable[[float], None] | None = None,
) -> dict[str, Any]:
    """Who spoke when, and a voiceprint per voice. Runs in this process: see ``run``.

    ``samples`` as recorded, unpadded: Nemotron hears them so, and the classic way pads them
    itself. ``method`` is one of ``METHODS``; ``threshold`` is the classic way's clustering
    threshold (``THRESHOLD`` when not given). Both ways give the same shape: ``turns`` as
    [start, end, voice] and ``voices`` keyed by that number, with seconds heard and a
    voiceprint.
    """

    import numpy as np

    if float(np.abs(samples).max(initial=0.0)) < 1e-4:
        return {"turns": [], "voices": {}}  # nothing played on the call
    if uses_nemotron(method, num_speakers, threshold=threshold, offline=offline):
        try:
            return _separate_nemotron(
                samples,
                threads=threads,
                offline=offline,
                embedding_model=embedding_model,
                progress=progress,
            )
        except Exception as exc:
            if method == "nemotron":
                # An explicit choice must surface a broken inference to the retry path.
                raise
            LOG.warning("Nemotron failed (%s): telling voices apart the classic way", exc)
    elif method == "nemotron":
        LOG.warning("Nemotron isn't downloaded: telling voices apart the classic way")
    return _separate_classic(
        samples,
        threshold=THRESHOLD if threshold is None else threshold,
        num_speakers=num_speakers,
        threads=threads,
        offline=offline,
        embedding_model=embedding_model,
    )


# Nemotron's share of the time, against the voiceprints after it (measured on AMI: about 0.75).
NEMOTRON_SHARE = 0.75
_LOADED: dict[tuple[Any, ...], Any] = {}  # models loaded in this process, kept for its next channel


def _loaded(key: tuple[Any, ...], make: Callable[[], Any]) -> Any:
    if key not in _LOADED:
        _LOADED[key] = make()
    return _LOADED[key]


def _extractor(embedding: Path, threads: int) -> Any:
    import sherpa_onnx

    return _loaded(
        ("campp", str(embedding), threads),
        lambda: sherpa_onnx.SpeakerEmbeddingExtractor(
            sherpa_onnx.SpeakerEmbeddingExtractorConfig(model=str(embedding), num_threads=threads)
        ),
    )


def _separate_nemotron(
    samples: Any,
    *,
    threads: int,
    offline: bool,
    embedding_model: str,
    progress: Callable[[float], None] | None = None,
) -> dict[str, Any]:
    """Nemotron's turns, its speakers split where they are two people, then voiceprints."""

    from . import nemotron

    embedding = embedding_file(offline=offline, embedding=embedding_model)
    session = _loaded(
        ("nemotron", threads, offline), lambda: nemotron.load(threads=threads, offline=offline)
    )
    heard = (lambda done: progress(done * NEMOTRON_SHARE)) if progress else None
    probs = nemotron.activity(samples, session=session, progress=heard)
    turns = speech_turns(probs, len(samples) / SAMPLE_RATE)
    extractor = _extractor(embedding, threads)
    prints, alone = _turn_prints(extractor, samples, turns)
    turns = split_voices(
        turns, prints, alone, voiceprint=lambda own: _voiceprint(extractor, samples, own)
    )
    if FILL_SILENCES and turns:
        try:
            turns = fill_silences(turns, heard_between(samples, turns))
        except Exception as exc:  # noqa: BLE001 - Nemotron's turns stand on their own
            LOG.warning("Couldn't listen between turns (%s)", exc)
    result = {
        "turns": [[t.start, t.end, t.voice] for t in turns],
        "voices": _voices(extractor, samples, turns),
    }
    if progress is not None:
        progress(1.0)
    return result


def _voices(extractor: Any, samples: Any, turns: list[Turn]) -> dict[str, Any]:
    """Each voice's talk time and voiceprint, keyed by its number."""

    voices: dict[str, Any] = {}
    for voice in sorted({turn.voice for turn in turns}):
        own = [turn for turn in turns if turn.voice == voice]
        spoken = sum(turn.end - turn.start for turn in own)
        vector = _voiceprint(extractor, samples, own)
        voices[str(voice)] = {
            "seconds": round(spoken, 1),
            "embedding": [round(float(x), 5) for x in vector] if vector is not None else None,
        }
    return voices


def _separate_classic(
    samples: Any,
    *,
    threshold: float,
    num_speakers: int,
    threads: int,
    offline: bool,
    embedding_model: str,
) -> dict[str, Any]:
    """pyannote segmentation and clustering, then folding, merging and mixtures undone."""

    import sherpa_onnx

    # Padded here, whichever way led here: sherpa-onnx needs whole windows (see ``padded``),
    # and the turns' ends are kept within the padded length, as they always were.
    samples = padded(samples)
    segmentation, embedding = model_files(offline=offline, embedding=embedding_model)
    seconds = len(samples) / SAMPLE_RATE
    config = sherpa_onnx.OfflineSpeakerDiarizationConfig(
        segmentation=sherpa_onnx.OfflineSpeakerSegmentationModelConfig(
            pyannote=sherpa_onnx.OfflineSpeakerSegmentationPyannoteModelConfig(
                model=str(segmentation)
            ),
            num_threads=threads,
        ),
        embedding=sherpa_onnx.SpeakerEmbeddingExtractorConfig(
            model=str(embedding), num_threads=threads
        ),
        clustering=sherpa_onnx.FastClusteringConfig(
            num_clusters=num_speakers if num_speakers > 0 else -1, threshold=threshold
        ),
        min_duration_on=MIN_SPEECH_ON,
        min_duration_off=MIN_SPEECH_OFF,
    )
    if not config.validate():
        raise RuntimeError("The speaker models could not be loaded")
    diarizer = sherpa_onnx.OfflineSpeakerDiarization(config)
    result = diarizer.process(padded(samples)).sort_by_start_time()
    raw = [(r.start, min(r.end, seconds), r.speaker) for r in result if r.start < seconds - 0.05]
    turns = _numbered(raw)
    extractor = sherpa_onnx.SpeakerEmbeddingExtractor(
        sherpa_onnx.SpeakerEmbeddingExtractorConfig(model=str(embedding), num_threads=threads)
    )
    prints, alone = _turn_prints(extractor, samples, turns)
    turns = refine_turns(turns, prints, alone)
    voices = _voices(extractor, samples, turns)
    found = {"turns": [[t.start, t.end, t.voice] for t in turns], "voices": voices}
    # Merging only relabels turns, so the turn prints still line up with them.
    return dissolve_mixtures(merge_similar(found, MERGE_SIMILARITY), prints, alone)


def _voiceprint(extractor: Any, samples: Any, turns: list[Turn]) -> Any:
    """The average, unit-length embedding of a voice's longest turns."""

    import numpy as np

    longest = sorted(turns, key=lambda turn: turn.end - turn.start, reverse=True)
    vectors, weights, total = [], [], 0.0
    for turn in longest:
        length = turn.end - turn.start
        if length < VOICEPRINT_MIN_TURN and vectors:
            break
        vector = _embed(
            extractor, samples[int(turn.start * SAMPLE_RATE) : int(turn.end * SAMPLE_RATE)]
        )
        if vector is None:
            continue
        vectors.append(vector)
        weights.append(length)
        total += length
        if total >= VOICEPRINT_SECONDS:
            break
    if not vectors:
        return None
    mean = np.average(np.stack(vectors), axis=0, weights=weights)
    return mean / float(np.linalg.norm(mean))


def similarity(a: Any, b: Any) -> float:
    """Cosine similarity of two voiceprints (stored unit length); 0 when either is missing."""

    if not a or not b or len(a) != len(b):
        return 0.0
    return float(sum(x * y for x, y in zip(a, b, strict=True)))


def combined(a: dict[str, Any], b: dict[str, Any]) -> dict[str, Any]:
    """One voice from two: talk time added, voiceprints averaged by it, a's other fields kept."""

    import numpy as np

    a_seconds, b_seconds = float(a.get("seconds") or 0), float(b.get("seconds") or 0)
    out = {**a, "seconds": round(a_seconds + b_seconds, 1)}
    prints = [
        (np.array(voice["embedding"], dtype=np.float32), max(seconds, 1e-3))
        for voice, seconds in ((a, a_seconds), (b, b_seconds))
        if voice.get("embedding")
    ]
    if prints:
        mean = sum(vector * weight for vector, weight in prints)
        norm = float(np.linalg.norm(mean))
        if norm:
            out["embedding"] = [round(float(x), 5) for x in mean / norm]
    return out


def carry_names(
    voices: dict[str, Any], previous: dict[str, Any] | None, min_similarity: float = 0.8
) -> dict[str, Any]:
    """Names given to the voices of an earlier pass, on the matching voices of this one.

    Telling the voices apart again (after a change of models, say) numbers them afresh; each
    named voice of before goes to the new voice its print matches best, if it matches well and
    no unnamed voice of before matches that one clearly better.
    """

    named = {
        key: value
        for key, value in (previous or {}).items()
        if value.get("name") and value.get("embedding")
    }
    unnamed = [value for value in (previous or {}).values() if not value.get("name")]
    out = {key: dict(value) for key, value in voices.items()}
    taken: set[str] = set()
    pairs = sorted(
        (
            (similarity(new["embedding"], old["embedding"]), key, old_key)
            for key, new in out.items()
            for old_key, old in named.items()
        ),
        reverse=True,
    )
    for score, key, old_key in pairs:
        if score < min_similarity:
            break
        if out[key].get("name") or old_key in taken:
            continue
        if any(
            similarity(out[key]["embedding"], one.get("embedding")) > score + RECOGNISE_MARGIN
            for one in unnamed
        ):
            continue  # it is somebody the user hasn't named
        out[key]["name"] = named[old_key]["name"]
        taken.add(old_key)
    return out


def profiles(samples: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Each person's voice from their samples: names compared without case."""

    import numpy as np

    grouped: dict[str, list[dict[str, Any]]] = {}
    for sample in samples:
        grouped.setdefault(str(sample["name"]).casefold(), []).append(sample)
    out = {}
    for key, rows in grouped.items():
        weights = [min(float(row["seconds"]), PROFILE_WEIGHT_CAP) for row in rows]
        mean = np.average(
            np.array([row["embedding"] for row in rows], dtype=np.float32), axis=0, weights=weights
        )
        norm = float(np.linalg.norm(mean))
        if not norm:
            continue
        out[key] = {
            "name": str(rows[-1]["name"]),  # as last written
            "seconds": round(sum(float(row["seconds"]) for row in rows), 1),
            "meetings": len({row["transcript_id"] for row in rows}),
            "embedding": (mean / norm).tolist(),
        }
    return out


def recognise(
    voices: dict[str, Any], known: dict[str, dict[str, Any]], *, side: str = "them"
) -> dict[str, Any]:
    """Voices named after the people they sound like; a weaker match only as a suggestion.

    Each person goes to one voice in a meeting at most, the best match first. An automatic
    name must lead the next identity and any competing voice by ``RECOGNISE_MARGIN``. A voice
    as good as the same (``MERGE_SIMILARITY``) doesn't compete: it is one person heard as two,
    so the better is named and the other offered the name, which joins them once accepted.
    Voices the user named keep their names, and a voice heard for under a minute is left alone.
    """

    out = {key: dict(value) for key, value in voices.items()}
    taken = {str(value.get("name") or "").casefold() for value in out.values()} - {""}
    ranked = {
        key: sorted(
            (
                (similarity(value.get("embedding"), person["embedding"]), person_key)
                for person_key, person in known.items()
            ),
            reverse=True,
        )
        for key, value in out.items()
        if key.startswith(f"{side}-")
        and not value.get("name")
        and float(value.get("seconds") or 0) >= RECOGNISE_SECONDS
        and known
    }
    # Rank before assigning anyone. Another voice taking the best name does not make
    # the runner-up a better match, even when both scores exceed the absolute threshold.
    pairs = sorted(
        ((scores[0][0], key, scores[0][1]) for key, scores in ranked.items()), reverse=True
    )
    for score, key, person_key in pairs:
        if score < SUGGEST_SIMILARITY:
            break
        scores = ranked[key]
        if person_key in taken or (len(scores) > 1 and score == scores[1][0]):
            continue
        taken.add(person_key)
        name = known[person_key]["name"]
        rivals = {
            other_key: other[0][0]
            for other_key, other in ranked.items()
            if other_key != key and any(s == other[0][0] and p == person_key for s, p in other)
        }
        alike = [
            other_key
            for other_key, match in rivals.items()
            if match >= RECOGNISE_SIMILARITY
            and not (len(ranked[other_key]) > 1 and ranked[other_key][1][0] == match)
            and similarity(out[key].get("embedding"), out[other_key].get("embedding"))
            >= MERGE_SIMILARITY
        ]
        rival = max((rivals[one] for one in rivals if one not in alike), default=0.0)
        runner_up = scores[1][0] if len(scores) > 1 else 0.0
        if score >= max(
            RECOGNISE_SIMILARITY, runner_up + RECOGNISE_MARGIN, rival + RECOGNISE_MARGIN
        ):
            out[key].update(name=name, named_by="voice", match=round(score, 2))
            for one in alike:
                match = round(rivals[one], 2)
                out[one]["suggestion"] = {"name": name, "match": match, "joins": key}
        else:
            out[key]["suggestion"] = {"name": name, "match": round(score, 2)}
    return out


def merge_similar(result: dict[str, Any], min_similarity: float = 0.6) -> dict[str, Any]:
    """Voices whose voiceprints match taken as one person.

    Clustering compares short stretches, a few seconds each, and sometimes splits one person
    in two (a change of tone, a cough, a stretch over someone else). A voiceprint averages up
    to half a minute of the voice, so two of them that still match are the same person.
    """

    import numpy as np

    voices = {key: dict(value) for key, value in (result.get("voices") or {}).items()}
    turns = [list(turn) for turn in result.get("turns") or []]
    while True:
        prints = {
            key: np.array(value["embedding"], dtype=np.float32)
            for key, value in voices.items()
            if value.get("embedding")
        }
        best = None
        for a in prints:
            for b in prints:
                if a < b:
                    similarity = float(prints[a] @ prints[b])
                    if similarity >= min_similarity and (best is None or similarity > best[0]):
                        best = (similarity, a, b)
        if best is None:
            break
        _, keep, gone = best
        if (voices[gone].get("seconds") or 0) > (voices[keep].get("seconds") or 0):
            keep, gone = gone, keep
        voices[keep] = combined(voices[keep], voices.pop(gone))
        for turn in turns:
            if str(int(turn[2])) == gone:
                turn[2] = int(keep)
    return {**result, "turns": turns, "voices": voices}


def dissolve_mixtures(result: dict[str, Any], prints: Any, alone: list[float]) -> dict[str, Any]:
    """A voice that is two people at once handed back to them (see ``MIXED_SIMILARITY``).

    ``prints`` and ``alone`` hold each turn's voiceprint and the seconds it was heard alone, in
    the order of ``result["turns"]``. A turn of the mixture goes to whichever of the voices it
    is made of it sounds most like, or, heard too little alone to say, to the one of them that
    spoke nearest in time.
    """

    import numpy as np

    turns = [list(turn) for turn in result.get("turns") or []]
    if len(prints) != len(turns) or len(alone) != len(turns):
        return result
    voices = {str(key): dict(value) for key, value in (result.get("voices") or {}).items()}
    label = [str(int(turn[2])) for turn in turns]
    vectors = {
        key: np.array(value["embedding"], dtype=np.float32)
        for key, value in voices.items()
        if value.get("embedding") and key in label
    }
    talk = {key: float(voices[key].get("seconds") or 0) for key in vectors}
    parts: dict[str, list[str]] = {}  # each mixture and the voices it is made of
    for key, vector in vectors.items():
        if talk[key] >= MIXED_SECONDS:
            continue
        alike = [
            other_key
            for other_key, other in vectors.items()
            if other_key != key
            and talk[other_key] > talk[key]
            and float(vector @ other) >= MIXED_SIMILARITY
        ]
        if len(alike) >= 2:
            parts[key] = alike
    parts = {key: [v for v in alike if v not in parts] for key, alike in parts.items()}
    parts = {key: alike for key, alike in parts.items() if alike}
    if not parts:
        return result

    def gap(a: list[Any], b: list[Any]) -> float:
        return max(0.0, max(a[0], b[0]) - min(a[1], b[1]))

    for index, turn in enumerate(turns):
        made_of = parts.get(label[index])
        if made_of is None:
            continue
        if alone[index] >= TURN_PRINT_MIN and np.any(prints[index]):
            turn[2] = int(max(made_of, key=lambda key: float(prints[index] @ vectors[key])))
            continue
        near = [other for i, other in enumerate(turns) if label[i] in made_of]
        turn[2] = int(min(near, key=lambda other: gap(turn, other))[2]) if near else int(made_of[0])
    for key in parts:
        voices.pop(key, None)
    for key, value in voices.items():
        spoken = sum(turn[1] - turn[0] for turn in turns if str(int(turn[2])) == key)
        value["seconds"] = round(spoken, 1)
    return {**result, "turns": turns, "voices": voices}


ATTRIBUTION_COMPETITION = 0.8  # rival coverage relative to the leading voice is ambiguous


def assign(
    segments: list[dict[str, Any]], turns: list[list[float]], *, side: str = "them"
) -> list[dict[str, Any]]:
    """Each of ``side``'s transcript segments with the voice heard most while it was said.

    A segment no turn overlaps takes the nearest turn within a second (the transcriber and the
    segmentation model place the edges of speech a little differently); otherwise it keeps no
    voice and is shown by its side alone. Near-equal competing voices keep an explicit
    attribution warning, including brief interruptions that must not join another voice.
    """

    from .live import split_segment

    def heard_most(start: float, end: float, *, nearest: bool) -> int | str | None:
        spans: dict[int, list[tuple[float, float]]] = {}
        for turn_start, turn_end, voice in turns:
            first, last = max(start, turn_start), min(end, turn_end)
            if first < last:
                spans.setdefault(int(voice), []).append((first, last))
        # A detector can return intersecting intervals of the same voice. Count their
        # union once, or duplicate windows can outweigh another person speaking over it.
        for voice, intervals in spans.items():
            merged: list[tuple[float, float]] = []
            for first, last in sorted(intervals):
                if merged and first <= merged[-1][1]:
                    merged[-1] = (merged[-1][0], max(last, merged[-1][1]))
                else:
                    merged.append((first, last))
            spans[voice] = merged
        heard = {voice: sum(b - a for a, b in intervals) for voice, intervals in spans.items()}
        if heard:
            ranked = sorted(heard, key=heard.get, reverse=True)
            if len(ranked) > 1 and heard[ranked[1]] >= ATTRIBUTION_COMPETITION * heard[ranked[0]]:
                shared = sum(
                    max(0.0, min(b, d) - max(a, c))
                    for a, b in spans[ranked[0]]
                    for c, d in spans[ranked[1]]
                )
                # Adjacent turns can nearly tie within a word's timing window. A
                # substantial simultaneous interval distinguishes overlap from that tie.
                if shared >= max(0.02, 0.1 * heard[ranked[1]]):
                    return "overlap"
                return "uncertain"
            return ranked[0]
        if not nearest:
            return None
        distances = [
            (max(turn_start - end, start - turn_end), int(v)) for turn_start, turn_end, v in turns
        ]
        gap, voice = min(distances)
        if gap > 1.0:
            return None
        if any(
            other != voice and math.isclose(distance, gap, rel_tol=1e-6, abs_tol=0.05)
            for distance, other in distances
        ):
            return "uncertain"
        return voice

    out = []
    for segment in segments:
        item = dict(segment)
        if item.get("speaker") != side:
            out.append(item)  # the other side's voices are left as they are
            continue
        item.pop("voice", None)
        item.pop("attribution", None)
        if not turns:
            out.append(item)
            continue
        start, end = float(item["start"]), float(item["end"])
        whole = heard_most(start, end, nearest=True)
        words = item.get("words") or []
        pieces = [(item, whole)]
        if len(words) > 1 and len(words) == len(str(item.get("text") or "").split()):
            # Word by word, so a line where the speaker changes is split there.
            ends = [*words[1:], end]
            labels = [
                heard_most(float(a), float(b), nearest=False)
                for a, b in zip(words, ends, strict=True)
            ]
            if any(isinstance(label, str) for label in labels):
                # A warning is a real label to the splitter, so even one ambiguous
                # word keeps its own times instead of taking its neighbour's name.
                pieces = split_segment(item, labels, smooth=False)
            elif len({label for label in labels if label}) > 1:
                pieces = [
                    (piece, label or whole)
                    for piece, label in split_segment(item, labels, smooth=False)
                ]
        for piece, voice in pieces:
            piece.pop("voice", None)
            if isinstance(voice, str):
                piece["attribution"] = voice
            elif voice:
                piece["voice"] = f"{side}-{voice}"
            out.append(piece)
    return out


def label(
    segments: list[dict[str, Any]], result: dict[str, Any], *, side: str = "them"
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Segments with voices, and the voices: numbered by first line, unused ones left out.

    The clustering keeps a few tiny groups (a cough, a laugh, two voices at once) that win no
    line of their own; numbering by the lines means the transcript reads Speaker 1, 2, 3.
    """

    found = result.get("voices") or {}
    labelled = assign(segments, result.get("turns") or [], side=side)
    order: dict[str, str] = {}
    for segment in labelled:
        voice = segment.get("voice")
        if voice and segment.get("speaker") == side and voice not in order:
            order[voice] = f"{side}-{len(order) + 1}"
    voices: dict[str, Any] = {}
    for old, new in order.items():
        heard = found.get(old.rsplit("-", 1)[-1]) or {}
        voices[new] = {
            "name": None,
            "seconds": heard.get("seconds"),
            "embedding": heard.get("embedding"),
        }
    for segment in labelled:
        if segment.get("voice") in order:
            segment["voice"] = order[segment["voice"]]
    return labelled, voices


# A line heard on the microphone while the call's side was silent: anybody's, on either side of the
# call. Once a voice is found for it, it is the user's or a voice's line like any other, and this
# remembers where it came from, for the next time the voices are told apart.
ONLY_MIC = {"heard": "mic"}


def as_heard(segments: list[dict[str, Any]], *, side: str = "") -> list[dict[str, Any]]:
    """Lines given a voice from the microphone alone as they were before: nobody's yet. Only
    those given to ``side``, if one is named."""

    return [
        {k: v for k, v in s.items() if k not in {"voice", "heard"}} | {"speaker": "mic"}
        if s.get("heard") == "mic" and side in ("", s.get("speaker"))
        else s
        for s in segments
    ]


def from_microphone(segment: dict[str, Any], voice: str | None) -> dict[str, Any]:
    """A line heard on the microphone alone, said by ``voice``, or by the user (None)."""

    line = {k: v for k, v in segment.items() if k != "voice"} | ONLY_MIC
    if voice is None:
        return line | {"speaker": "you"}
    return line | {"speaker": "them" if voice.startswith("them-") else "you", "voice": voice}


VOICE_SECONDS = 3.0  # a voice without a print, as it is short, counts from this much on


def same_people(prints: dict[str, Any], voices: dict[str, Any]) -> dict[str, str]:
    """Which of ``voices`` each print is, where it surely is one: the likest pairs first, so that
    nobody takes a voice from the person it is."""

    pairs = sorted(
        (
            (similarity(print_, value.get("embedding")), key, other)
            for key, print_ in prints.items()
            for other, value in voices.items()
        ),
        reverse=True,
    )
    found: dict[str, str] = {}
    for score, key, other in pairs:
        if score < RECOGNISE_SIMILARITY:
            break
        if key not in found and other not in found.values():
            found[key] = other
    return found


def label_only_mic(
    segments: list[dict[str, Any]],
    result: dict[str, Any],
    you: list[float] | None,
    voices: dict[str, Any],
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """The lines heard on the microphone alone ("mic") given to who said them.

    ``result`` is ``separate`` on the microphone, ``you`` the user's voice when it is known,
    ``voices`` those already found in this meeting: a person heard on the call before it went
    silent keeps their voice, and so does one in the room. Others become "them-2", "them-3"...: on
    a call they are most likely on it, over the speakers, and nothing here says who sits beside
    the user. With one voice and nothing to say whose it is, the lines stay as they are, and so do
    those of a voice too short to be anybody's (a cough).
    """

    found = result.get("voices") or {}
    turns = result.get("turns") or []
    if not found or not any(s.get("speaker") == "mic" for s in segments):
        return segments, {}
    placed = [
        (piece, str(piece.get("voice") or "").removeprefix("mic-"))
        for segment in segments
        for piece in (
            assign([segment], turns, side="mic") if segment.get("speaker") == "mic" else [segment]
        )
    ]
    # In the order they first speak, each once.
    heard = [
        key
        for key in dict.fromkeys(key for piece, key in placed if piece.get("speaker") == "mic")
        if (voice := found.get(key))
        and (voice.get("embedding") or float(voice.get("seconds") or 0.0) >= VOICE_SECONDS)
    ]
    prints = {key: found[key].get("embedding") for key in heard}
    likeness = {key: similarity(print_, you) if you else 0.0 for key, print_ in prints.items()}
    user = max(likeness, key=likeness.__getitem__, default="")
    known = same_people(prints, voices)
    if likeness.get(user, 0.0) < YOU_SIMILARITY or (
        # Somebody on the call who sounds a little like the user, who said nothing here.
        user in known
        and similarity(prints[user], voices[known[user]].get("embedding")) > likeness[user]
    ):
        user = ""
    known = same_people({key: value for key, value in prints.items() if key != user}, voices)
    names: dict[str, str | None] = {user: None} if user else {}
    new: dict[str, Any] = {}
    taken = [int(key.rsplit("-", 1)[-1]) for key in voices if key.startswith("them-")]
    for key in heard:
        if key == user:
            continue
        if key in known:
            names[key] = known[key]
        elif user or len(heard) > 1:
            taken.append(max(taken, default=0) + 1)
            names[key] = f"them-{taken[-1]}"
            new[f"them-{taken[-1]}"] = {
                "name": None,
                "seconds": found[key].get("seconds"),
                "embedding": prints[key],
            }
    if not names:
        # Short or unidentified voices can still be audibly simultaneous. Keep that
        # warning without turning them into a named person on either side.
        return [
            {k: v for k, v in piece.items() if k != "voice"}
            if piece.get("speaker") == "mic"
            else piece
            for piece, _key in placed
        ], {}
    out = []
    for piece, key in placed:
        if piece.get("speaker") != "mic":
            out.append(piece)
        elif key in names:
            out.append(from_microphone(piece, names[key]))
        else:
            out.append({k: v for k, v in piece.items() if k != "voice"})
    return out, new


def label_room(
    segments: list[dict[str, Any]],
    result: dict[str, Any],
    you: list[float] | None,
    voices: dict[str, Any] | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """The user's lines split between the user and people in the room with them.

    ``result`` is ``separate`` on the microphone; ``you`` the user's voice (from dictations).
    The user's own lines keep no voice ("You"); others' get "room-1", "room-2"... Somebody also
    heard on the call (``voices``), in the room with the user or over their speakers, keeps the
    voice they have there: one person, one name. Nothing changes unless the user's voice is found
    on the microphone and someone else is clearly heard in the user's lines.
    """

    unchanged = [
        {k: v for k, v in s.items() if not (k == "voice" and str(v).startswith("room-"))}
        for s in segments
    ]
    found = result.get("voices") or {}
    turns = result.get("turns") or []
    if not you or not found:
        return unchanged, {}
    heard: dict[str, float] = {}
    for segment in segments:
        if segment.get("speaker") != "you":
            continue
        start, end = float(segment["start"]), float(segment["end"])
        for turn_start, turn_end, voice in turns:
            overlap = min(end, turn_end) - max(start, turn_start)
            if overlap > 0:
                heard[str(voice)] = heard.get(str(voice), 0.0) + overlap
    scored = [(similarity(value.get("embedding"), you), key) for key, value in found.items()]
    scored = [(score, key) for score, key in scored if heard.get(key)]
    if not scored or max(scored)[0] < YOU_SIMILARITY:
        return unchanged, {}
    user = max(scored)[1]
    user_print = found[user].get("embedding")
    room = {
        key
        for key, value in found.items()
        if key != user
        and heard.get(key, 0.0) >= ROOM_MIN_SECONDS
        and similarity(value.get("embedding"), user_print) < YOU_SIMILARITY
        and similarity(value.get("embedding"), you) < YOU_SIMILARITY
    }
    if not room:
        return unchanged, {}
    kept = [turn for turn in turns if str(turn[2]) in room | {user}]
    labelled = assign(unchanged, kept, side="you")
    callers = same_people(
        {key: found[key].get("embedding") for key in room},
        {key: value for key, value in (voices or {}).items() if key.startswith("them-")},
    )
    order: dict[str, str] = {}
    for at, segment in enumerate(labelled):
        voice = segment.get("voice")
        if segment.get("speaker") != "you" or not voice:
            continue
        number = voice.rsplit("-", 1)[-1]
        if number == user:
            del segment["voice"]  # the user: "You", as before
            continue
        if number in callers:
            labelled[at] = from_microphone(segment, callers[number])
            continue
        if voice not in order:
            order[voice] = f"room-{len(order) + 1}"
        segment["voice"] = order[voice]
    new_voices = {
        new: {
            "name": None,
            "seconds": found[old.rsplit("-", 1)[-1]].get("seconds"),
            "embedding": found[old.rsplit("-", 1)[-1]].get("embedding"),
        }
        for old, new in order.items()
    }
    return labelled, new_voices


def enroll(paths: list[Path], *, offline: bool = True, threads: int = 2) -> dict[str, Any] | None:
    """One voice from recordings of it alone (the user's dictations): up to a minute of them."""

    import numpy as np
    import sherpa_onnx

    _segmentation, embedding = model_files(offline=offline)
    extractor = sherpa_onnx.SpeakerEmbeddingExtractor(
        sherpa_onnx.SpeakerEmbeddingExtractorConfig(model=str(embedding), num_threads=threads)
    )
    vectors, weights, total = [], [], 0.0
    for path in paths:
        try:
            samples = read_channel(Path(path), 0, pad=False)
        except (OSError, EOFError, ValueError) as exc:
            LOG.debug("Skipping %s: %s", path, exc)
            continue
        seconds = len(samples) / SAMPLE_RATE
        if seconds < ENROLL_MIN_SECONDS:
            continue
        vector = _embed(extractor, samples)  # a dictation can last ten minutes
        if vector is None:
            continue
        vectors.append(vector)
        weights.append(seconds)
        total += seconds
        if total >= ENROLL_SECONDS:
            break
    if not vectors:
        return None
    mean = np.average(np.stack(vectors), axis=0, weights=weights)
    return {"seconds": round(total, 1), "embedding": (mean / float(np.linalg.norm(mean))).tolist()}


def run_enroll(paths: list[Path], *, timeout: float = 300) -> dict[str, Any] | None:
    """``enroll`` in a process of its own (as ``run``)."""

    command = python_command("talkies.diarize", "--enroll", *map(str, paths))
    done = subprocess.run(command, capture_output=True, text=True, timeout=timeout)
    if done.returncode != 0:
        detail = (done.stderr or "").strip().splitlines()[-1:] or [f"exit {done.returncode}"]
        raise RuntimeError(f"Learning your voice failed: {detail[0]}")
    return json.loads(done.stdout)


def _seconds_for(path: Path) -> float:
    """How long telling the voices of a recording apart may take: TIMEOUT_SECONDS, or as long as
    half of its 16 kHz tracks play when that is more."""

    return max(TIMEOUT_SECONDS, path.stat().st_size / 32000 / 2 if path.exists() else 0)


def run(
    path: Path,
    *,
    channel: int = 1,
    num_speakers: int = 0,
    offline: bool = True,
    timeout: float | None = None,
    method: str = "",
) -> dict[str, Any]:
    """``separate`` on one channel of a recording, in a process of its own.

    ``method`` (see ``METHODS``) is left to the process when empty: it reads the setting. It is
    given as long as _seconds_for says.
    """

    command = python_command("talkies.diarize", str(path), "--channel", str(channel))
    if num_speakers:
        command += ["--speakers", str(num_speakers)]
    if method:
        command += ["--method", method]
    if not offline:
        command.append("--download")
    timeout = _seconds_for(path) if timeout is None else timeout
    try:
        done = subprocess.run(
            command, capture_output=True, text=True, timeout=timeout, env=child_environment()
        )
    except subprocess.TimeoutExpired as late:  # which names the command, and the file in it
        raise RuntimeError("Telling voices apart failed: it took too long") from late
    if done.returncode != 0:
        detail = (done.stderr or "").strip().splitlines()[-1:] or [f"exit {done.returncode}"]
        raise RuntimeError(f"Telling voices apart failed: {detail[0]}")
    _pass_on_warnings(done.stderr or "")
    return json.loads(done.stdout)


def _pass_on_warnings(stderr: str) -> None:
    # The process's own warnings (Nemotron failing and the classic way used instead) would
    # otherwise be lost with its stderr; the libraries' chatter is left out.
    prefix = f"{CHILD_LOG} WARNING "
    for line in stderr.splitlines():
        if line.startswith(prefix):
            LOG.warning("Telling voices apart: %s", line.removeprefix(prefix))


def run_channels(
    path: Path,
    channels: tuple[int, ...] = (1, 0),
    *,
    progress: Callable[[int, float], None] | None = None,
    timeout: float | None = None,
) -> dict[int, dict[str, Any] | Exception]:
    """``separate`` on each of ``channels`` in turn, in one process of its own.

    Each channel's result, or the exception that stopped it: one channel failing leaves the
    others' results. ``progress(channel, share)`` hears how far each has got. It is given as
    long as _seconds_for says.
    """

    import threading

    if timeout is None:
        timeout = _seconds_for(path)
    command = python_command("talkies.diarize", str(path), "--lines")
    for channel in channels:
        command += ["--channel", str(channel)]
    child = subprocess.Popen(
        command,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=child_environment(),
    )
    stderr: list[str] = []
    reader = threading.Thread(
        target=lambda: stderr.extend(child.stderr or []), name="talkies-voices-err", daemon=True
    )
    reader.start()
    late: list[bool] = []
    timer = threading.Timer(timeout, lambda: late.append(True) or child.kill())
    timer.daemon = True
    timer.start()
    out: dict[int, dict[str, Any] | Exception] = {}
    try:
        for line in child.stdout or []:
            try:
                message = json.loads(line)
            except ValueError:
                continue
            channel = int(message.get("channel", -1))
            if "progress" in message and progress is not None:
                progress(channel, float(message["progress"]))
            elif "result" in message:
                out[channel] = message["result"]
            elif "error" in message:
                out[channel] = RuntimeError(f"Telling voices apart failed: {message['error']}")
        code = child.wait()
    finally:
        timer.cancel()
        if child.poll() is None:
            child.kill()
            child.wait()
        reader.join(timeout=5)
    _pass_on_warnings("".join(stderr))
    if any(channel not in out for channel in channels):
        lines = "".join(stderr).strip().splitlines()[-1:] or [f"exit {code}"]
        detail = "it took too long" if late else lines[0]
        for channel in channels:
            out.setdefault(channel, RuntimeError(f"Telling voices apart failed: {detail}"))
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m talkies.diarize")
    parser.add_argument("path", type=Path, nargs="+")
    parser.add_argument(
        "--channel", type=int, action="append", help="0 microphone, 1 the call (default)"
    )
    parser.add_argument("--speakers", type=int, default=0, help="how many, if known")
    parser.add_argument("--threshold", type=float, help=f"classic clustering ({THRESHOLD})")
    parser.add_argument("--download", action="store_true", help="fetch missing models")
    parser.add_argument("--method", choices=METHODS, help="who spoke when (default: the setting)")
    parser.add_argument("--threads", type=int, default=0, help=argparse.SUPPRESS)
    parser.add_argument("--embedding", default="", help=argparse.SUPPRESS)  # for measuring
    parser.add_argument(
        "--lines", action="store_true", help="a JSON line per channel, and progress as it goes"
    )
    parser.add_argument(
        "--enroll", action="store_true", help="one voice from these recordings of it alone"
    )
    args = parser.parse_args(argv)
    outbound.guard()
    if args.enroll:
        json.dump(enroll(args.path, offline=not args.download), sys.stdout)
        return 0
    channels = args.channel or [1]
    method = args.method or configured_method()

    def one(channel: int, progress: Callable[[float], None] | None = None) -> dict[str, Any]:
        clock = time.perf_counter()
        samples = read_channel(args.path[0], channel, pad=False)
        result = separate(
            samples,
            threshold=args.threshold,
            num_speakers=args.speakers,
            threads=args.threads or separation_threads(),
            offline=not args.download,
            embedding_model=args.embedding,
            method=method,
            progress=progress,
        )
        result["seconds"] = round(time.perf_counter() - clock, 2)
        return result

    if not args.lines:
        json.dump(one(channels[0]), sys.stdout)
        return 0

    def say(message: dict[str, Any]) -> None:
        sys.stdout.write(json.dumps(message) + "\n")
        sys.stdout.flush()

    for channel in channels:
        shown = [0.0]

        def heard(done: float, channel: int = channel, shown: list[float] = shown) -> None:
            if done - shown[0] >= 0.02 or done >= 1.0:
                shown[0] = done
                say({"channel": channel, "progress": round(done, 3)})

        try:
            say({"channel": channel, "result": one(channel, heard)})
        except Exception as exc:  # noqa: BLE001 - the next channel may still be told apart
            LOG.warning("Channel %d: %s", channel, exc)
            say({"channel": channel, "error": str(exc) or type(exc).__name__})
    return 0


if __name__ == "__main__":
    # Warnings (Nemotron failing, say) go to stderr in a form ``run`` passes on to the log.
    logging.basicConfig(level=logging.WARNING, format=f"{CHILD_LOG} %(levelname)s %(message)s")
    for pool in THREAD_POOLS:  # before numpy is loaded (see ``child_environment``)
        os.environ.setdefault(pool, "1")
    give_way(NICENESS)
    raise SystemExit(main())
