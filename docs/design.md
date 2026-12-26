# Talkies design system

Talkies has one job: you hold a key, speak, let go, and your words appear at the cursor. Nothing
leaves the machine. The design is built around that job. It should be calm while you work, clear
at the moment the text lands, and quiet about everything else.

This file covers the web dashboard (`src/talkies/web/`), the macOS recording pill
(`src/talkies/macos_overlay.py`), the Linux Tk overlay, and the native macOS shell spec that
`macos_app.py` implements.

## 1. Principles

| Principle | What it means here | Why it works |
| --- | --- | --- |
| **Calm technology** | The app lives at the edge of attention: a small pill while you speak, nothing when you don't. The dashboard has no badges, unread counts or charts. | Weiser and Brown: tools that move between the periphery and the centre of attention only when needed earn trust and cost little attention. |
| **Your words are the content** | Transcripts are set in a book serif (New York on macOS). Chrome, labels and controls use the system sans. | Changing the typeface separates *what you said* from *the app*, so the history reads like a notebook, not a log. |
| **Peak–end** | The two moments people remember are the paste (the peak) and the confirmation as the pill fades (the end). Both get the strongest colour (Aqua Splash), a small scale pop on the check, and the word count. Everything else stays neutral. | Kahneman's peak–end rule: people judge an experience mostly by its most intense moment and how it ends. |
| **Progressive disclosure** | An item in History is its words, its sound and one line of facts, over a bar with the four things done most and their keys; the rest waits in More. Audio, mode labels, retry and the raw key binding only appear when they apply. Dictation is the default mode, so it is not labelled; notes and meetings are. | Hick's law: fewer visible choices mean faster decisions. Default states are not repeated on every row. |
| **Visible trust** | Every surface says where the data lives ("Transcribed on this device. Nothing is uploaded."), the settings page explains it in full, and permissions are shown in plain language. No network fonts, no CDN, no telemetry. | Privacy that people can see reduces the uncertainty that stops them dictating sensitive things. |
| **Competence feedback** | The history page leads with one sentence: "58 words today, 117 this week. You speak at 152 wpm, about 3.8× faster than typing." | A concrete, personal benefit reinforces the habit (self-efficacy) better than a grid of KPI cards. |
| **Keyboard first, never hover-only** | ⌘K finds any command, page, setting or recording, and shows each command's own key; `?` lists the keys. One table (`web/js/commands.js`) gives the palette, the window's keys, that list and both windows' menus: a new command goes there. The panel over any app (⌃⌘K, `web/js/panel.js`) is the same palette with rows of its own: what a key does now stands along its foot, as buttons, and what records stands above the list, never in it, so Return can’t stop a meeting. `/` or ⌘F focuses search, arrow keys move the status filter, ⌘↩ saves an edit and Esc discards it. Every action is a visible button (icon plus tooltip and aria-label). Hover only adds a tint. | The window runs in a WKWebView and on touchpads; essential actions can't depend on hover. |

## 2. Colour

### Pantone anchor

As of December 2026, the current Pantone Color of the Year is **2027's Aqua Splash, PANTONE 14-4812**
(announced 1 December 2026). It follows **2026's Cloud Dancer, PANTONE 11-4201**. Pantone describes
Aqua Splash as a restorative blue-green and a counterweight to screen fatigue, which suits a calm
voice tool. We use both colours with clear jobs:

- **Aqua Splash `#85CED1`** is the signature. It is *the voice*: the live waveform, the paste
  confirmation, the primary button fill (with ink text, 9.8:1), focus and selection, and the app
  icon's waveform. It is too light for text on white, so light mode uses a deep derivative,
  **Lagoon `#0B6468`**, for text and icons.
- **Cloud Dancer `#F0EEE9`** is the soft white *on dark surfaces*: the recording pill's text, the
  toast's text and the app icon's caret. A slightly warm white is easier on the eye than `#FFF` on
  near-black. We chose not to use it as the light canvas: a warm cream canvas has become a generic
  look, and it would clash with the cool aqua.

