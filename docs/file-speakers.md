# Speaker labels for audio and video files

Add `--speakers` to a file transcription to tell its voices apart with the local meeting models.

```sh
talkies download-model voices
talkies transcribe interview.wav --speakers --output interview.srt
talkies transcribe interview.mp4 --speakers --format json --output interview.json
```

The switch works with TXT, SRT, VTT and JSON. TXT and subtitle exports show speaker names when more than one voice is found. JSON adds `voice` and `speaker` to each timed segment. IDs and labels such as `them-1` and `Speaker 1` belong to that file. They do not identify a person across files. Voiceprints are excluded from the output.

The configured speaker separation method is used. The speaker models must already be downloaded. If they are missing or separation fails, the command reports the problem and returns a failure for that file. An existing output is kept. The temporary decoded audio is removed when processing finishes or fails. The command does not add the file to History.

When the speech model provides word times, a sentence can be divided at a speaker change using the same rules as a meeting. Without word times, the recognizer's segments stay whole and receive the voice heard most over each segment. A tied or unsupported attribution is `Unknown` in JSON. Overlapping voices and very short turns can be misassigned. Check the audio before relying on a speaker label. Subtitle cue times are split for readability and do not provide additional acoustic precision.

Omit `--speakers` to keep the usual file transcription and its existing JSON fields.
