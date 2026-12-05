# Meetings: notes and a live AI companion

Talkies records meetings without a bot joining the call, transcribes them on this machine
while they happen, and lets the user bring the conversation to their own AI assistant (Claude,
ChatGPT, or a local model) during the meeting, not just after it. Nothing leaves the machine
unless the user sends it, one explicit action at a time.

## What exists

| Piece | Status | Where |
| --- | --- | --- |
| Meeting recording: microphone + speaker output, no bot | Done (BlackHole on macOS, sink monitor on Linux) | `audio.py` |
| Stereo meetings: microphone left, speakers right | Done | `audio.py` |
| Live transcription in pause-aligned chunks, "You"/"Them" by louder channel | Done | `live.py` |
| Fast stop: only the untranscribed tail is processed when a meeting ends | Done | `daemon.py` |
| Meeting note with a labelled, timestamped transcript | Done | `store.write_note` |
| `live_transcript` daemon request (read-only, answered even while busy) | Done | `daemon.py` |
| Local MCP server: live meeting + history tools for Claude Desktop / Claude Code | Done | `mcp.py`, [mcp.md](mcp.md) |
| "Ask about this meeting": ⌃⌘M paste, menu bar Ask Claude/ChatGPT, `talkies context`/`ask` | Done | `companion.py` |
| Meeting detection (Zoom, Teams, Meet, Slack, FaceTime) with a notify prompt | Done | `meetings.py` |
| System audio without BlackHole (Core Audio process taps) | Done | `systap.py`, `native/systap.swift` |
| Live meeting view on the dashboard, with the user's own notes | Planned (phase 5) | |
| Notes + Enhance: the user's bullets expanded from the transcript | Planned (phase 6) | |

Measured on an Apple Silicon Mac with `small.en` on the CPU: live transcription keeps up at
about 7× real time (3.4 s of work for 23 s of conversation), and stopping a meeting only waits
for the last chunk (under a second). The You/Them labels held with the other side audible in
the microphone (speaker bleed at 15%).

## Principles

- **Botless and local.** Audio and transcripts stay on the machine. No account.
- **The user sends, Talkies never does.** Handing context to a cloud assistant is always an
  explicit keypress or click, with the exact text visible first (clipboard, a paste into the
  focused chat box, or a prefilled-but-unsent prompt).
- **Useful during the meeting, not only after.** Live text is the base for everything else:
  the companion, the MCP tools, and quick notes.
- **Graceful fallbacks.** If live transcription fails the whole file is transcribed at the end;
  if detection misses a call the menu bar and the toggle still work.
- **Linux stays first-class.** Every feature names its Linux path (PipeWire/PulseAudio).

## Phases

### 1. Live transcript (done)

`LiveTranscript` follows the WAV ffmpeg is writing. Every 2 s it reads new audio; once 12 s have
gathered it cuts at the quietest 100 ms in the last 4 s (never more than 25 s per chunk), skips
silent chunks, and transcribes the rest with the already-loaded model. Each segment gets a
speaker from the louder channel (ratio 1.6). At stop only the tail is transcribed; the joined
segments become the saved text. Voice notes use the same path in mono, without labels.

Known limits: if the user talks over the other side, the label follows whoever is louder; a
quiet mic plus loud speakers can mislabel. Echo cancellation (macOS voice processing) would
help; so would de-duplicating text heard on both channels.

### 2. Ask about this meeting (done)

The user's core wish: paste the live context into ChatGPT or Claude mid-call.

