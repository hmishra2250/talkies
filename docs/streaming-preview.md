# Streaming live words

On Apple silicon with Parakeet, Settings offers **Uses streaming for live words (experimental)**.
Turn on **Shows words as you speak** as well. With both switches on, the pill shows a cached
recognizer's draft while you talk. Other speech models use the usual live words.

The experiment processes new audio as it arrives. Drafts can miss words, especially around
interruptions. When you stop, Talkies still uses its normal recognition and vocabulary checks.
The draft is never pasted, saved in History or returned through MCP. This setting makes no
promise that the final paste will be faster. Turn it off to restore the usual live words.

The preview uses the existing local model. It downloads nothing, creates no extra recording and
sends nothing to a provider. It starts only when live words and the on-screen pill are enabled.
A preview failure leaves the final recognition path in place.

## Check the preview on a Mac

On an Apple silicon Mac with Parakeet v3 already cached, run the service check offline.

```sh
TALKIES_TEST_MLX_STREAM=1 uv run --no-sync python -m pytest tests/test_streaming.py
```

This exercises the installed MLX backend with two bundled speech clips and an isolated
Talkies profile. For each clip it waits for a nonempty preview and checks that exactly one
delivery matches the saved final transcript, including the opening and closing words.
Capture and delivery use test doubles. Check microphone access, the shortcut, the visible
pill and the destination app separately on the packaged build.
