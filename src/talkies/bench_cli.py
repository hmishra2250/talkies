"""`talkies benchmark set|download|run|report` (the benchmark-set workflow)."""

from __future__ import annotations

import argparse
import json
import sys
from importlib import resources
from pathlib import Path

from . import benchset
from .benchreport import markdown, summary
from .benchrun import MatrixEntry, load_clips, load_matrix, rescore, run_benchmark, run_spec
from .engines import FASTER_WHISPER, SHERPA_ONNX, DecodeOptions, ModelSpec
from .engines.sherpa_engine import SHERPA_MODELS
from .store import TranscriptStore

COMMANDS = {"set", "download", "run", "report", "rescore"}
DEFAULT_MATRIX = "benchmark-matrix.toml"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="talkies benchmark")
    commands = parser.add_subparsers(dest="command", required=True)

    sets = commands.add_parser("set", help="build and maintain benchmark sets").add_subparsers(
        dest="action", required=True
    )
    build = sets.add_parser("build", help="freeze a stratified set of recordings")
    build.add_argument("--seed", type=int, default=benchset.DEFAULT_SEED)
    draft = sets.add_parser("draft", help="write model draft references for unreviewed clips")
    draft.add_argument("--set", dest="set_id")
    draft.add_argument("--model", default="large-v3")
    draft.add_argument("--device", default="cuda")
    draft.add_argument("--compute-type", default="float16")
    draft.add_argument("--beam-size", type=int, default=5)
    for name, text in (
        ("refresh", "promote dashboard corrections to human references"),
        ("verify", "check every clip still matches its recorded hash"),
        ("show", "print the clips of a set"),
    ):
        sub = sets.add_parser(name, help=text)
        sub.add_argument("--set", dest="set_id")
    sets.add_parser("list", help="list benchmark sets")

    download = commands.add_parser("download", help="download models for offline benchmarking")
    download.add_argument("models", nargs="+")

    run = commands.add_parser("run", help="run the model matrix over a set")
    run.add_argument("--set", dest="set_id")
    run.add_argument("--matrix", type=Path, help="matrix TOML (default: the packaged matrix)")
    run.add_argument("--tag", action="append", help="only run matrix entries with this tag")
    run.add_argument("--bucket", action="append", help="only clips from this duration bucket")
    run.add_argument("--repeat", type=int, default=2, help="runs per clip under 30 s")
    run.add_argument("--output-dir", type=Path)

    again = commands.add_parser("rescore", help="re-score results against current references")
    again.add_argument("result", type=Path)
    again.add_argument("--set", dest="set_id")

    report = commands.add_parser("report", help="render a result file")
    report.add_argument("result", type=Path)
    report.add_argument("--format", choices=["markdown", "summary"], default="markdown")
    return parser


def main(argv: list[str]) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.command == "set":
            return _set(args)
        if args.command == "download":
            return _download(args.models)
        if args.command == "run":
            return _run(args)
        if args.command == "rescore":
            report = rescore(args.result, _set_dir(args.set_id))
            print(f"Re-scored against references: {report['set']['references']}")
            return 0
        return _report(args)
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"talkies: benchmark failed: {exc}", file=sys.stderr)
        return 1


def _set(args: argparse.Namespace) -> int:
    if args.action == "list":
        for item in benchset.list_sets():
            references = ", ".join(f"{n} {s}" for s, n in item["references"].items())
            print(
                f"{item['set_id']}  {item['clips']} clips  {item['audio_seconds'] / 60:.1f} min  "
                f"references: {references}  ({item['path']})"
            )
        return 0
    if args.action == "build":
        directory = benchset.build_set(TranscriptStore(), seed=args.seed)
        manifest = benchset.load_manifest(directory)
        print(f"Built set {manifest['set_id']} with {len(manifest['clips'])} clips: {directory}")
        return 0
    directory = _set_dir(args.set_id)
    if args.action == "verify":
        problems = benchset.verify_set(directory)
        for problem in problems:
            print(problem)
        print("ok" if not problems else f"{len(problems)} problem(s)")
        return 0 if not problems else 1
    if args.action == "refresh":
        changed = benchset.refresh_from_history(directory, TranscriptStore())
        print(f"Updated {changed} human reference(s)")
        return 0
    if args.action == "show":
        for clip in benchset.load_manifest(directory)["clips"]:
            reference = clip["reference"]
            print(
                f"{clip['clip_id']}  #{clip['source']['transcript_id']:<5} {clip['bucket']:<11} "
                f"{clip['duration_seconds']:>7.1f}s  {reference['source']:<16} "
                f"{(reference['text'] or '')[:60]}"
            )
        return 0
    return _draft(directory, args)


