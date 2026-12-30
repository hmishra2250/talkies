# Compare one test recording with AssemblyAI

Use a separate English WAV and an accurate UTF-8 reference transcript. Choose a test
recording you have permission to share. Keep production dictations and meetings in Talkies.

## Run locally first

Use an installed model. Omit `--local-model` to let Talkies select one.

```sh
talkies compare-cloud clip.wav --reference reference.txt --local-model cohere-transcribe-2.0-nano-gguf
```

This prints JSON with `cloud` set to `null`. The command accepts 80 milliseconds to 120 seconds
of mono or stereo 16-bit PCM WAV at 8–48 kHz, up to 24 MiB. The reference can contain up to
2,048 words and 32,000 bytes. Use a regular file outside Talkies folders. The command rejects
symbolic links to the recording, hard-linked files and audio it finds in History, including
imported recordings. It cannot identify an independent copy of a private recording.

## Optional paid comparison

Set `ASSEMBLYAI_API_KEY` in the command's environment using your secret manager. Keep keys
out of shell history and reports. **Never send anything** in Privacy blocks the upload.
Only the full `--send-to-assemblyai` flag authorizes a request for this one recording.
The separate `talkies benchmark --online` option only permits model downloads.

```sh
talkies compare-cloud clip.wav --reference reference.txt --local-model cohere-transcribe-2.0-nano-gguf --send-to-assemblyai
```

After successful local recognition, Talkies sends the same audio samples to AssemblyAI EU.
It removes WAV metadata and keeps the original filename and reference on your computer.
Spoken information stays in the audio. The provider can bill you and retain data. This
command leaves your usual dictation, meeting and voice note settings alone.

| Option | Processing | Base price per audio hour |
| --- | --- | ---: |
| `--cloud-model assemblyai-stt-3-7` (default) | Asynchronous job | $0.21 |
| `--cloud-model universal-3-6-pro` | Synchronous request | $0.30 |

[Check current prices](https://www.assemblyai.com/pricing) and your account's
[data controls](https://www.assemblyai.com/docs/data-controls) before sending audio.
These rates were checked on 31 December 2026.

For an asynchronous job, Talkies tries to [delete the job](https://www.assemblyai.com/docs/pre-recorded-audio/api-reference/transcripts/delete)
after processing, including on failure when it has a job ID. If deletion is unconfirmed,
the command exits unsuccessfully. Check your provider account before retrying. An interrupted
upload can leave data there even if no job ID came back. Synchronous requests have no
delete step. Neither route promises zero retention. See the provider's
[retention terms](https://www.assemblyai.com/docs/data-retention-and-model-training).

## Read the result

- Multiply `wer` by 100 for normalized word error percentage. `raw_wer` uses the original words.
  Lower is better. Check important names, commands and numbers separately.
- `load_seconds` and `recognition_seconds` describe local work. The provider's
  `request_and_cleanup_seconds` includes network time, waiting and any deletion request.
  These are different from the delay between releasing the talk key and seeing text appear.
- The JSON omits recognized text by default. Add `--show-text` only when it is safe to
  show transcripts in the terminal or save them in a report.
