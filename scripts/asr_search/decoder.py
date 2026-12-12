"""Fresh-process ASR search arms using existing offline snapshots and Run 2 rows.

Run with the Run 11 interpreter and -IB. The caller owns the benchmark lock.
Only the baseline factories run unchanged. Variant identities describe each
experimental alteration. This module imports only the standard library until run.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib
import json
import math
import os
import sys
from pathlib import Path

ENGINES = ("v3", "v3-beam", "nano-c2", "nano-raw", "nano-clean", "nano-c2-clean")
NANO_SETTINGS = {
    "nano-raw": {"transcript_mode": "verbatim", "formatter": False},
    "nano-clean": {"transcript_mode": "clean", "formatter": False},
    "nano-c2-clean": {"transcript_mode": "clean", "formatter": True},
}


def file_hash(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def configure_environment(exp, repo):
    # These processes consume only local model snapshots. Ignore earlier injection
    # and model-path overrides so a search arm cannot silently become another arm.
    for key in tuple(os.environ):
        if key.startswith(("RUN11_", "RUN13_")) or key in (
            "HF_HOME",
            "RUN2_EXTRA_PATH",
            "TALKIES_EXPERIMENTAL_V3_PCMM",
        ):
            del os.environ[key]
    os.environ.update(
        HF_HUB_OFFLINE="1",
        TRANSFORMERS_OFFLINE="1",
        HF_HUB_DISABLE_TELEMETRY="1",
        TOKENIZERS_PARALLELISM="false",
        RUN11_EXP=str(exp),
        RUN11_TALKIES_SRC=str(repo / "src"),
    )


def nano_variant(module, name):
    settings = NANO_SETTINGS[name]
    runtime = module.R
    if not runtime.MAC:
        raise ValueError("These Nano search variants require the evaluated Mac runtime")

    class ConfiguredNano(runtime.NanoMLX):
        def __init__(self):
            super().__init__()
            self.identity.update(transcript_mode=settings["transcript_mode"], max_tokens=1024)

        def call(self, samples):
            mx = importlib.import_module("mlx.core")
            result = self.model.generate(
                mx.array(samples),
                language="en",
                transcript_mode=settings["transcript_mode"],
                max_tokens=1024,
            )
            text = getattr(result, "text", result)
            return (text if isinstance(text, str) else str(text)).strip()

    candidate = module.Candidate("nano-c2")
    candidate.nano = ConfiguredNano()
    if not settings["formatter"]:
        # Dedicated process only. Retain the exact c2 loop detection and fallback,
        # bypassing its text formatter for each recognized chunk.
        runtime.nano_format.format_text = lambda text: (text, [])
    candidate.label = name
    candidate.identity.update(
        arm=name,
        candidate=name,
        search_settings=dict(settings, max_tokens=1024, greedy=True),
    )
    return candidate


def beam_variant(module):
    runtime = module.R
    if not runtime.MAC:
        raise ValueError("Parakeet beam search requires the evaluated Mac runtime")
    candidate = runtime.Arm("v3")
    recognise = candidate.v3.engine._recognise

    def careful(samples, *, words=False, careful=False):
        return recognise(samples, words=words, careful=True)

    candidate.v3.engine._recognise = careful
    candidate.identity.update(arm="v3-beam", search_settings={"decoding": "beam", "beam_size": 5})
    return candidate


def register(module):
    """Register search variants without replacing either historical baseline."""
    module.R.base.ARMS["v3-beam"] = lambda: beam_variant(module)
    for name in NANO_SETTINGS:
        module.R.base.ARMS[name] = lambda name=name: nano_variant(module, name)


def validate_cases(path):
    cases = [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
    if not cases:
        raise ValueError("An inference batch must contain cases")
    ids = set()
    for row in cases:
        case_id = row.get("id")
        if not isinstance(case_id, str) or not case_id or case_id in ids:
            raise ValueError("Expected unique nonempty case IDs")
        ids.add(case_id)
        audio = Path(row["audio"])
        duration = row["duration"]
        if not audio.is_absolute() or not audio.is_file():
            raise ValueError("Expected absolute paths to existing audio")
        if (
            isinstance(duration, bool)
            or not isinstance(duration, (int, float))
            or not math.isfinite(duration)
            or duration <= 0
        ):
            raise ValueError("Expected positive finite audio durations")
    return len(cases)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("experiment_root", type=Path)
    parser.add_argument("engine", choices=ENGINES)
    parser.add_argument("cases", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--timing", action="store_true")
    args = parser.parse_args(argv)
    for path in (args.experiment_root, args.cases, args.output):
        if not path.is_absolute():
            parser.error("Use absolute experiment, case and output paths")
    if args.output.exists():
        parser.error("Use a fresh prediction output")
    try:
        validate_cases(args.cases)
    except (KeyError, TypeError, OSError, ValueError):
        parser.error("Cases must have unique IDs, existing absolute audio and valid durations")
    exp = args.experiment_root.resolve()
    repo = Path(__file__).resolve().parents[2]
    configure_environment(exp, repo)
    harness = exp / "run13-nano-c2/harness"
    sys.path.insert(0, str(harness))
    try:
        module = importlib.import_module("run13_arm")
        register(module)
        sys.argv = [str(harness / "run13_arm.py"), args.engine, str(args.cases), str(args.output)]
        if args.timing:
            sys.argv.append("--timing")
        result = module.R.base.main()
        # Record provenance alongside the native runner's complete summary. Do
        # not alter any rows, decoded text, identities or timing measurements.
        lines = args.output.read_text().splitlines()
        final = json.loads(lines[-1])
        final["summary"]["search_harness"] = {
            "sha256": file_hash(Path(__file__).resolve()),
            "run13_sha256": file_hash(harness / "run13_arm.py"),
        }
        lines[-1] = json.dumps(final)
        args.output.write_text("\n".join(lines) + "\n")
        return result
    except Exception:
        # The native runner preserves detailed failures in the private output.
        print("Inference process failed. Check the private prediction output.", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
