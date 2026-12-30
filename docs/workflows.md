# Dictating and meeting with clients

These instructions apply to a checkout that includes these changes. Start with a test project and
a recording you have permission to use. Each linked guide covers setup, the data involved and how
to stop using the feature.

The commands here are typed in a terminal. The Mac app from the disk image has no `talkies` command
until you put it in place: **Settings → Connections → Terminal command**.

## Try one project

1. Open **Modes → Client and project dictionaries**. Create a list named “Atlas” with
   `atlas kit = AtlasKit`. Add a custom mode, select that list and turn off the personal
   dictionary if this project needs only its own replacements.
2. Give the mode a shortcut or, on a Mac, add the exact website where you use it. A held
   shortcut or a manual pick wins over a website, which wins over the app and default.
3. Dictate “Open the atlas kit issue”. Check the spelling in History and try a different
   mode. These lists control vocabulary. They do not partition History or grant access:
   [Two clients](guide.md#two-clients) says how to keep one client's recordings from an assistant
   that works for another.
4. In a test call, verify the live transcript has both voices. With a retained recording,
   find its ID with `talkies history --mode meeting` and export the part you need. For example,
   `talkies clip 42 ~/Desktop/decision --start 90 --end 135` creates a new folder.
   Listen to the cut and check its accompanying text before sharing.

## What you can use

| Task | How it works today | Boundary |
| --- | --- | --- |
| [Try a Mac build](distribution.md#trying-a-change-before-release) | Download the checked disk image from an eligible PR run | Apple silicon, ad hoc signature, expires in 14 days. A signed, notarized public release is separate. |
| [Client and project dictionaries](scoped-words.md) | Pick them per mode | Meetings and file imports use the personal list. |
| [Website modes](site-modes.md) | Match exact hostnames at recording start | Requires macOS Accessibility and a browser exposing the document address. |
| [Explain a screen problem](visual-context.md) | Combine a PNG or Mac crop with a dictation and rectangle marks | Explicit local HTML export. No automatic screen monitoring. |
| [Record a call app](meeting-inputs.md) | Pick it from the list in Settings, Meetings | Application scope, including any sound from that app. Verify audio before relying on it. |
| [Keep a meeting image](visual-context.md) | Pair a chosen image with a timed meeting passage | Separate HTML file outside History. Private meetings are excluded. |
| [Change a microphone](meeting-inputs.md#change-microphones-without-ending-the-meeting) | Pause, change input and resume | Output selection stays with the OS. No seamless in-call device picker. |
| [Share words](shared-words.md) | Publish your own list, some of it or one client's into a synced folder | One publisher. Readers approve a revision. |
| [Follow a voice note](live-typing.md) | Read changing drafts with `talkies draft` | Terminal output only. It never edits another app's field. |
| [Reply in context](context-replies.md) | Supply a thread and an instruction to a local model | Preview only. No automatic reading of conversations. |
| [Select models by mode](guide.md#modes) | Choose either configured speech engine and a local rewrite model | Custom modes. Local model names do not change the configured provider. |
| [Use a personal formatter](formatters.md) | Pipe one result or follow new dictations as JSON lines | Your terminal runs the formatter. No automatic paste or script execution from settings. |
| [Cut a clip](meeting-clips.md) | Save WAV, text and subtitles for a time range | Requires retained audio. The exported files are independent copies. |
| [Bring in phone audio](recording-inbox.md) | Preview or watch a chosen folder, then import privately | Your phone supplies the recording. No mobile keyboard or native mobile recorder. |
| [Maintain a team glossary](shared-words.md) | Publish approved words and optionally snippets | File permissions control access. No centralized administration. |
| [Publish client updates](collections.md) | Preview and refresh a page of selected write-ups | You name every meeting on it and approve it explicitly. Existing copies cannot be revoked. |
| [Connect a CRM](crm.md) | Attach explicit record IDs to a meeting's webhook | The receiver handles updates and duplicates. No managed Salesforce or HubSpot account. |
| [Read two languages](captions.md) | Display live source and translation side by side in a terminal | Requires a local writing model. Check names and numbers before quoting. |
| [Use desktop shortcuts](voice-control.md) | Bind existing controls on supported Linux desktops | Platform support is unchanged. No native Windows client or additional compositor support. |
| [Speak controls](voice-control.md) | Install the optional Talon bindings for Talkies | The bindings control Talkies only. |

## Speech experiment

Choose English in setup or the speech panel to try
[Cohere Nano · native 4-bit](nano-local-fast.md) on Apple silicon and Linux.
Apple silicon also supports MLX Nano and Large. The picker shows the model size
and any extra runtime space before you confirm. Automatic selection, meeting
transcription and voice notes stay unchanged.
