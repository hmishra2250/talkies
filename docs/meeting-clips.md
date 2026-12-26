# Keep a recorded passage

`talkies clip` makes a local folder containing the sound of a selected passage, its timed
transcript and subtitles. Nothing is sent anywhere.

Find the meeting's ID in `talkies history --help` and `talkies history`. The times are seconds
from the start of its retained recording. For example, to keep 1 minute 30 seconds through
2 minutes 15 seconds of meeting 42, run the following command.

```sh
talkies clip 42 ~/Desktop/client-decision --start 90 --end 135
```

The destination must be a new folder whose parent exists. Talkies never replaces an existing
folder or file. The folder contains three files, which only you can read until you allow others.

- `clip.wav` has only the selected recording samples.
- `transcript.md` identifies the original meeting and selected range. Its timestamps refer to
  the original recording.
- `clip.srt` has subtitles timed from the beginning of the clip.

Only transcript lines wholly inside the selected range are included. A line crossing either
boundary is omitted because Talkies cannot reliably determine which of its words are inside.
Widen the range if you need that line. The audio can contain speech omitted from the transcript,
so listen before sharing. Meeting summaries, personal notes and other transcript lines are left
out of the export.

A private meeting needs `--include-private` for this explicit local export. Its copy can be read
by anyone who can access the destination. Discarded and failed recordings cannot be exported.
The command needs retained audio and matching timed lines. An expired or deleted recording, or
text edited without matching times, cannot supply a clip. If the meeting changes while the
export is written, Talkies removes the new folder and asks you to select the passage again.

This first version supports retained PCM WAV audio, including the recordings Talkies creates.
Compressed audio imported from another app must be converted to WAV before importing it as a
new meeting. It does not export a video track, upload clips or create public links.
