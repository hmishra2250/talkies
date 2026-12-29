# Design

## Source of truth

Active desktop product brief, 29 December 2026. This covers dictation, voice notes, meetings,
History, setup and settings. The rules below guide changes to the product. The open questions
are hypotheses to test with people using their own machines.

- [The user guide](docs/guide.md) describes the workflows. [The project overview](README.md)
  and [screenshots](docs/images/) show the product people expect.
- [The window](src/talkies/web/index.html), [styles](src/talkies/web/app.css),
  [commands](src/talkies/web/js/commands.js) and [native Mac shell](src/talkies/native/window.swift)
  define the shipped controls. The two desktop styles share interaction logic.
- [The earlier specification](docs/design.md) and [the v2 studies](docs/design-system/v2/index.html)
  preserve rationale and experiments. For exact tokens, use the live stylesheet.
- [Desktop walkthroughs](scripts/check-onboarding.py) exercise both skins with invented data.
  [The regression tests](tests/) cover edge cases. Neither can tell us how often people return.

## Brand

Talkies is a quiet writing tool. It should feel safe to use halfway through a thought. The
speaker owns the wording, the destination and the decision to keep or share it. Be explicit
when the app is listening. Step aside once the words are where the speaker wants them.

## Product goals

1. Make an accurate first paste into the intended app possible without instructions from us.
2. When something goes wrong, preserve the work, explain what is known and offer a safe next step.
3. Make a repeated task easier the second time. Let a reviewed correction become a dictionary
   entry, a useful paragraph become a snippet and a meeting decision lead back to its source.
4. Make a later visit useful on its own. Let the speaker choose the work worth keeping close.
   A search should work from partial memory of when or where something happened. A clip should
   wait quietly for the listener to choose a starting point.

Measure successful first tasks, time to correct usable text, recoveries, voluntary use on
another day and time spent getting help. Use consented observation and invented tasks.
Do not add passive tracking to measure these goals. There is no reward for an open window,
a streak, more recorded minutes or an unsolicited notification.

## Personas and jobs

These are working scenarios for design and validation.

| Person | Job | A consequential mistake |
| --- | --- | --- |
| Developer alternating between editor and chat | Dictate a constraint and a flag, then reuse the prompt | Dropped negation, wrong port or pasted command in the wrong window |
| Writer or consultant | Reuse a phrase without speaking and keep a client's name consistent | A private note becomes a reusable phrase without consent |
| Meeting owner | Get from a promise to the moment it was said and prepare a follow-up | Incomplete audio looks complete or a summary is treated as evidence |
| First-time or returning user | See what to do now and recover when the talk key fails | A permission or a paste is reported successful without evidence |

## Information architecture

- **Home** puts an active recording first. Then come an unhandled missed paste, the upcoming
  meeting, unfinished work, a recent call and the latest eligible day. Keep time-sensitive
  information reachable when another task leads. Show the talk key without repeating a tutorial.
  When only saved recordings need attention, name the task and count once and offer a
  direct route to review or retry. Keep the latest recording and its date together.
  Place a person's pins after urgent fixes. Leave the space empty until the first pin.
  Two rows of choices are enough before offering **Show all** on a wide screen.
- **History, Voice notes and Meetings** hold the originals, corrections, playback and exports.
  Keep the common actions on the item. Put infrequent operations in More and the command palette.
  Preserve separate filters for each list. A link to an exact item clears conflicting filters.
- **Dictionary, Modes and Shortcuts** change future behavior. Preview the effect and scope
  before saving a rule. Let people copy a phrase without starting a recording.
- **Insights** answers a question about saved work. A count needs a definition, a range
  and a route to relevant records when available. State when imports or private items count.
- **Settings and Help** explain permissions, storage, models and destinations. An unavailable
  feature should lead to its prerequisite or a usable alternative.

## Design principles

| Decision | Acceptance test |
| --- | --- |
| Preserve the words before optimizing the next step | Block a paste. Can the speaker inspect and copy what was saved without dictating again? |
| Separate evidence from estimates | Can a reader tell recorded time, estimated typing time, saved text, clipboard copy and arrival apart? |
| Give the person a reversible choice | Open a formatting preview, close it, and verify that the transcript is unchanged. Confirm before replacing corrections. |
| Prefer reuse where work already happens | Starting from a saved note, create a phrase, find it from the keyboard and copy it with line breaks intact. |
| Keep attention proportional to urgency | Dismiss a recovery reminder. The item stays in History and the dismissal earns no copy credit. A new failure can surface. |
| Keep private material out of surprises | Private words stay out of the missed-paste prompt, shared day update and snippet creation. Test with a private-only history. |
| Keep one source of truth | Correct a pinned transcript. Does Home reflect the change? Make it private. Its preview and pin must disappear even if the next read fails. |
| Protect the destination | Fill a name in an adapted reply. Does the text shown match the clipboard exactly? Does the original shortcut still say what it said before? |
| Respect the listener’s attention | Return to an unfinished note. Is it silent? Request Resume, then leave during loading. It should stay silent on the new page. |
| Link claims back to evidence | Offer Hear only when retained audio and matching timestamps exist. Explain gaps even after a successful retry. |

## Visual language

Use the bundled Atkinson Hyperlegible Next for reading and controls and Funnel Display for
display headings. Preserve the existing zero glyph override. Reserve monospaced text for
literal values, code and formatting previews. Size the work first and let metadata wrap.

