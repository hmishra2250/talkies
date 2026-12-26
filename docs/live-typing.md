# Streaming a draft

`talkies draft` shows words from the voice note you are currently recording. It is an explicit local preview for reading or piping into a tool that understands replaceable drafts.

Start a voice note from Talkies or with `talkies note`. In a terminal, run the viewer.

```sh
talkies draft
```

The viewer prints one JSON object per changed snapshot. `committed` contains the complete text of the chunks heard so far. `provisional` contains the current replaceable hypothesis after those chunks. A consumer should replace its earlier snapshot with the new snapshot. Appending every object’s text would repeat words and preserve incorrect guesses. The saved transcript can differ after the final pass.

```json
{"event":"snapshot","started_at":"2026-12-26T21:00:00+05:30","committed":"Send the draft.","provisional":"Tomorrow morning","paused":false}
```

Use `talkies draft --once` for a single snapshot. The viewer binds to the note first shown. It prints an `ended` event and closes when that note ends or another recording takes its place. It never follows the next recording automatically. Errors go to standard error. Captured control characters are escaped in JSON.

Press Ctrl+C to close the view. The note keeps recording. Stop or cancel the note using Talkies’ existing controls. The viewer does not change the clipboard, inject keyboard events, paste into an application, open a model or stop a recording. Closing it does not change any text, so there is no separate text undo operation.

Live transcription must be enabled before the note starts, with a compatible sample-based engine at 16 kHz. The viewer asks twice a second for updates. Note transcription runs on its existing worker, usually checking new sound every two seconds. Partial recognition has a time budget and only runs while a display lease is active. After the viewer closes, its lease expires within five seconds. Faster or slower hardware can change how quickly words appear.

The preview does not enter the saved transcript or an assistant’s stable meeting context. The CLI prints it only because you invoked the viewer. A terminal may retain scrollback, and a shell redirect or program receiving stdout can retain the words. The voice note’s normal storage, privacy and processing settings still apply to the recording itself.

This workflow provides streaming draft snapshots. It does not type directly into other applications or provide a graphical editor. Automatic insertion of provisional words into arbitrary fields remains unavailable because focus changes and edits to unsaved text require stronger checks before any replacement.
