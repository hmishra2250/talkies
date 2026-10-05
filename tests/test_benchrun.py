import json
from importlib import resources
from pathlib import Path

from talkies import benchrun
from talkies.benchreport import markdown, summary
from talkies.benchrun import aligned_matches, load_matrix, score_clip, summarise
from talkies.engines import ModelSpec


def test_score_clip_counts_missed_jargon() -> None:
    score = score_clip("Move ZPM-357 to QA today", "move zpm 375 to qa today")
    assert score["words"] == 6
    assert score["errors"] == 1
    assert score["jargon_words"] == 3  # zpm, 357, qa
    assert score["jargon_missed"] == 1


def test_aligned_matches_marks_exact_alignment() -> None:
    assert aligned_matches(["a", "b", "c"], ["a", "x", "c"]) == {0, 2}
    assert aligned_matches(["a", "b"], []) == set()


def test_summarise_splits_reference_sources_and_latency() -> None:
    rows = [
        {"bucket": "short", "seconds": 5, "elapsed_seconds": 0.1, "reference_source": "human",
         "hypothesis": "a", "score": {"words": 10, "errors": 1, "jargon_words": 2,
                                       "jargon_missed": 1}},
        {"bucket": "long", "seconds": 55, "elapsed_seconds": 1.0,
         "reference_source": "model:large-v3", "hypothesis": "",
         "score": {"words": 10, "errors": 3, "jargon_words": 0, "jargon_missed": 0}},
    ]
    result = summarise(rows)
    assert result["accuracy"]["wer"] == 0.2
    assert result["by_reference_source"]["human"]["wer"] == 0.1
    assert result["by_reference_source"]["model:large-v3"]["wer"] == 0.3
    assert result["accuracy"]["jargon_miss_rate"] == 0.5
    assert result["speed_x_real_time"] == 54.5
    assert result["short_clip_latency_p50"] == 0.1
    assert result["empty_outputs"] == 1


def test_packaged_matrix_is_valid_and_filters_by_tag() -> None:
    path = Path(str(resources.files("talkies") / "benchmark-matrix.toml"))
    everything = load_matrix(path)
    assert len(everything) >= 20
    assert {entry.spec.engine for entry in everything} == {"faster-whisper", "sherpa-onnx"}
    quick = load_matrix(path, tags={"quick"})
    assert 0 < len(quick) < len(everything)
    assert all("quick" in entry.tags for entry in quick)


def test_run_benchmark_records_provenance_and_writes_each_row(tmp_path: Path, monkeypatch) -> None:
    from test_benchset import BUCKETS, _store

    from talkies import benchset

    directory = benchset.build_set(_store(tmp_path), buckets=BUCKETS, root=tmp_path / "sets")
    seen = []

    def fake_run_spec(spec, clips, *, options, repeat):
        seen.append((spec.key, len(clips), repeat))
        return {"spec": spec.as_dict(), "key": spec.key, "status": "ok", "clips": [],
                "provenance": {"revision": "abc"}, "conditions": {"before": {}}}

    monkeypatch.setattr(benchrun, "run_spec", fake_run_spec)
    entries = [benchrun.MatrixEntry(ModelSpec("tiny.en"), ("cpu",)),
               benchrun.MatrixEntry(ModelSpec("base.en"), ("cpu",))]
    path = benchrun.run_benchmark(directory, entries, repeat=3, output_dir=tmp_path / "out")
    report = json.loads(path.read_text())
    assert report["schema_version"] == 2
    assert report["set"]["set_id"] == benchset.load_manifest(directory)["set_id"]
    assert report["set"]["references"] == {"none": 4}
    assert report["code"]["commit"] and report["libraries"]["faster-whisper"]
    assert report["machine"]["logical_cpus"]
    assert [row["tags"] for row in report["results"]] == [["cpu"], ["cpu"]]
    assert seen == [(entries[0].spec.key, 4, 3), (entries[1].spec.key, 4, 3)]
    safe = summary(report)
    assert "clips" not in json.dumps(safe["results"])
    assert "hostname" not in safe["machine"]
    assert "source" not in safe["code"]
    assert "tiny.en" in markdown(report)


def test_rescore_uses_current_references_without_rerunning(tmp_path: Path) -> None:
    from test_benchset import BUCKETS, _store

    from talkies import benchset

    directory = benchset.build_set(_store(tmp_path), buckets=BUCKETS, root=tmp_path / "sets")
    manifest = benchset.load_manifest(directory)
    clip = manifest["clips"][0]
    result = tmp_path / "result.json"
    result.write_text(json.dumps({
        "set": {"set_id": manifest["set_id"], "references": {"none": 1}},
        "results": [{"key": "k", "status": "ok", "summary": {"gpu_joules_per_audio_minute": 5},
                     "clips": [{"clip_id": clip["clip_id"], "bucket": clip["bucket"],
                                "seconds": 2.0, "reference_source": "none",
                                "hypothesis": "move zpm 375 to review",
                                "elapsed_seconds": 0.1, "timings": [0.1]}]}],
    }))
    benchset.set_reference(clip, text="Move ZPM-357 to review", source="human", revision="h")
    benchset.write_manifest(directory, manifest)

    report = benchrun.rescore(result, directory)
    row = report["results"][0]
    assert row["clips"][0]["score"]["jargon_missed"] == 1
    assert row["summary"]["by_reference_source"]["human"]["wer"] == 0.2
    assert row["summary"]["gpu_joules_per_audio_minute"] == 5
    assert report["set"]["references"] == {"human": 1}