Screen values are Pantone's sRGB approximations (TCX). Swatch-match physical work.

### Tokens

| Token | Light | Dark | Use |
| --- | --- | --- | --- |
| `--canvas` | `#F7F9F9` | `#0D1719` | Window background (cool, faintly aqua; not cream) |
| `--sidebar` (Mist) | `#EDF2F2` | `#0A1315` | Sidebar |
| `--surface` | `#FFFFFF` | `#132124` | Inputs, grouped lists, key caps |
| `--ink` (Abyss) | `#0E1B1E` | `#E9EEEC` | Primary text. Deep sea ink, not neutral black |
| `--ink-2` (Tide) | `#56686C` | `#93A5A7` | Secondary text, icons |
| `--ink-3` | `#8A9A9D` | `#66797C` | Placeholders and decorative arrows only (not for essential text) |
| `--accent-ink` (Lagoon) | `#0B6468` | `#85CED1` | Accent text and icons, focus ring, "Pasted" |
| `--accent-wash` (Shallows) | `#E3F0F0` | `rgba(133,206,209,.10)` | Selected nav, privacy card, new-entry glow |
| `--aqua-splash` | `#85CED1` | `#85CED1` | Primary button, waveform, toast check |
| `--cloud-dancer` | `#F0EEE9` | `#F0EEE9` | Text on the pill and toast |
| `--danger` | `#C93A3A` | `#FF8A80` | Failed, recording dot, errors |
| `--saved` | `#5B6F8A` | `#9DB0CC` | "Saved" status (notes, meetings) |
| `--hair` / `--hair-strong` | ink at 8% / 15% | light at 8% / 15% | Borders and dividers |

Measured contrast (WCAG 2.x): ink on canvas 16.6:1; Tide on canvas 5.5:1, on white 5.9:1, on Mist
5.2:1; Lagoon on white 6.9:1, on Shallows 5.9:1; ink on Aqua Splash 9.8:1; Aqua Splash on the dark
canvas 10.2:1; dark Tide on the dark canvas 7.1:1; danger on white 5.1:1, dark danger on the dark
canvas 8.0:1; Cloud Dancer on the pill 12.7:1. All text pairs pass AA; most pass AAA.

Status colours are always paired with a word ("Pasted", "Failed"), never colour alone.

## 3. Type

| Role | Family | Size / line height | Weight |
| --- | --- | --- | --- |
| Hero sentence | System sans (SF Pro Display) | 30 / 1.2, −0.025em | 500, numbers 650, tabular |
| View title | System sans | 24 / 1.2, −0.02em | 650 |
| Transcript ("voice") | `ui-serif` → New York, Iowan Old Style, Charter, Source Serif, Georgia | 16.5 / 1.55, max 66ch | 400 |
| Body / lede | System sans | 14.5 / 1.5 | 400–450 |
| UI (controls, nav) | System sans | 13–13.5 / 1.45 | 500–550 |
| Meta (times, counts) | System sans | 12, tabular numerals | 400–600 |
| Caption, key caps | System sans | 11.5 | 550 |

Stacks: `system-ui, -apple-system, BlinkMacSystemFont, "SF Pro Text", Inter, "Segoe UI",
Cantarell, Ubuntu, sans-serif`. No web fonts are bundled: SF Pro and New York ship with macOS, and
Linux falls back to the desktop sans and the best installed serif. Sentence case everywhere; no
all-caps labels.

## 4. Space, shape, elevation

- **Spacing**: 4-pt scale `4 8 12 16 24 32 48 64`.
- **One frame**: every page runs from the same left edge to the same right edge, and none has a width
  of its own. A wide window gives columns (`.cols-2`, `.flow-2`), not longer lines: running text
  keeps its measure (up to 88 characters). On GNOME one clamp, 1264px, holds every page.
