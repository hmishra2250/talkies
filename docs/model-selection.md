# Automatic model selection

By default Talkies runs one model (`profile = "fixed"`). The automatic profiles choose a
model for each recording from a **ladder** of tiers, using the machine's power, CPU, GPU
and memory state at the moment recording starts.

```toml
[transcription]
profile = "auto"           # fixed | auto | battery_saver | max_quality
pin_model = ""             # a tier name to always use
battery_idle_timeout_seconds = 30
```

| Profile | Behaviour |
|---|---|
| `fixed` | The configured `model`, as before. A CUDA failure falls back to CPU for ten minutes. |
| `auto` | Best tier that fits, capped on low battery or power-saver mode. |
| `battery_saver` | CPU tiers only. |
| `max_quality` | Ignores battery and power-saver caps; still respects memory limits. |

## The ladder

Tiers are listed cheapest first under `[[ladder]]` in `config.toml`. Each names an engine,
model, device and precision, and what it needs:

```toml
[[ladder]]
name = "gpu-best"
model = "large-v3-turbo"
device = "cuda"
compute_type = "int8_float16"
need_vram_mb = 1700
need_ram_mb = 1200
dictation = false      # only for notes and meetings
```

The default ladder's needs come from benchmark measurements (peak plus margin) on the
reference machine; re-run `talkies benchmark` and adjust them for yours.

## How a tier is chosen

At recording start Talkies reads, cheaply and without background polling:

- AC or battery, battery level and the OS power profile;
- available RAM and memory/CPU pressure (Linux PSI);
- CPU throttle counters;
- the NVIDIA GPU's runtime power state from sysfs, and only if it is already awake, its
  free memory and throttle reasons through NVML. Querying a suspended GPU would wake it.

Rules, in order: a pinned tier wins; dictation only uses tiers marked for dictation;
battery at or below 30 % (released above 40 %) or a power-saver profile on battery caps the
choice to CPU tiers; tiers whose VRAM or RAM need (plus a margin) does not fit are skipped;
a tier that ran out of GPU memory in the last ten minutes is skipped; hardware throttling
drops one tier. Downgrades apply immediately; upgrades need two good readings at least
20 s apart, so the model does not flip between recordings.

Before transcribing, the plan is re-checked and may only move down. If the chosen tier
fails (for example CUDA out of memory), the next cheaper tier runs, so the recording is
never lost.

On battery the model is released after `battery_idle_timeout_seconds`, so a GPU model
lets the GPU suspend sooner.

## Seeing and undoing a held-back choice

Each transcript stores the plan: the tier chosen, the tier the profile wanted, the tier
actually used, the constraints (for example *on battery, 18 %*, cleared by *plug in*) and a
resource summary. The dashboard header shows the current plan; transcripts made below the
wanted tier carry an **Improvable** badge and a **Re-transcribe with …** button.
