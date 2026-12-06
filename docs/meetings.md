# Meetings: notes and a live AI companion

Talkies records meetings without a bot joining the call, transcribes them on this machine
while they happen, and lets the user bring the conversation to their own AI assistant (Claude,
ChatGPT, or a local model) during the meeting, not just after it. Nothing leaves the machine
unless the user sends it, one explicit action at a time.

## What exists

| Piece | Where |
| --- | --- |
| Meeting recording: microphone + speaker output, no bot; stereo, microphone left | `audio.py` |
| Speaker side on macOS 14.2+ from a Core Audio process tap; BlackHole as fallback; the sink monitor on Linux | `systap.py`, `native/systap.swift` |
| Live transcription in pause-aligned chunks, "You"/"Them" by the louder channel | `live.py` |
| Fast stop: only the untranscribed tail is processed when a meeting ends | `daemon.py` |
| Meeting note in Markdown: write-up, the user's notes, labelled transcript | `store.write_note`, `writeup.py` |
| Meetings page in the window: live transcript, Ask, My notes, write-ups, private switch | `web/app.js` |
| Ask about this meeting: ⌃⌘M (Ctrl+Super+M on GNOME) paste, menu bar, `talkies context` / `ask` | `companion.py` |
| Write-ups: summary, decisions, action items; local model or Claude/ChatGPT | `writeup.py`, `talkies write-up` |
| Call detection (Zoom, Teams, Meet and others) with notify or auto-record | `meetings.py` |
| Private meetings, never handed to an assistant | `daemon.py`, `talkies private` |
| MCP server: live meeting, history, notes, write-ups, and meeting prompts | `mcp.py`, [mcp.md](mcp.md) |

Measured on an Apple Silicon Mac with `small.en` on the CPU: live transcription keeps up at
about 7× real time (3.4 s of work for 23 s of conversation), and stopping a meeting only waits
for the last chunk (under a second). The You/Them labels held with the other side audible in
the microphone (speaker bleed at 15%). Call detection costs about a millisecond every 3 s.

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

The recorder passes `-flush_packets 1` to ffmpeg. Without it ffmpeg held the WAV back until
the recording stopped (0 bytes after 3 s from a PulseAudio source, and on macOS), so there was
nothing to read live and the live transcript filled in only at the end. Earlier measurements
used a simulated writer and missed this.

Known limits: if the user talks over the other side, the label follows whoever is louder; a
quiet mic plus loud speakers can mislabel. Echo cancellation (macOS voice processing) would
help; so would de-duplicating text heard on both channels.

### 2. Ask about this meeting (done)

The user's core wish: paste the live context into ChatGPT or Claude mid-call.

