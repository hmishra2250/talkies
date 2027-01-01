# Cohere speech models for dictation

Set **Language** to **English** in setup or open **Speech model** in Settings on
a Mac or Preferences on Linux. Choose a model and review the size before selecting
**Download and use**. For a complete local copy, choose **Use this model**.
Switch back to **Automatic** at any time.

| Experimental choice | Model files | Platforms | When to try it |
| --- | ---: | --- | --- |
| Cohere Nano · native 4-bit | 335 MB | Apple silicon, Linux x86-64 or ARM64 | A small download, especially on a CPU-only Linux computer |
| Cohere Nano 4-bit | 367 MB | Apple silicon | Short dictations with an extra check for vocabulary spellings |
| Cohere Large 4-bit | 1.63 GB | Apple silicon | English prose when you have room for a larger download. Check exact spellings and code separately |

On a new install on a Mac, **Automatic** picks Cohere Nano 4-bit for English dictation
([when](guide.md#english-dictation-on-mac-and-linux)). It never picks the other two. Meetings and voice notes use a separate model,
normally Parakeet v3. Keep it installed if you use those features. If a Cohere
model cannot load, Talkies can fall back to an installed Parakeet or Whisper model.
The speech panel shows the active model.

## Native Nano

English works without the language beta. For German, French, Spanish, Italian, Portuguese,
Dutch or Polish, enable **Try seven more languages with native Nano** in Settings, then
select the language and **Cohere Nano · native 4-bit**. Only new dictations use this choice.
The beta skips English-specific formatting. Try names and numbers before relying on it.
The two MLX models remain English-only. Selecting **Automatic** returns to normal selection.

Talkies downloads one [Q4_K_M weight file](https://huggingface.co/handy-computer/cohere-transcribe-2.0-nano-gguf)
from Hugging Face. The packaged Mac app includes a signed Metal runtime. Linux and
Mac source installations use the pinned [transcribe.cpp 0.6.0 release](https://github.com/handy-computer/transcribe.cpp/releases/tag/v0.6.0)
from GitHub. Allow about 10 MB for the Mac runtime, 55 MB for Linux ARM64 or
67 MB for Linux x86-64 on disk. Linux uses the CPU and needs glibc 2.27 or newer
and a compatible libstdc++. This option requires no MLX or uv installation.

This engine has no acoustic vocabulary hints or word timestamps. Talkies still
applies its normal text cleanup. The first dictation can take several seconds
while the local worker loads. Digital silence produces no text. If the recognizer
gets stuck repeating words, Talkies retries that piece with the local Parakeet v3
model. If recovery fails, it reports an error so you can try another model.

## MLX Nano and Large

These choices share an MLX runtime on Apple silicon. The first download installs
about 540 MB from PyPI using [uv](https://docs.astral.sh/uv/). Model files come
from pinned Hugging Face conversions.

## Terminal downloads

Choose one command, then select the corresponding model in the speech panel.
Talkies verifies the 4-bit weight file before loading it. If verification fails,
request the download again to replace damaged weights.

```sh
talkies download-model cohere-transcribe-2.0-nano-gguf
talkies download-model cohere-transcribe-2.0-nano-4bit
talkies download-model cohere-transcribe-2.0-4bit
```

## Developer override for the original Nano option

The original `cohere-transcribe-2.0-nano` identifier still downloads the full-size
Nano weights. Its local override applies only to that identifier. The three options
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
