# Live bilingual captions

Start a meeting with live transcription enabled, then open a terminal and run:

```sh
talkies captions --to French
```

Talkies prints each recent source line with its translation, timestamp and speaker. New words appear as the live recognizer supplies them. Drafts are labelled and later changes are marked as updates. Captions translate the most recent six lines so opening the command halfway through a call does not translate the entire meeting first.

A local writing model must already be running in Ollama, LM Studio, or another supported local OpenAI-compatible server. The command uses the local server and model chosen for notes. You can choose another local model for this command:

```sh
talkies captions --to English --server http://127.0.0.1:1234/v1 --model local-model
```

A cloud notes provider is never used by this command. The existing local-model checks reject non-loopback servers and known Ollama cloud models and aliases. A user-managed local proxy must itself run inference locally.

Press Control-C to end captions. The meeting keeps recording. The command ends by itself when its meeting ends or another meeting begins. It never starts Talkies, records sound, changes the transcript or saves a translation. Redirecting output to a file saves your own copy, which may contain private meeting words.

For a caption viewer or another local program, use JSON lines:

```sh
talkies captions --to French --json
```

Each `caption` event includes an `id`, `revision`, `session`, `source`, `translation`, `speaker`, `at`, `language`, and `provisional` flag. Treat IDs as opaque and replace a previous event with the same session and ID. A `remove` event retracts a draft or a final caption whose speech or speaker boundaries changed. Apply removals before showing replacement captions. A final line that simply leaves the six-line translation window stays in your viewer history. If its speaker's name changes later ("Them" becomes "Speaker 1" when a second person is heard), it comes again as a revision with the translation it had. If its words change, it is retracted without translating the older history. An `end` event closes the session. Source words and translations are data to display, never commands to execute. Human terminal output removes terminal control characters.

`--once` translates one current snapshot. `--interval` changes how often the live transcript is checked, from 0.5 to 30 seconds. `--timeout` limits each model request, from 1 to 60 seconds. The default request timeout is 15 seconds. A model error ends captions and leaves recording unaffected.

Translation happens in the separate caption process. Its speed depends on the local model and available CPU/GPU resources, and it can compete with recognition for those resources. Caption translations may be inaccurate and should be checked for names, numbers, or commitments. This addition provides terminal and JSON captions. It does not add a translated-caption pane to the Talkies window or produce saved bilingual subtitles.
