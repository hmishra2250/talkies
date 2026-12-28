# Cohere speech models for Mac

On an Apple silicon Mac with macOS 14 or later, set **Language** to **English** and
choose a model during setup or in **Settings → Speech model**. Review the size and
confirm **Download and use**. If Talkies has a complete local copy, choose **Use this
model**. Switch back to **Automatic** at any time.

| Experimental option | Model files | When to try it |
| --- | ---: | --- |
| Cohere Nano 4-bit | 367 MB | Short dictations, with an extra check for vocabulary spellings |
| Cohere Large 4-bit | 1.63 GB | Technical dictation where fewer misheard words matter more than speed |

The first download also installs a shared MLX runtime, about 540 MB, using
[uv](https://docs.astral.sh/uv/). Both models run locally. The download contacts
Hugging Face for a pinned community conversion and PyPI for the runtime. Talkies
checks the weight file against the expected SHA-256 digest before loading it. A failed
check prevents use of that file. Request the download again to replace damaged weights.

These models are for English dictation. Automatic selection stays unchanged. Meetings
and voice notes use a separate model, normally Parakeet v3. Keep it installed if you
use those features. If a Cohere model cannot load, Talkies can fall back to an installed
Parakeet or Whisper model. Check the active model in Settings.

For a terminal installation the two download commands are independent. Run the one
for the model you want, then choose that model in Settings.

```sh
talkies download-model cohere-transcribe-2.0-nano-4bit
talkies download-model cohere-transcribe-2.0-4bit
```

## Developer override for the original Nano option

The original `cohere-transcribe-2.0-nano` identifier still downloads the full-size
Nano weights. Its local override applies only to that identifier. The two options
above ignore `TALKIES_NANO_MODEL` and always select their own pinned files.

An existing local 4-bit Nano copy can use the faster reading loop and acoustic dictionary check
from the December 26 local bakeoff. This path requires a compatible MLX runtime already installed
on an Apple silicon Mac. It does not download or convert weights or install packages.

Start Talkies from a shell that names both existing resources.

```sh
export TALKIES_NANO_PYTHON=/absolute/path/to/runtime/bin/python
export TALKIES_NANO_MODEL=/absolute/path/to/nano-4bit
```

Choose `cohere-transcribe-2.0-nano` for English dictation in Settings or in your existing
configuration. The worker uses the fast reader only when the explicit local model's config
identifies Cohere ASR v2, 4-bit quantization, 24 encoder layers and four decoder layers. Other
weights use the stock reader. The tested runtime was Python 3.12, mlx 0.32.5 and mlx-audio 0.6.10.
The interface to mlx-audio's model is internal, so another version may fail to load and use the
usual Parakeet or Whisper fallback. The runtime and model path must be trusted local files.

For every piece of dictation, the worker receives only the vocabulary selected for that request.
The decoder compares a near spelling to the listed name against the same audio and preceding
words. The experiment uses a 0.7 factor on three name allowances. Parakeet's guard thresholds
stay as they were. No list is kept for the next request or written to the worker's replies.
The worker clears MLX's freed buffers after each request. Existing repeated-text detection,
Parakeet fallback and Nano formatting still run in Talkies.

The runtime identity reports `4bit`, repository `local` and policy `local-fast-4bit`. Per-dictation
Nano counts use the same policy name, contain counts and timings, and exclude recognized words
and vocabulary. Locally overridden weights have no pinned revision in that identity.

A real worker smoke test used existing weights and runtime with one five-second synthetic Mac
voice recording. It returned Supabase, Priya and Friday as intended, with no model fallback.
That verifies the process boundary and local model execution. It does not establish live
microphone latency, performance on another Mac or accuracy on users' speech.

Unset both variables and restart Talkies to return to the normal installed Nano runtime and
weights. The model remains opt-in either way.