- **The page's main action** is at the top right, in the accent, and there is one accent on a page.
  Where what is chosen has its own main action (Copy, in History), the page's is a quiet button,
  last in the toolbar.
- **Radii** reflect hierarchy: key caps 6, controls and nav 8, segmented thumb 7 inside a 9 track,
  grouped lists, entries and banners 12, the pill and toast fully round.
- **Elevation**: flat by default. `shadow-1` (1px) for controls and grouped lists, `shadow-2` for
  the selected segment and onboarding key, `shadow-3` for the toast. Borders are hairlines at
  8–15% ink. No gradient washes.

## 5. Motion

| Token | Value | Use |
| --- | --- | --- |
| fast | 120ms ease | Hover and press tints |
| base | 180ms `cubic-bezier(.2,.8,.2,1)` | Segmented control, state changes |
| enter | 260ms same curve | View change (only after navigation), toast |
| pill appear | 220ms, 10px rise and fade | Recording pill in |
| pill hide | 200ms, 5px fall and fade | Recording pill out |
| result pop | 280ms, scale 0.6→1 | Check, cross or warning in the pill |
| fresh entry | 2.6s aqua glow fading out | New transcript arriving while the window is open |

Only one animation runs without user input: the fn key on the empty-state screen presses and the
waveform rises, demonstrating the gesture. `prefers-reduced-motion` (and macOS "Reduce motion" for
the pill) turns animations into instant changes; the pill keeps its fade but drops the slide and
shows a static waveform.

## 6. Components (web)

- **Sidebar**: two groups with space between them and no headings (Home, History, Voice notes,
  Meetings; then Insights, Dictionary, Modes, Shortcuts), Settings at the foot. Resting items are in
  `--ink2`, the chosen one at full strength. A number only where something needs the user (recordings
  that can be tried again), never a total. The service's state shows only when it isn't ready, above
  Settings, so that nothing moves.
- **Home's headline**: the one most pressing thing, of a recording under way, the next meeting, how
  many things are due or left to do, or that nothing is. Under it, what the numbers count. When
  nothing waits, the space stays empty.
- **Home is one headline and two lists**: what is still to do, and the last dictations. The two
  recordings to start stand beside the headline with the talk key. What needs a look or is offered
  is one card of quiet lines, their marks in one column and their words in the next (`homeRows()`).
  A dictation has "Copy" and its number, the key that does it, as plain words; the button's shape comes
  with the pointer or the keyboard. The question box is there only with a model to ask. What was decided is in To-dos.
- **How to dictate** is Home's headline for the first 20 dictations, with the whole of it in order:
  click where the words should go, hold, talk, let go; and, once there is one, what to do about a
  word that came out wrong.
- **A day is said in words** ("Sat, Jan 16"), on the button that sets it too: the system's date box
  only takes a day further off. A search field's × is drawn in the window's ink.
- **Headings** of 20px and more are in `--f-disp`, all of them.
- **A to-do's day** (`due.js`): first in the line under its words, "Due today · Weekly sync, Tuesday",
  in full ink and `--ui-strong` when it is due or late, medium and quiet before that. Never red,
  and never a badge: what is late is said in words, and stands first.
- **A box that can't work** is one line saying what it needs and one button that starts the fix, on
  the page it belongs to and never on Home, once per page (`needModel()` in `answerers.js`).
- **Toolbar** (sticky, blurred): search with a `/` hint key, segmented status filter with counts
  (Cancelled and Failed hide at zero), refresh.
- **Timeline entry**: time gutter (mode label only for notes and meetings) | serif text, then a
  footer with status tag, words, duration, audio player, and icon actions (copy, edit,
  cancel/restore). Failed rows show the reason and a primary **Try again** button.
  Entries are grouped under Today, Yesterday, weekday or date.
