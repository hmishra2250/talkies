# Personal formatters

Use an explicit terminal command to pass a completed dictation to your own text formatter:

```sh
talkies format --latest | my-formatter
talkies format 123 | python ~/scripts/format-dictation.py
```

The formatter reads standard input and writes its result to standard output. Talkies prints
only final cleaned text, followed by a newline. It never invokes your script, edits the saved
transcript, pastes, changes the clipboard, starts the daemon, or contacts a model. Your command
controls what happens to the text after it leaves Talkies; use a trusted local formatter when
it should stay on your computer.

Choose exactly one saved id, `--latest`, or `--follow`. Latest means the newest eligible dictation in
history order. Private, imported, cancelled, failed, empty, meeting and voice-note rows are
excluded. Malformed privacy metadata is excluded too. An ineligible or missing id exits 1
and prints an explanation to standard error; invalid arguments exit 2. Nothing is printed
to standard output on those failures. A failed paste with a final saved transcript remains
eligible. The ordinary commands are on-demand handoffs.

For shell pipelines, enable `set -o pipefail` if your shell should report Talkies' exit status
when no eligible text is available. A formatter that needs input should also reject empty stdin.

## Follow new dictations

```sh
talkies format --follow | my-json-lines-formatter
```

This explicitly watches the local database every half second and emits one JSON object per
line, for example `{"id": 124, "text": "Finished text."}`. Newlines inside dictation text
are JSON-escaped. It does not replay records that existed when the watcher started. New
records that finish later are included once they become eligible, and each id emits once
per watcher session. Edits to an already emitted dictation do not emit again. The same
privacy, source and completion checks apply on every poll. While History is busy, new ones wait
for the next poll. Stop with Ctrl-C; closing the
receiving pipe also ends the watcher cleanly. No recording daemon is started.