- **⌃⌘M pastes meeting context** into the focused app (the ChatGPT or Claude chat box), like
  ⌃⌘V pastes the last dictation. The context is a short preamble ("Live transcript of my
  meeting, started 14:02, last 5 minutes; You = me") plus the labelled lines.
- **Menu bar: Ask Claude / Ask ChatGPT about this meeting.** Copies the context and opens the
  assistant: Claude Desktop through `claude://claude.ai/new?q=` (documented, prefilled but not
  sent, about 14,000 characters), otherwise the web app with a "⌘V to paste" toast.
- **Presets** in the prompt: Catch me up · What was decided · What should I say next ·
  Explain the last term · Draft a follow-up. The window defaults to the last 5 minutes;
  "the whole meeting" and "since my last ask" are options.
- Daemon request `meeting_context {minutes, preset}` builds the text so the CLI, menu, hotkey,
  dashboard and MCP all share one formatter. `paste_context`, `copy_context` and
  `ask {assistant}` deliver it. On Linux, bind `talkies context` and `talkies ask claude` to
  GNOME custom shortcuts.

### 3. Meeting detection (done)

`[behavior] meeting_detection`: `"notify"` (default) shows "Zoom call · Record this meeting?"
with a Record button on the pill and names the call in the menu bar; `"auto"` records the call
and saves it once the app lets go of the microphone; `"off"`. The daemon checks every 3 s; a
call must hold the microphone for 6 s to count and be gone for 15 s to end, so mute toggles
and device switches don't end it. Detected meetings are saved with the call app's name.

Spike result (macOS 26.5): works with no permission at all and costs about 0.05 ms per poll
while the microphone is idle (a single `kAudioDevicePropertyDeviceIsRunningSomewhere` check on
the default input) and about 1 ms when it is in use. Attribute each microphone user to its
*responsible* app (`responsibility_get_pid_responsible_for_pid`) before matching bundle ids:
Chrome captures in helper processes and Safari and every web view in `com.apple.WebKit.GPU`
(including Talkies' own dashboard, which must be ignored). For browsers, the Accessibility
tree gives tab titles (Chromium's `AXTabGroup`, about 30 ms) with the permission Talkies
already has; CGWindowList titles need Screen Recording on macOS 26.

- macOS 14+: Core Audio lists which processes use the microphone
  (`kAudioHardwarePropertyProcessObjectList`, `kAudioProcessPropertyIsRunningInput`,
  `kAudioProcessPropertyBundleID`). Match a bundle allowlist (Zoom, Teams, Slack, FaceTime,
  Webex, Discord) and browsers with a meeting tab title (Meet, Teams web), sustained for 10+ s.
- Linux: `pactl -f json list source-outputs` (and `pactl subscribe` for changes).
- Modes like Superwhisper: Off · Notify ("Zoom is using the microphone. Record this meeting?")
  · Auto. Default Notify. Auto-stop prompt when the app releases the microphone.

### 4. System audio without BlackHole (done)

`talkies install` compiles `native/systap.swift` with `swiftc` into Talkies' data folder
(`bin/talkies-systap`), rebuilt only when the source changes. Meetings on macOS 14.2+ use it
for the speaker side, BlackHole is the fallback, and without either Talkies explains what to
install. The helper writes silence whenever real audio stops (for example while the permission
prompt is open), so the microphone side never stalls. When the permission is denied or not
yet asked, Talkies says so as the meeting starts instead of quietly recording one side.
`NSAudioCaptureUsageDescription` is not in the bundle yet (macOS 26.5 prompts without it); it
goes in with the next change that touches the bundle anyway.

Core Audio process taps (macOS 14.2+) capture the speaker output with only the "System Audio
Recording" permission. Spike result: a 155-line Swift helper (`CATapDescription` global tap
excluding itself, a private aggregate device with `TapAutoStart: false` so silence is
continuous, an `AVAudioConverter` to 16 kHz mono s16le on stdout) starts in under 0.1 s, uses
about 0.5% CPU, and dropped nothing in a 21 s test. ScreenCaptureKit is not simpler: it needs
full Screen Recording, shows the recording indicator, and is re-confirmed periodically.

Permission facts that shape the design:

- macOS asks the *responsible* app, so a helper spawned by the Talkies daemon is asked as
  Talkies. There is no public API to check or request it; the prompt appears when audio first
  flows, and until the user answers, the helper receives nothing and its teardown blocks. The
  daemon must never wait on it (SIGTERM, short wait, SIGKILL).
- Keep the helper outside the app bundle (built at install time into Talkies' data folder) so
  rebuilding it never changes the bundle's code signature, which under ad-hoc signing resets
  the user's Accessibility and Input Monitoring grants. Add `NSAudioCaptureUsageDescription`
  to the bundle's Info.plist once, together with any other bundle change.
- Onboarding offers "Enable meeting audio", which runs the helper for a second to raise the
  prompt at a calm moment. BlackHole stays as the fallback.

### 5. Live meeting view

A Meeting page on the dashboard: the live transcript streaming in (server-sent events), a
notes box for the user's own bullets, and the Ask buttons from phase 2. The menu bar shows the
latest line while a meeting records.

### 6. Notes + Enhance

After the meeting, the user's bullets are expanded with the transcript into decisions, action
items and a summary (Granola's pattern). Runs on a local model (Ollama or any OpenAI-compatible
localhost server) or by explicit handoff to the user's assistant. Templates are markdown files:
1:1, standup, interview, customer call.

### Later

Calendar matching (EventKit / Evolution Data Server) for titles and attendees; per-meeting
"private" flag hidden from MCP and handoff; a floating companion panel answered by a local
model; speaker names from the calendar; export to Obsidian, Notion and Markdown folders.

## Not doing

- Hiding a window from screen sharing (Cluely-style). Unreliable on current macOS, detected by
  interview platforms, and not the kind of tool Talkies is.
- Sending transcripts to any service by default, or joining calls as a bot.