- **Editor**: inline serif textarea; Save (primary), Discard, ⌘↩ and Esc.
- **Audio player**: round play/pause button; a progress line appears while playing.
- **Key caps**: one, an outline in the ink of what it stands in, 18px high, for a key in a button, a
  field or a row. Raised only where the key itself is the subject: Shortcuts, setup, "Hold fn to
  talk", the `?` sheet. macOS glyphs: fn, ⌃, ⌥, ⌘, ⇧, "right ⌥" and so on. Linux names: Right Ctrl,
  Super.
- **Checkbox**: one (`.check`), 18px drawn and 24 to hit, its middle on that of the first line beside
  it: To-dos, Home, Your day, Your year, sharing, and a meeting's notes, where a to-do is ticked in
  its place.
- **One name for one thing**, in the window, the menus, the pill and the guide: **Record a meeting**,
  **Record a voice note**; what failed was **not written**, its **sound is kept**, and **Try again** is
  the button; **Transcribe again** is another go at what was written, with another mode or model;
  **Always write …** and **Leave it** answer a name that keeps coming out wrong.
- **Shortcuts page**: the gesture vocabulary (hold to dictate, hands-free, cancel, paste last, copy
  last; Linux shows double-tap and the overlay Cancel), followed by the Talk key card (preset
  picker, raw binding with detect and clear, Save key).
- **Settings page**: a list of nine panes with a search over it, and one pane beside them (under
  660 px the list is a menu). Every row is in one pane and has a name that never changes
  (`data-row`: its setting's key), so `showSetting(name)`, or a link with
  `data-page-link="settings" data-setting="<name>"`, opens its pane and tints it for a second. A
  search shows the rows themselves, working, and knows other words for them (`SETTING_WORDS`). A
  row says what it does in one line; what is rarely needed is behind its "i". A change is saved at
  once. A switch that is on is `--on`, at least 4.5:1 against its row in light mode.
- **Share** (`share.js`): a sheet with the notes on paper, as somebody else will read them. What is on
  the paper is given; what stands beside it (no source found, left out) is said to the user alone.
  Each line can be pressed to leave it out, and is one stop for the arrow keys.
- **Toast**: a dark pill (the same object as the native overlay) for copy and key changes. After
  something that can be taken back it has one button, Undo with its key, and stays 6 seconds instead
  of 2.4, longer under the pointer. It stands clear of a row of buttons at the window's foot.
- **States**: skeleton rows while loading; first-run onboarding with the animated key; "nothing
  matches" with a reset; an inline feed error with a retry; a sticky "Talkies isn't responding"
  banner when the daemon stops answering (health is polled every 4 seconds while the page is
  visible, and new transcripts slide in with the aqua glow).

## 7. Recording pill (macOS overlay)

A 40px-tall non-activating `NSPanel` (status window level, joins all Spaces, full-screen
auxiliary, ignored by window cycling), 64px above the bottom of the visible frame of the screen
under the pointer.

- **Material**: `NSVisualEffectView` HUD material, behind-window blending, always active, forced
  Dark Aqua, under a 70% Abyss tint with a 1px Cloud Dancer hairline at 10%. Corner radius 20.
- **Layout**: 14px leading inset, a 26px indicator, title (13 semibold, Cloud Dancer), detail
  (12, Cloud Dancer at 60%), elapsed time while recording (12 monospaced digits), and a 22px round
  Cancel (SF Symbol `xmark`, tooltip "Cancel (esc)"). Width follows the content (minimum 132) and
  animates between states.
- **Indicator**: listening shows five Aqua Splash bars with a speech-like random envelope at 30fps;
  transcribing shows a calm travelling wave at 75%; results use SF Symbols:
  `checkmark.circle.fill` (aqua, for Pasted, Saved and Transcribed), `xmark.circle.fill` (muted,
  Cancelled), `exclamationmark.triangle.fill` (coral, failures), `mic.slash.fill` (muted, no
  speech). The waveform is an activity indicator, not a meter.
- **At rest**: a paused recording has flat grey bars that don't move, "Paused 0:42", Go on (with
  its key) and Finish. Nothing on it is the live colour, as the microphone is closed.