def _draft(directory: Path, args: argparse.Namespace) -> int:
    spec = ModelSpec(
        model=args.model,
        engine=FASTER_WHISPER,
        device=args.device,
        compute_type=args.compute_type,
        beam_size=args.beam_size,
    )
    manifest = benchset.load_manifest(directory)
    pending = {
        clip["clip_id"]
        for clip in manifest["clips"]
        if clip["reference"]["source"] != benchset.REFERENCE_HUMAN
    }
    clips = [clip for clip in load_clips(directory) if clip.clip_id in pending]
    print(f"Drafting {len(clips)} reference(s) with {spec.key}…")
    row = run_spec(spec, clips, options=DecodeOptions(), repeat=1)
    if row["status"] != "ok":
        raise RuntimeError(row.get("error") or "draft model failed")
    provenance = row["provenance"]
    revision = f"{provenance['repository']}@{provenance['revision']}"
    texts = {item["clip_id"]: item["hypothesis"] for item in row["clips"]}
    for clip in manifest["clips"]:
        if clip["clip_id"] in texts:
            benchset.set_reference(
                clip,
                text=texts[clip["clip_id"]],
                source=f"{benchset.REFERENCE_MODEL}:{spec.model}",
                revision=revision,
            )
            clip["reference"]["settings"] = spec.as_dict()
    benchset.write_manifest(directory, manifest)
    print(f"Wrote {len(texts)} draft reference(s) from {revision}")
    return 0


def _download(models: list[str]) -> int:
    for name in models:
        if name in SHERPA_MODELS:
            from .engines.sherpa_engine import download

            print(f"{name}: {download(name)}")
        else:
            from faster_whisper.utils import download_model

            print(f"{name}: {download_model(name)}")
    return 0


def _run(args: argparse.Namespace) -> int:
    directory = _set_dir(args.set_id)
    matrix = args.matrix or resources.files("talkies") / DEFAULT_MATRIX
    entries: list[MatrixEntry] = load_matrix(Path(str(matrix)), tags=set(args.tag or []))
    if not entries:
        raise ValueError("No matrix entries match the requested tags")
    sherpa = [entry for entry in entries if entry.spec.engine == SHERPA_ONNX]
    if sherpa:
        try:
            import sherpa_onnx  # noqa: F401
        except ImportError as exc:
            raise RuntimeError(
                "sherpa-onnx entries need the engines extra: talkies-local[engines]"
            ) from exc
    path = run_benchmark(
        directory,
        entries,
        repeat=args.repeat,
        buckets=set(args.bucket) if args.bucket else None,
        output_dir=args.output_dir,
        progress=lambda line: print(line, flush=True),
    )
    print(path)
    report = json.loads(path.read_text(encoding="utf-8"))
    return 0 if all(row["status"] == "ok" for row in report["results"]) else 1


def _report(args: argparse.Namespace) -> int:
    report = json.loads(args.result.read_text(encoding="utf-8"))
    if args.format == "summary":
        print(json.dumps(summary(report), indent=2, sort_keys=True))
    else:
        print(markdown(report), end="")
    return 0


def _set_dir(set_id: str | None) -> Path:
    if set_id:
        directory = benchset.sets_dir() / set_id
        if not (directory / "manifest.json").is_file():
            raise ValueError(f"No benchmark set {set_id}")
        return directory
    directory = benchset.latest_set()
    if directory is None:
        raise ValueError("No benchmark set yet; run `talkies benchmark set build`")
    return directory