Mac light uses dark ink `#182324`, secondary ink `#46524f`, aqua `#85ced1` and accent ink
`#0f5c61`. Use `--ink1`, `--ink2`, `--acc`, `--accInk`, `--sel`, `--grp` and `--hair` so dark mode
and GNOME keep their own contrast and surfaces. Pair color with a label. Keep a single
prominent action per decision. Prefer whitespace and a thin divider between related rows.
Use existing 90 ms press, 140 ms selection and 220 ms pane transitions for direct feedback.

## Components

Use the existing button, link, row, segmented choice, sheet, toast and palette patterns. Use
a stable input region during polling. An async response belongs to the exact item, revision
and draft that requested it. The clipboard action should say what will be copied. Pasting,
sending and starting a recording each require their own deliberate action.

A missing dictation permission gets one compact **Fix access** control near the page title.
Keep the problem and action together. The checklist opens over the current page so closing
it returns to the same work. Show each permission’s purpose and its current action together.
Offer reinstall advice on demand. A passive check must never request permission or open the
microphone. The operating system handles consent. Keep the sidebar and toolbar dimmed and
inactive while the checklist is open. Remove a recheck message as soon as the result changes.

## Accessibility

Give fields and icon actions accessible names. Preserve visible focus through search, dialogs,
failure and cancellation. Escape should return to the initiating control or a sensible page
fallback. Pair optional audio with visible state, and retain an accessible non-audio path.
Respect reduced motion, reduced transparency and increased contrast. Test the real reading
order, the keyboard path and spoken feedback with assistive technology on each platform.

## Responsive behavior

Check both desktop styles at standard and compact window sizes. At 920 CSS pixels and below
the snippet phrase and expansion stack with actions below them. At 719 pixels and below
the History list and selected item use a single pane. Never require scrolling to discover
which control received focus. Wrap long addresses and keep sheet actions reachable with
large text, multiple paragraphs and a small window.

Align **Fix access** with the page gutter, including the centered content on wide GNOME
windows. Center the checklist in the whole window using the visible sidebar and toolbar
dimensions at the current zoom. Keep at least 16 CSS pixels inside the web view, even if
that means moving the checklist off center. Align permission icons, text and actions in
three columns. When the content area falls below 408 CSS pixels, move each action below
its description. Verify both desktop shells with the sidebar open and folded.

## Interaction states

| State | Expected response |
| --- | --- |
| First run or model absent | Explain download size, local use and when the model will be ready. Keep other setup steps usable. |
| Waiting, offline or interrupted | Keep existing text and drafts visible. Offer a retry with an explanation. Avoid duplicate actions. |
| Empty or no matches | Distinguish an empty library, an empty search and a check with no detected candidates. |
| Partial capture or failed paste | Show the warning alongside available text. Offer retry only with usable audio and preserve corrections. |
| Success | Name the completed action. Clipboard success means copied. Arrival in another app may still need confirmation. |
| Source changed or deleted | Refuse the stale operation and offer a way to reopen the current record. |
| Destructive or external action | Say what will be lost or sent and where. Preserve an undo path where possible. |

## Content voice

Use the speaker's terms and verbs such as **Review and copy**, **Fix**, **Hear** and
**Save snippet**. “Talkies couldn’t confirm a paste” states the limit of our observation.
Avoid blame, absolutes about accuracy or privacy, artificial urgency and congratulating
people for volume. Give the next step in the same place as the problem.

## Implementation constraints

Keep the shared UI compatible with WebKit and Chromium. Preserve desktop key conventions.
Keep transcription local. Make optional external destinations and their boundaries clear.
Do not put recording text, snippet expansions or access keys into persistent UI preferences.
Use the service to check the current saved version and privacy at handoff. Never require live
customer recordings for screenshots or automated tests.

## Testing a return visit

Use a test clipboard, invented names and a silent clip for the [desktop walkthrough](scripts/e2e/everyday.cjs).
For a usability session, ask for the outcome in the first column without naming the control.
Separate the time to find the right source from the time to finish a correct task.

| Task | Pass condition | Failure to watch for |
| --- | --- | --- |
| Find yesterday’s paragraph from a known app | The correct text opens without scrolling through unrelated days | The field has a cursor but the visible rows belong to an earlier search |
| Keep a note for tomorrow, then use its corrected words | The speaker finds the edited original and copies the right version | The chosen preview is stale, disappears at capacity or reveals a private item |
| Address the same reply to a new person | Recipient, dates, punctuation and spacing match the reviewed copy | Someone edits an inactive name field, a placeholder reaches the destination or the original changes |
| Return to a half-heard recording | The correct point is offered within one second of the pause and starts only on request | A citation replaces the listening position, a late response starts sound or a private note retains a mark |

A coached task measures usability. Record voluntary return separately when someone completes
another real task on another day without a reminder. Keep names and transcript contents out of
research logs. Report incomplete attempts and serious mistakes alongside completion times.

## Open questions

- [ ] Product research — Which sample helps a first-time speaker complete a real draft unaided?
- [ ] Desktop engineering — Can each supported app confirm insertion reliably without reading
  unrelated screen content? Until then, distinguish a paste attempt from a verified result.
- [ ] Accessibility review — Can a VoiceOver or Orca user complete the recovery, correction
  and snippet paths without a pointer? Include live announcements and focus after cancellation.
- [ ] Product research — Do people voluntarily reuse a reviewed phrase or consult a day on
  a later visit? Retain prompts only when the saved effort outweighs the interruption.