- **Ends by itself** (Settings, "Finishes when you stop talking"): an 18px ring, 1.5px thick, round the
  microphone, as large as Stop and as far from its own end. In the live colour over a track of the
  ink at 18%. It empties clockwise from the top, evenly, and fills in 120 ms when you speak. Under
  Reduce Motion it moves four times a second.
- **Where the words will go** (`whereto.py`): the app's own icon, 14px, after the bars, the name and
  the clock, before Pause and Stop. The microphone and the moving bars stay first, as they say that
  it records. The icon changes with the app in front; what it goes to is its tooltip and what
  VoiceOver reads. Faint, at 50%, with a few quiet words beside it when the words may not get there:
  "No text field", "Will ask". A thin shadow round its shape keeps a white icon's edge on a light
  pill. An app without an icon shows none.
- **Cue words** (`cues.py`; a hands-free dictation in a mode that has them): the present cue as the
  title, in ink at 600, and after it `⇥` and the next cue at 500 and 65%. They take the clock's place;
  the bars, the ring, the app's icon, Pause and Stop stay as they are. No numbers, dots or boxes. The
  last cue stands alone. On a move both words come up in 150 ms; at once under Reduce Motion.
- **Mentioned once**: "Return can finish and send" with a Turn on button, 9 s, two seconds after the
  fifth hands-free dictation into a chat app was pasted. Never again, seen or not.
- **Copies** (Settings, "Adds what you copy while you talk"): a chip for each thing copied while a
  dictation records, in a row 6px above the pill (`macos_copies.py`): `[1]` in the live colour,
  the file or the app it is from, "first 40 lines" when it was cut, and a cross. 22px tall, 460
  wide at most, then a second row. A click leaves that copy out and the others move up a number.
  They go when the recording ends, as nothing can be left out after that.
- **Stepping back** (⌃⌘ held, V tapped again): a card 420 wide in the pill's place, always the same
  size: two lines of what was said, "Slack, 18:46 · 2 of 9" under them, and how to paste or leave.
- **At an agent** (⌃⌘J): the folder's name in the label's weight and why it waits, quieter, for 5 s.
  Words only, at most 460 wide. The number beside the menu bar icon is the one count Talkies shows:
  it is there only while an agent waits, in the menu bar's own font and colour.
- **A question's options**: up to four lines under the question, each its number in an 18 px key cap
  and its words in the quiet weight, so that the question is read first. The whole line is the
  button.
- **Contract**: unchanged. `run_overlay(state_queue, action_queue)`, states from
  `overlay._normalise_state` (status, message, detail, show_cancel, auto_hide_ms), and `"cancel"`
  on the action queue. The Cancel button accepts the first mouse click, so it works without
  activating Talkies.
- **Suggested later**: an optional `level` field (0–1 RMS) published about 20 times a second
  while recording would turn the bars into a true level meter. `_normalise_state` would need to
  pass it through.

**Correcting (Shift and the talk key, `second_pill.py`).** While held, a pencil takes the dot's place
and the label is the end of the last dictation, quiet: it is what will change, not what is heard.
After, "Kriya → Priya" with the old word struck through, Undo and Remember; or "Which one?" with
both places as chips, each with its digit.

**Reading aloud (`reader_card.py`, `macos_reader.py`).** A card in the pill's place, glass and type,
380 px wide: the sentence being read, three lines of it at most, every word at 66% and the one being
said at full strength; under it one sentence back, pause, speed, how far it is, and Stop with its key.
It grows for a longer sentence and never shrinks while it reads, so the controls stay put.

**Looking it over (`look_over.py`, `macos_look.py`, `web/js/look.js`).** A long dictation in blocks, on a
card 600 wide over the app and 12 px above the pill, as tall as its words up to 640; in the window the
same as a sheet. The words are the page: 14.5 px on 22, titles in the interface's strong weight, key
words at 600, no numbers, lines or icons between the blocks. The chosen block is lit as a row is. One
left out folds to a single quiet line in its place. The change of mind is one line over the keys, and
only when there is one. What it does with the words is the one filled button, and names the app. The
card stays when another app is clicked, as what was moved would go with it.