- **⌃⌘M pastes meeting context** into the focused app (the ChatGPT or Claude chat box), like
  ⌃⌘V pastes the last dictation; Ctrl+Super+M on GNOME, set up by `talkies install`. The
  context is a short preamble ("Here is the transcript of a meeting I'm in, started 14:02.
  "You" is me; "Them" is the other side.") plus the user's notes and the labelled lines.
- **Menu bar: Ask Claude / Ask ChatGPT about this meeting.** Copies the context and opens the
  assistant: Claude Desktop through `claude://claude.ai/new?q=` (documented, prefilled but not
  sent, about 14,000 characters), otherwise the web app with a "⌘V to paste" toast.
- **Presets** in the prompt: Catch me up · Suggest a reply · Explain terms · Decisions &
  actions · Draft follow-up. The whole meeting by default; `--minutes N` for the last N.
  Past about 12,000 characters the newest part is kept, marked as such.
- Daemon request `meeting_context {minutes, preset}` builds the text so the CLI, menu, hotkey,
  dashboard and MCP all share one formatter. `paste_context`, `copy_context` and
  `ask {assistant}` deliver it. Edited transcripts are handed over as edited, with the
  dictionary applied to every line.

### 3. Meeting detection (done)

`[behavior] meeting_detection`: `"notify"` (default) shows "Zoom call · Record this meeting?"
with a Record button on the pill and names the call in the menu bar; `"auto"` records the call
and saves it once the app lets go of the microphone; `"off"`. The daemon checks every 3 s; a
call must hold the microphone for 6 s to count and be gone for 15 s to end, so mute toggles
and device switches don't end it. Detected meetings are saved with the call app's name.

Spike result (macOS 26.5): works with no permission at all. Every audio client is checked on
each poll (about 1 ms), not only when the default input is busy, so a call on another
microphone is noticed. Auto mode only stops recordings it started, and a call that starts
while Talkies is busy is recorded once it is free. Browser titles must name the service
("Meet - ", "Microsoft Teams", "Huddle" with "Slack"...), never a bare word.

Attribute each microphone user to its *responsible* app (`responsibility_get_pid_responsible_for_pid`) before matching bundle ids:
Chrome captures in helper processes and Safari and every web view in `com.apple.WebKit.GPU`
(including Talkies' own dashboard, which must be ignored). For browsers, the Accessibility
tree gives tab titles (Chromium's `AXTabGroup`, about 30 ms) with the permission Talkies
already has; CGWindowList titles need Screen Recording on macOS 26.

- macOS 14+: Core Audio lists which processes use the microphone
  (`kAudioHardwarePropertyProcessObjectList`, `kAudioProcessPropertyIsRunningInput`,
  `kAudioProcessPropertyPID`). Call apps by bundle id (Zoom, Teams, Slack, Webex, Discord and
  others; FaceTime is listed but probably not seen, see Later) and browsers with a call's tab
  title (Meet, Teams on the web).
- Linux: `pactl -f json list source-outputs`, Talkies' own ffmpeg excluded by parent pid.
  `scripts/e2e-linux-meetings.sh` tests detection and recording in Docker with PulseAudio.

### 4. System audio without BlackHole (done)

`talkies install` compiles `native/systap.swift` with `swiftc` into Talkies' data folder
(`bin/talkies-systap`), rebuilt only when the source changes. Meetings on macOS 14.2+ use it
for the speaker side, BlackHole is the fallback, and without either Talkies explains what to
install. The helper writes silence whenever real audio stops (for example while the permission
prompt is open), counting samples against the time since start so both sides stay the same
length, and follows the output format when the device changes mid-call. If the helper dies,
the microphone keeps recording (the speaker side is padded with silence). Building needs Xcode
or its Command Line Tools (checked with `xcode-select -p`, so Apple's install dialog never
appears); a failed build is retried by `talkies install`, not by every meeting. When the permission is denied or not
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

### 5. Meetings page (done)

A Meetings page in the Talkies window. While a meeting records it shows the transcript as it
arrives (polled every 1.5 s, following the bottom unless the user scrolled up), the Ask
buttons with a Claude/ChatGPT switch, Copy transcript, and **My notes**: a box saved as the
user types (and once more when they press Stop). Notes are kept with the meeting, written
under "My notes" in its Markdown, and included whenever the meeting is handed to an assistant.
Otherwise the page offers to record (naming a call Talkies noticed) and lists past meetings,
with Ask and Write up for one that ended in the last 3 hours. Endpoints: `GET /api/live`,
`GET /api/notes-model`, `POST /api/meeting/{start,stop,notes,copy,ask,write-up,private}`.

### 6. Write-ups (done)

`talkies write-up [ID] --template T --with local|claude|chatgpt`, or Write up in the window
(History and the Meetings page). Templates: general, standup, 1:1, interview, customer call;
each asks for a summary, decisions and action items grounded in what was said, without
invented owners or dates.

- **On this computer**: an OpenAI-compatible server on the loopback interface (Ollama, LM
  Studio or llama-server, found by itself, or `behavior.notes_model_url`). Only loopback
  addresses are accepted, and requests never use a proxy or follow a redirect. It runs in the
  background; the write-up goes in the meeting's metadata and as `## Summary` at the top of its
  Markdown note. A local model sees at most the last 24,000 characters, and a write-up from
  less than the whole meeting says so. Ollama's default context is 4,096 tokens; raise
  `OLLAMA_CONTEXT_LENGTH` for long meetings.
- **With Claude or ChatGPT**: the whole meeting (up to 120,000 characters) handed over like
  Ask: prefilled in Claude Desktop when it fits, otherwise on the clipboard.

A new transcription of the recording keeps the user's notes, the write-up and the private flag.

### 7. Private meetings (done)

`talkies private on|off [ID]`, or the Private switch in the window, during a meeting or after.
A private meeting is never handed to an assistant: Ask, paste or copy for an assistant,
write-ups with Claude or ChatGPT, and MCP all leave it out, and say why. A write-up on this
computer is still allowed.

### Later

Calendar matching (EventKit / Evolution Data Server) for titles and attendees; a floating
companion panel answered by a local model; speaker names from the calendar; export to
Obsidian, Notion and Markdown folders; FaceTime detection (its audio runs in
`avconferenced`, which has no bundle id); `NSAudioCaptureUsageDescription` in the bundle with
the next change that touches it.

## Not doing

- Hiding a window from screen sharing (Cluely-style). Unreliable on current macOS, detected by
  interview platforms, and not the kind of tool Talkies is.
- Sending transcripts to any service by default, or joining calls as a bot.
