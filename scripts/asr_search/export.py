"""Export aggregate results and versioned research profiles. No transcripts or audio."""

import csv
import json

from batch import BASES, DOC, ROOT, r
from search import family
from supplement import audit


def records():
    selection = r.read_json(ROOT / "selection.json")
    public = r.read_json(ROOT / "public.json")
    choices = selection["finalists"]
    yield (
        "screen",
        [trial for base in BASES for trial in r.read_json(ROOT / f"screen-{base}.json")["trials"]],
    )
    yield "development", selection["trials"]
    for base in BASES:
        result = public["results"][base]
        yield (
            "public",
            [
                dict(
                    result["trial"],
                    **{k: choices[base][k] for k in ("id", "engine", "audio", "rule")},
                    reject=result["blocked"],
                )
            ],
        )


def export(dest=DOC):
    selection = r.read_json(ROOT / "selection.json")
    public = r.read_json(ROOT / "public.json")
    choices = selection["finalists"]
    config = {"release": False, "default_changed": False, "profiles": {}}
    for base, t in choices.items():
        config["profiles"][base] = {k: t[k] for k in ("id", "engine", "audio", "rule")}
        config["profiles"][base]["public_blockers"] = public["results"][base]["blocked"]
    (dest / "profiles.json").write_text(json.dumps(config, indent=2) + "\n")
    fields = [
        "stage",
        "id",
        "engine",
        "audio",
        "rule",
        "errors",
        "words",
        "wer",
        "better",
        "worse",
        "terms",
        "gained",
        "lost",
        "new_critical",
        "new_blank",
        "d2_edits",
        "unsupported",
        "new_false_speech",
        "p50_ms",
        "p95_ms",
        "load_s",
        "peak_mb",
        "decision",
    ]
    with (dest / "trials.csv").open("w", newline="") as f:
        writer = csv.DictWriter(f, fields, lineterminator="\n")
        writer.writeheader()
        for stage, items in records():
            for t in items:
                decision = "reject " + "+".join(t["reject"]) if t["reject"] else "eligible"
                if stage == "development" and t["id"] == choices[family(t["engine"])]["id"]:
                    decision = "selected"
                writer.writerow(
                    dict({k: t.get(k, "") for k in fields}, stage=stage, decision=decision)
                )
    result = {"public": public, "vocabulary": selection["provenance"], "code": selection["code"]}
    result["additional_review"] = audit()
    result["level"] = r.read_json(ROOT / "level/summary.json")
    for name in ("adapter", "robust"):
        result[name] = r.read_json(ROOT / name / "summary.json")
    text = json.dumps(result, indent=2, sort_keys=True, allow_nan=False)
    if any(
        marker in text
        for marker in (
            "/Users/",
            "/home/",
            "@gmail",
            "file://",
            '"reference":',
            '"text":',
            '"audio":',
        )
    ):
        raise ValueError("Inspect unexpected private metadata")
    (dest / "evidence.json").write_text(text + "\n")


if __name__ == "__main__":
    export()
