# Transcribe or compare a single WAV with a speech API

**Normal dictation, file imports and `talkies transcribe` stay local.** For an occasional
remote transcript, use a separate WAV you have permission to send. Talkies never switches to
an API when a local model fails. These experimental commands run in Terminal. In Help, search
for the provider and copy its command. Add a space and drag in the WAV before pressing Return.

## Get text without installing a local model

Choose one provider below. Set only its credentials in your command environment using your
secret manager. Keep keys out of command arguments, terminal history, tickets and reports.
Each example sends audio to the named service immediately and may incur charges.

| Choose one | Environment variables | Default model | Optional `--cloud-model` |
| --- | --- | --- | --- |
| `--send-to-cloudflare` | `CLOUDFLARE_ACCOUNT_ID` and `CLOUDFLARE_API_TOKEN` | `@cf/openai/whisper` | `@cf/openai/whisper-large-v3-turbo` |
| `--send-to-groq` | `GROQ_API_KEY` | `whisper-large-v3-turbo` | |
| `--send-to-assemblyai` | `ASSEMBLYAI_API_KEY` | `assemblyai-stt-3-7` | `universal-3-6-pro` |

```sh
talkies transcribe-cloud clip.wav --send-to-cloudflare
```

The transcript prints in the terminal. Use `--format json` for text and timing in a script.
Cloudflare also supports `--format vtt` when it returns subtitle cues. A missing VTT produces
an error after processing. There is no automatic retry or transfer to another provider.

## Compare against a local model

Use an English WAV and an accurate UTF-8 reference transcript. Use an installed model or omit
`--local-model` to let Talkies select one. This example keeps everything on your computer.

```sh
talkies compare-cloud clip.wav --reference reference.txt --local-model cohere-transcribe-2.0-nano-gguf
```

This prints JSON with `cloud` set to `null`. Both commands accept 80 milliseconds to 120 seconds
of mono or stereo 16-bit PCM WAV at 8–48 kHz, up to 24 MiB. The reference can contain up to
2,048 words and 32,000 bytes. Use a regular file outside Talkies folders. The command rejects
symbolic links to the recording, hard-linked files and audio it finds in History, including
imported recordings. Talkies stops if it detects the file has changed before upload. It cannot
identify an independent copy of a private recording.

Add one full provider flag to request a comparison. For example, the next command also
sends audio to Groq, but only after successful local recognition.

```sh
talkies compare-cloud clip.wav --reference reference.txt --send-to-groq
```

## Privacy and costs

**Never send anything** in Privacy blocks every upload. Naming a cloud model alone cannot
authorize a transfer. The separate `talkies benchmark --online` option permits model downloads
only. Talkies sends the audio samples and strips WAV metadata. The original filename and
reference transcript stay local. The sound itself can reveal names or other sensitive details.
Settings → Privacy records the destination. No provider credentials are saved by these commands.

Published base rates on 31 December 2026 exclude taxes, subscription fees and add-ons.
Check your account before sending.

- **Cloudflare Workers AI** includes 10,000 neurons shared per account per day. If used only for
  Whisper, that gives about 243 audio minutes a day. The quota resets daily. Paid inference at
  [Whisper's published rate](https://developers.cloudflare.com/workers-ai/models/whisper/)
  costs $0.000453 per minute, or $0.000513 for
  [Turbo](https://developers.cloudflare.com/workers-ai/models/whisper-large-v3-turbo/).
  Use a [scoped Workers AI token](https://developers.cloudflare.com/workers-ai/get-started/rest-api/).
  Cloudflare describes direct stateless inference as zero retention for content. Operational
  metadata and legal exceptions remain. Check [data handling](https://developers.cloudflare.com/workers-ai/platform/data-usage/)
  and [quota and pricing](https://developers.cloudflare.com/workers-ai/platform/pricing/).
- **Groq Whisper Large V3 Turbo** costs [$0.04 per audio hour](https://console.groq.com/docs/speech-to-text)
  with a ten-second billing minimum per request. Check [Groq data controls](https://console.groq.com/docs/your-data)
  for account-level retention options.
- **AssemblyAI EU** uses English for both commands. It costs [$0.21 per audio hour](https://www.assemblyai.com/pricing)
  for asynchronous 3.7 or $0.30 for synchronous 3.6 Pro. Check your account's
  [data controls](https://www.assemblyai.com/docs/data-controls).

### AssemblyAI cleanup

For an asynchronous job, Talkies tries to [delete the job](https://www.assemblyai.com/docs/pre-recorded-audio/api-reference/transcripts/delete)
after processing, including on failure when it has a job ID. If deletion is unconfirmed,
the command exits unsuccessfully. Check your provider account before retrying. An interrupted
upload can leave data there even if no job ID came back. Synchronous requests have no
delete step. Neither route promises zero retention. See the provider's
[retention terms](https://www.assemblyai.com/docs/data-retention-and-model-training).

## Read a comparison result

- Multiply `wer` by 100 for normalized word error percentage. `raw_wer` uses the original words.
  Lower is better. Check important names, commands and numbers separately.
- `load_seconds` and `recognition_seconds` describe local work. The provider's
  `request_and_cleanup_seconds` includes network time, waiting and any deletion request.
  These are different from the delay between releasing the talk key and seeing text appear.
- The JSON omits recognized text by default. Add `--show-text` only when it is safe to
  show transcripts in the terminal or save them in a report.
