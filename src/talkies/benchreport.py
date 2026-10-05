"""Turn a schema-2 benchmark report into Markdown or a text-free summary."""

from __future__ import annotations

from typing import Any

SUMMARY_FIELDS = (
    "accuracy",
    "by_reference_source",
    "by_bucket",
    "audio_seconds",
    "compute_seconds",
    "real_time_factor",
    "speed_x_real_time",
    "short_clip_latency_p50",
    "short_clip_latency_p95",
    "empty_outputs",
    "gpu_joules_per_audio_minute",
    "battery_joules_per_audio_minute",
)


def summary(report: dict[str, Any]) -> dict[str, Any]:
    """The report without transcripts or audio paths, safe to commit."""

    rows = []
    for row in report["results"]:
        before = row.get("conditions", {}).get("before", {})
        rows.append(
            {
                "key": row["key"],
                "spec": row["spec"],
                "tags": row.get("tags", []),
                "status": row["status"],
                "error": row.get("error"),
                "load_seconds": row.get("load_seconds"),
                "first_inference_seconds": row.get("first_inference_seconds"),
                "resources": row.get("resources"),
                "summary": {
                    key: value
                    for key, value in (row.get("summary") or {}).items()
                    if key in SUMMARY_FIELDS
                },
                "provenance": row.get("provenance"),
                "power": _power(before),
            }
        )
    return {
        "schema_version": report["schema_version"],
        "kind": "talkies-benchmark-summary",
        "started_at": report["started_at"],
        "finished_at": report.get("finished_at"),
        "set": report["set"],
        "options": report["options"],
        "code": {key: value for key, value in report["code"].items() if key != "source"},
        "libraries": report["libraries"],
        "machine": {
            key: value
            for key, value in report["machine"].items()
            if key not in {"hostname", "python_executable"}
        },
        "results": rows,
    }


def markdown(report: dict[str, Any]) -> str:
    machine = report["machine"]
    gpus = ", ".join(gpu["name"] for gpu in machine.get("gpus", [])) or "none"
    code = report["code"]
    set_info = report["set"]
    lines = [
        f"# Talkies benchmark, {report['started_at']}",
        "",
        f"- **Machine:** {machine.get('cpu_model')} ({machine.get('logical_cpus')} threads), "
        f"{machine.get('memory_total_mb')} MB RAM, GPU: {gpus}, {machine.get('distro')}, "
        f"kernel {machine.get('kernel')}",
        f"- **Code:** {code.get('branch')} @ {str(code.get('commit'))[:12]}"
        f"{' (uncommitted changes)' if code.get('dirty') else ''}",
        "- **Libraries:** "
        + ", ".join(
            f"{name} {version}" for name, version in report["libraries"].items() if version
        ),
        f"- **Set:** `{set_info['set_id']}`, {set_info['clips']} clips, "
        f"{set_info['audio_seconds'] / 60:.1f} min of audio, references: "
        + ", ".join(f"{count} {source}" for source, count in set_info["references"].items()),
        "",
        "WER is word error rate (lower is better). *Jargon miss* is the share of ticket ids, "
        "numbers and acronyms in the reference that the model got wrong. Speed is audio "
        "seconds per compute second. Memory and energy cover the inference phase only.",
        "",
        "| Configuration | WER (human ref) | WER (model ref) | Jargon miss | Speed | "
        "Short p50 / p95 s | Load s | Peak RAM MB | Peak VRAM MB | GPU J/min | "
        "Battery J/min | Power |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for row in report["results"]:
        if row["status"] != "ok":
            lines.append(f"| `{row['key']}` | failed: {row.get('error')} |||||||||||")
            continue
        result = row.get("summary", {})
        sources = result.get("by_reference_source", {})
        human = sources.get("human", {}).get("wer")
        model = next(
            (value.get("wer") for key, value in sources.items() if key.startswith("model")), None
        )
        inference = row.get("resources", {}).get("inference", {})
        power = _power(row.get("conditions", {}).get("before", {}))
        lines.append(
            "| `{key}` | {human} | {model} | {jargon} | {speed}x | {p50} / {p95} | {load} | "
            "{ram} | {vram} | {gpu_j} | {bat_j} | {power} |".format(
                key=row["key"],
                human=_percent(human),
                model=_percent(model),
                jargon=_percent(result.get("accuracy", {}).get("jargon_miss_rate")),
                speed=result.get("speed_x_real_time"),
                p50=result.get("short_clip_latency_p50"),
                p95=result.get("short_clip_latency_p95"),
                load=row.get("load_seconds"),
                ram=inference.get("peak_rss_mb"),
                vram=inference.get("peak_gpu_mb") if inference.get("peak_gpu_mb") else "–",
                gpu_j=result.get("gpu_joules_per_audio_minute") or "–",
                bat_j=result.get("battery_joules_per_audio_minute") or "–",
                power=f"{'AC' if power['on_ac'] else 'battery'} {power['battery_pct']}%, "
                f"{power['profile']}",
            )
        )
    return "\n".join(lines) + "\n"


def _power(snapshot: dict[str, Any]) -> dict[str, Any]:
    return {
        "on_ac": snapshot.get("on_ac"),
        "battery_pct": snapshot.get("battery_pct"),
        "profile": snapshot.get("power_profile"),
        "gpu_runtime_status": (snapshot.get("gpu") or {}).get("runtime_status"),
    }


def _percent(value: float | None) -> str:
    return "–" if value is None else f"{value * 100:.1f}%"