The Linux pill follows design system v2's pill for GNOME (`linux_pill.py`, drawn by
`gtk_pill.py`): the Mac pill's states, symbols and words, 32 px tall (the height of GNOME's top
bar, just under which it sits, top centre), 14 px Atkinson Hyperlegible Next at 600 and 500, a
94% `#1C2729` capsule (the spec's 78% needs a blur behind it, which GTK lacks) with the rim, a soft shadow, and anti-aliased ends. Without a compositor it
is opaque and cut to shape; without GTK 3 a plainer Tk pill stands in.

## 8. Native macOS shell spec (for `macos_app.py`)

### Window

- Content size **960×680** by default, minimum **760×520**, `setFrameAutosaveName_("TalkiesMain")`,
  centred on first launch.
- Style mask: titled, closable, miniaturizable, resizable and **full-size content view**.
  `titlebarAppearsTransparent = YES`, `titleVisibility = hidden`, no toolbar,
  `tabbingMode = disallowed`. The page reserves about 50px at the top of the sidebar for the
  traffic lights and 48px above the content.
- Make the top 28px draggable: add a transparent `NSView` across the top of the web view that
  returns `mouseDownCanMoveWindow = YES` and calls `window.performWindowDragWithEvent_` in
  `mouseDown_` (double-click should zoom, following `AppleActionOnDoubleClick`). The page keeps
  nothing clickable in that strip.
- Tell the page it is in the shell: set `WKWebViewConfiguration.applicationNameForUserAgent` to
  `"TalkiesMac"` (or load the URL with `?shell=mac`). That turns on the traffic-light insets and
  native-style default cursors.
- Avoid the white flash: set `window.backgroundColor` to a dynamic colour (`#F7F9F9` light,
  `#0D1719` dark) and set the web view's `underPageBackgroundColor` to match (macOS 12+), or keep
  `drawsBackground = NO` until the first `didFinishNavigation`.
- **Optional vibrancy**: put an `NSVisualEffectView` (material `.sidebar`, behind-window) under the
  left 216px, set the web view's `drawsBackground` to `NO`, and load with `?vibrancy`. The page then
  leaves the sidebar transparent and paints only the content area.
- External links open in the default browser; `#history`, `#dictionary`, `#shortcuts` and
  `#settings` are same-document navigation and must be allowed. Deep links from the menu
  (for example "Shortcuts…") can open the window at `/#shortcuts`.
- Keep Edit menu items for ⌘C, ⌘V, ⌘A and ⌘Z working in text fields. Let ⌘F reach the page (it
  focuses search), or map it to `evaluateJavaScript("document.querySelector('#searchInput').focus()")`.

### Menu bar status item

Template images (monochrome, tinted by macOS) for every state, so the item matches the system.
Motion comes from SF Symbol effects (macOS 14+), with static fallbacks. `symbol()` already falls
back to `mic` when a name is unavailable.

| State | Symbol | Effect (macOS 14+) | Tooltip |
| --- | --- | --- | --- |
| Ready | `waveform` | none | Talkies is ready. Hold fn to dictate. |
| Recording (any mode) | `waveform` | `.variableColor.iterative`, repeating | Listening… |
| Hands-free recording | `waveform.badge.mic`, falling back to `waveform` | `.variableColor.iterative` | Listening hands-free. Press fn to finish. |
| Transcribing | `waveform` | `.pulse`, repeating | Transcribing… |
| Model loading or downloading | `arrow.down.circle` | none | Downloading the speech model… |
| Permission needed | `exclamationmark.triangle` | none | Talkies needs permission. Open the menu. |
| Daemon down or error | `waveform.slash`, falling back to `mic.slash` | none | Talkies isn't running |

Optional custom glyph: `src/talkies/assets/menubar-template.svg` (18pt template, bars into a
caret). Use it for Ready if you prefer a branded mark; keep SF Symbols for the other states. The
current red-tinted recording icon is acceptable, but macOS already shows its orange microphone
indicator, so a template symbol with the variable-colour effect is calmer.

Menu structure and copy (sentence case in descriptions, title case for menu commands as macOS
expects):

```
Talkies is ready                              (disabled; or "Transcribing…". While recording a line
                                               to open: "● Recording Weekly sync  24:10", with
                                               Stop, Pause and Cancel in its submenu)
Hold fn to dictate, fn + Space for hands-free (disabled hint; only at rest)
Last: “Hi Maya, here’s the draft for…”  ⌃⌘V   (pastes it; copies it where nothing takes text)
Next: Design review in 11 min             ›   (within the hour; Join and Record in its submenu
                                               when the event has a call link)
─────────────
Start Dictation
Record a Voice Note                           (toggles to "Stop Voice Note")
Record a Meeting                              (toggles to "Stop Meeting Recording")
─────────────
Paste Last Meeting                 ⌃⌘M
Ask About Last Meeting                    ›
─────────────
Copy Last Transcript               ⌃⌘C
Recent                                    ›   (nine more, with the app and time under each)
Transform Selection                       ›
Command Mode                                  (listens for what to do with the selected text)
─────────────
Open Talkies…                       ⌘,
Show Live Panel                    ⌃⌘L
Shortcuts…                                    (opens the window at #shortcuts)
─────────────
Permissions                                   (section header; shown only if one is missing,
  ✓ Microphone                                 otherwise collapse to a single
  Accessibility — Allow…                       "Permissions: All Allowed ✓" row)
  Input Monitoring — Allow…
  Switched On Already? Turn It Off and On     (disabled; after an update a switch can look on and
─────────────                                  no longer count, and macOS doesn't say so)
Open at Login                         ✓
Quit Talkies                       ⌘Q
```

Texts and titles are cut after a word at about 30 characters. A private one is "Private dictation", and
with **Hides my words in the menu** on, each is "42 words": the words then never reach the menu
(`menu_rows.py`). The service gives the rows only to a menu that asks, and the menu draws its last
answer, so it opens at once.

The last error goes in the header row's tooltip and a single "Last Error: …" row. Don't stack
multiple error rows.

### App icon

`src/talkies/assets/icon.svg` is the source and `src/talkies/assets/icon-1024.png` the 1024×1024
render (transparent corners, macOS grid: an 824px rounded square inset 100px with a ~185px corner
radius and a soft drop shadow).

**Concept: speech becomes text at the cursor.** On a deep-water gradient (`#16444A` to `#091C1F`),
three rounded Aqua Splash waveform bars with a soft glow lead into a Cloud Dancer I-beam text
caret. It reads at 16px (bars and a caret) and uses the same marks as the sidebar logo, the
favicon and the menu bar glyph.

To build the `.icns`:

```sh
mkdir Talkies.iconset
for s in 16 32 128 256 512; do
  sips -z $s $s icon-1024.png --out Talkies.iconset/icon_${s}x${s}.png
  sips -z $((s*2)) $((s*2)) icon-1024.png --out Talkies.iconset/icon_${s}x${s}@2x.png
done
iconutil -c icns Talkies.iconset -o Talkies.icns
```

To re-render the PNG after editing the SVG, open it in headless Chrome with
`--default-background-color=00000000 --window-size=1024,1024 --screenshot`.

## 9. Data the UI would use if the API offered it

- `app_name` on history items (the store already records it, but `_normalise_transcript` drops it).
  `web/js` already shows "in Slack" in the entry footer when `item.app_name` is present.
- `busy` is already used ("Transcribing…" in the sidebar).
- A `level` field for the pill (see section 7).
