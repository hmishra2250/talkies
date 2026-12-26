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

Choose exactly one saved id or `--latest`. Latest means the newest eligible dictation in
history order. Private, imported, cancelled, failed, empty, meeting and voice-note rows are
excluded. Malformed privacy metadata is excluded too. An ineligible or missing id exits 1
and prints an explanation to standard error; invalid arguments exit 2. Nothing is printed
to standard output on those failures. A failed paste with a final saved transcript remains
eligible. This is an on-demand handoff; it does not watch or automatically process recordings.

For shell pipelines, enable `set -o pipefail` if your shell should report Talkies' exit status
when no eligible text is available. A formatter that needs input should also reject empty stdin.
