"use strict";

// Each switch says what happens when it is on, the group of Settings it is in (PANE_GROUPS,
// settings.js), and what is rarely needed, behind the row's "i".
const SWITCHES = [
  ["paste", "Pastes into the app you’re using", "When off, your words are copied to the clipboard instead", "where"],
  ["readable_terminals", "Keeps long dictations readable in coding agents", "Claude Code and Codex fold a long paste away. In short pieces, it stays in view", "where", "In a terminal, a long dictation is pasted in short pieces, about a third of a second apart."],
  ["fit_cursor", "Fits your words around the cursor", "Sets the first capital, the space before and the full stop from the text on either side", "where", "Not in terminals. The text around the cursor is never stored."],
  ["voice_routing", "Types in the app you name", "“Type in Slack, running late” goes to Slack, if it’s open", "where", "If Talkies can’t place the name, everything is typed as you said it."],
  ["voice_routing_return", "Sends to the app you name too", "“Press enter” at the end presses Return there, in an app you weren’t looking at", "where"],
  ["remove_fillers", "Leaves out “um” and “uh”", "", "cleanup"],
  ["remove_verbal_tics", "Leaves out “you know” and “I mean”", "And filler “like”, and words said twice", "cleanup"],
  ["backtrack", "Keeps the words you correct to", "“Tuesday, no, Wednesday” keeps Wednesday; “scratch that” takes back the last words", "cleanup"],
  ["spoken_lists", "Writes spoken lists as lists", "“First… second…” and “bullet point”", "cleanup"],
  ["spell_vocabulary", "Spells your dictionary words your way", "Even when they’re misheard a little", "cleanup"],
  ["context_awareness", "Spells names as they appear on screen", "Reads the window you’re dictating into; nothing is stored", "cleanup"],
  ["spoken_commands", "Writes spoken punctuation as marks", "“Comma”, “full stop”, “question mark” and “new line”", "written"],
  ["press_enter_command", "Presses Return when you say “press enter”", "At the end of a dictation, after pasting", "say"],
  ["spoken_edits", "Edits your last dictation when you say so", "“Change Tuesday to Wednesday”, “delete that”, “make that a list”", "say", "Say one on its own, within 2 minutes and in the same app. The Shortcuts page lists them all."],
  ["latin_hindi", "Writes Hindi in Latin letters", "“Kal milte hain”, as you’d type it, not “कल मिलते हैं”", "written", "To have it in WhatsApp and Slack only, switch it on in a mode for them instead."],
  ["spoken_numbers", "Writes ports and versions as digits", "“Port eighty eighty” becomes port 8080. “Twenty people” stays", "code", "“Python three point twelve” is Python 3.12."],
  ["spoken_code", "Writes code you say as code", "“Snake case user id” becomes user_id, “dash dash force” becomes -\u2060-\u2060force", "code", "“src slash index dot ts” is src/index.ts."],
  ["file_mentions", "Writes files as @ mentions", "“At file auth provider” becomes @src/AuthProvider.tsx, which coding agents open", "code", "For files in the folders allowed in Dictionary."],
  ["learn_from_edits", "Learns from your fixes", "Fix a word where you dictated it, and Talkies offers to add it to your dictionary", "names", "Only the dictation is compared."],
  ["screen_ocr", "Reads the screen when an app shows no text", "For names, in apps Talkies can’t read otherwise. Needs Screen Recording", "names", "The picture is read on this Mac and never kept."],
  ["native_language_beta", "Try seven more languages with native Nano", "German, French, Spanish, Italian, Portuguese, Dutch and Polish. Choose a language and native Nano explicitly", "native-language", "Beta for dictation on this computer. Automatic language detection, meetings and voice notes keep their usual models. Turning this on does not download or choose a model."],
  ["stable_live_words", "Steadier live words", "Waits about 0.4 seconds before showing a stable preview. Needs Shows words as you speak and streaming live words", "dictate", "For Parakeet streaming on Apple silicon. May show words later with fewer changes. The final transcription and paste work as before."],
  ["streaming_dictation", "Uses streaming for live words (experimental)", "Apple silicon with Parakeet. Turn on Shows words as you speak to try it", "dictate", "Processes new audio while you talk. Live words may miss speech. The final transcription still reads the recording normally, including your vocabulary checks. Other models keep their usual live words."],
  ["live_words", "Shows words as you speak", "In the pill, the small bar on screen while you talk. What’s pasted is the final transcription", "dictate"],
  ["copy_while_talking", "Adds what you copy while you talk", "Say “what does this mean”, copy something, and it goes in below your words, as [1]", "dictate", "Each copy shows above the pill: click it to leave it out. Text and files only, never pictures or what a password manager copies. If a model rewrites your words as you dictate, it gets your sentence and not the copies."],
  ["sound_cues", "Start and stop tones", "A rising tone when the mic is ready. A falling tone when it stops, unless you hear a spoken prompt.", "dictate"],
  ["spoken_cues", "Spoken recording prompts", "For voice notes and dictation started hands-free. Wait for the start prompt to finish. Held keys and commands use quick tones.", "dictate", "Says “Starting recording” before the mic opens and “Recording stopped” after it closes. Turn on tones too for a signal when the mic is ready."],
  ["meeting_prompts", "Spoken meeting prompts", "Says “Starting recording” just before capture and “Recording stopped” after. Others may hear your speakers.", "calls", "Adds a short delay before recording, including automatic starts. Wait for the recording indicator before speaking. Check the result separately to see if it was saved. Ask everyone for permission yourself."],
  ["return_finishes", "Return finishes and sends", "Hands-free only. With Shift it finishes and only pastes", "dictate", "While you dictate without a key held, Return doesn’t reach the app, unless you typed something there in the last 2 seconds. If words may be missing, the text is pasted and not sent."],
  ["check_edits", "Checks each edit before it’s pasted", "If the model changes a name, a number or a “not”, your own words are pasted", "editing", "The same if it answers you, or does what you said instead of writing it. History keeps its version."],
  ["hold_hotkey", "Listens for the talk key", "When off, only the shortcuts start a dictation", "keys"],
  ["keep_dictation_audio", "Keeps dictation audio", "So you can listen, and transcribe again, from History", "recordings"],
  ["keep_note_audio", "Keeps voice note audio", "Beside the note’s text, to listen to again", "recordings"],
  ["keep_meeting_audio", "Keeps meeting audio", "To listen to again, and to tell voices apart once more", "recordings"],
  ["live_transcription", "Transcribes meetings and notes as they record", "So they’re ready moments after you stop", "transcript"],
  ["separate_channels", "Transcribe your mic and the call separately", "Keep more of what people say at the same time. Processing the entire call takes about 1.6× as long.", "transcript"],
  ["adaptive_channels", "Only during interruptions (beta)", "Separate the tracks when voices overlap. If Talkies detects echo, it switches back to mixed audio.", "transcript"],
  ["auto_analyze_meetings", "Analyze new meetings automatically", "Writes summaries, decisions and action items after a meeting, private ones too, with a local model: the one you name, or one Talkies offers. Cloud providers are run manually.", "meeting-notes"],
  ["separate_speakers", "Tells the people on a call apart", "After a meeting, each voice gets its own label", "voices"],
  ["live_speakers", "Labels the speakers during the call", "Speaker 1, 2… in the live transcript", "voices", "Uses one processor core at most, and about 0.7 GB of memory. The voices are told apart again after the meeting."],
  ["remember_voices", "Remember voices across meetings", "Off by default. Turn on after getting permission to save local voiceprints, including your own", "voices", "When on, Talkies learns your voice from saved dictations and remembers named speakers. Audio retention choices leave this switch unchanged. Turning it off stops learning and matching, and leaves saved profiles in place. Forget voice removes a saved profile."],
  ["search_by_meaning", "Finds answers by meaning", "Ask when you’ll ship, and find “The release goes live on Monday”", "finding", "For Ask your meetings. Private meetings are never read."],
  ["search_by_meaning_older", "Reads older meetings too", "When off, meetings from before the last 90 days are found by their words alone", "finding"],
  ["stop_with_call", "Stops recording when the call ends", "When a Zoom, Teams or Meet call ends, the meeting is saved", "calls"],
  ["open_live_panel", "Opens the live panel when a meeting starts", "The live transcript and the meeting’s chat, in a small window", "calls", "It stays above the others where the desktop allows it. Show Live Panel in the top bar’s menu opens it any time."],
  ["never_send", "Never send anything", "Also stops whatever you turn on later. Dictation works as before", "privacy", "Write-ups, edits and answers by Claude or Codex, Slack, Notion and webhooks, assistants reading from Talkies, handing a meeting to an app, pages and words you share as a file, calendar addresses, and downloads."],
  ["hide_words_in_menu", "Hides my words in the menu", "For when others see your screen: it says how many words you said, not which", "privacy"],
  ["offline", "Never goes online to transcribe", "When off, a speech model that isn’t here may be downloaded as it loads", "network", "The Download button works either way."],
  ["mcp_allow_changes", "Lets AI assistants rename speakers, add notes, words and to-dos", "When off, assistants can only read", "assistants", "Through Talkies’ MCP server (talkies mcp), in Claude Code, Codex and others. Never in private or discarded meetings. The Dictionary page says which words an assistant added, and To-dos what it ticked or added."],
  ["mcp_ask_by_voice", "Lets AI assistants ask you a question by voice", "The pill shows the question and who asks. Hold the talk key to answer, or decline", "assistants", "Your answer goes to that assistant and is not pasted. Talkies never starts listening by itself."],
  ["check_for_updates", "Checks for updates once a day", "Tells you when there is a newer Talkies. Nothing is downloaded until you click", "updates", "Asks GitHub which releases there are. GitHub sees this computer’s network address, as any website does; nothing about you or your recordings is sent."],
  ["restore_clipboard", "Puts back what was on the clipboard", "After pasting a dictation", "advanced"],
  ["vad_filter", "Skips silence before Whisper transcribes", "Whisper makes up fewer words in long pauses", "speech", "Parakeet finds the speech itself."],
];

// Mac only: Linux reads windows through AT-SPI and has no OCR (linux_context.py), and its
// clipboard doesn't say that it has changed without being read (while_talking.py); nor can
// Talkies keep a key from the app there (return_key.py).
const MAC_SWITCHES = new Set(["streaming_dictation", "stable_live_words", "screen_ocr", "copy_while_talking", "return_finishes"]);
// On the Mac one listener hears the talk key and the Control+Command shortcuts alike.
const MAC_DETAILS = {
  hold_hotkey: "When off, the Control+Command shortcuts are off too: start from the menu bar or the pill",
  open_live_panel: "The live transcript and the meeting’s chat over the call. ⌃⌘L opens it any time",
};
const MAC_MORE = { open_live_panel: "So does Show Live Panel in the menu bar." };

// A group's switches; ``skip`` leaves some out, and ``only`` draws just those, whatever their
// group (Cleanup's Custom).
function switchRows(switches, group, { skip = null, only = null } = {}) {
  const wanted = ([key, , , where]) => (only ? only.has(key) : where === group && !skip?.has(key));
  return SWITCHES.filter((spec) => wanted(spec) && spec[0] in switches && (mac() || !MAC_SWITCHES.has(spec[0]))).flatMap(([key, label, detail, , more = ""]) => {
    if (mac() && MAC_DETAILS[key]) detail = MAC_DETAILS[key];
    if (mac() && MAC_MORE[key]) more = MAC_MORE[key];
    if (key === "spoken_edits" && onWayland()) detail = `${detail}. Not in Wayland apps yet: log in with Ubuntu on Xorg for it`;
    const on = Boolean(switches[key]);
    if (key === "adaptive_channels" && !switches.separate_channels) return [];
    if (key === "search_by_meaning") return meaningRows(label, detail, on, more);
    if (key === "search_by_meaning_older") return olderMeaningRow(label, detail, on, switches);
    const row = settingRow(key, label, detail, toggle("option", key, label, on), { more });
    if (key === "sound_cues" && S.page === "settings") return [row, `<div class="fr" data-row="preview-tones"><span><b>Hear recording tones</b><span class="s">Preview the start and stop. No recording. Keep your usual output volume.</span></span><button type="button" class="btn" data-action="setup-tones" data-focus="preview-tones"${S.previewingPrompts ? " disabled" : ""}>${S.previewingPrompts ? "Playing…" : "Play tones"}</button></div>`];
    const screen = key === "screen_ocr" && on ? S.service?.screen_recording : null;
    if (!screen || screen === "unknown") return [row];
    // Without Screen Recording there is simply no screen reading: say so, and where to allow it.
    return [
      row,
      screen === "authorized"
        ? `<div class="fr"><span><b>Screen Recording</b><span class="s">Talkies may read the window you dictate into</span></span><span class="v ok">Allowed</span></div>`
        : `<div class="fr"><span><b>Screen Recording</b><span class="s warn">Needed to read the screen. Allow Talkies in System Settings, then quit and reopen it.</span></span><a class="btn" href="x-apple.systempreferences:com.apple.preference.security?Privacy_ScreenCapture">Open Settings</a></div>`,
    ];
  });
}

// Where a dictation goes. What only matters with another switch on is shown with it.
function landingRows(switches, options) {
  if (!("paste" in switches)) return [];
  const only = (...keys) => switchRows(switches, null, { only: new Set(keys) });
  if (!switches.paste) return only("paste");
  return [
    ...only("paste"),
    ...optionRows(options, ["paste_where", "look_over"]),
    ...only("fit_cursor"),
    ...only("readable_terminals"),
    ...only("voice_routing"),
    ...(switches.voice_routing ? [...optionRows(options, ["app_aliases"]), ...only("voice_routing_return")] : []),
  ];
}

const minutes = (n) => (n >= 60 && n % 60 === 0 ? `${n / 60} ${plural(n / 60, "hour")}` : `${n} ${plural(n, "minute")}`);
const RETENTION_DAYS = [[1, "1 day"], [7, "1 week"], [14, "2 weeks"], [30, "1 month"], [90, "3 months"], [365, "1 year"], [0, "Always"]];

function meetingTimezoneChoices() {
  // Older webviews still offer the common zones. The service validates the saved name.
  let supported = [];
  try { supported = Intl.supportedValuesOf?.("timeZone") || []; } catch { /* use the common zones */ }
  const common = ["America/New_York", "America/Chicago", "America/Denver", "America/Los_Angeles", "America/Toronto", "America/Sao_Paulo", "Europe/London", "Europe/Paris", "Europe/Berlin", "Africa/Johannesburg", "Asia/Dubai", "Asia/Kolkata", "Asia/Singapore", "Asia/Shanghai", "Asia/Tokyo", "Australia/Sydney", "Pacific/Auckland"];
  const zones = [...new Set([...common, ...supported])].sort();
  return [["", "EST · UTC−05:00 (default)"], ["UTC", "UTC"], ...zones.map((zone) => [zone, zone.replaceAll("_", " ")])];
}

// Settings with a value (config.CHOICES, NUMBERS, TEXTS): [label, detail, choices or a text
// field's placeholder, what goes behind its "i"]. A number's choices are [value, name]; one set by hand is added to them.
const OPTIONS = {
  paste_where: ["If you move while it’s transcribing", "Your words can follow you, or stay with the field you started in", [["follow", "Paste where I am now"], ["ask", "Ask me where"], ["return", "Go back and paste"]], "Asking means nothing is pasted anywhere but the field you started in. If Talkies can’t tell which that was, it asks."],
  look_over: ["Look over a long dictation", "See it in blocks, leave some out or move them", [["offer", "Offer it once pasted"], ["always", "Always, before it’s pasted"], ["off", "Don’t offer it"]], "For hands-free dictations of a minute or more. Nothing is rewritten, and History keeps all of it. In a terminal, what was pasted can’t be changed any more: choose Always, here or in a mode of your own."],
  app_aliases: ["Your names for apps", "What you say, then the app’s name", "editor = Visual Studio Code, chat = Slack"],
  your_name: ["Your name", "Stands where a write-up says “You”, when you share it", "Your name", "In what you read yourself, you stay “You”."],
  typing_wpm: ["Your typing speed", "Time saved is worked out from this", [[20, "20 words a minute"], [30, "30 words a minute"], [40, "40, about average"], [50, "50 words a minute"], [60, "60 words a minute"], [80, "80 words a minute"], [100, "100 words a minute"]]],
  dictation_text: ["How dictations are transcribed", "In one go, fewer words are misheard", [["whole", "In one go when you let go"], ["pieces", "Joined from parts transcribed as you speak"], ["pauses", "In one go at each pause, ready when you let go; uses more battery"]], "For dictations over 12 seconds. When one go would take over 0.3 seconds longer, the text is joined from parts all the same."],
  // Drawn by the Modes page, with the modes there are.
  default_mode: ["Default mode", "Used when no other mode is", ""],
  max_dictation_minutes: ["Stops a dictation after", "So a stuck key can’t record for ever", [[5, "5 minutes"], [10, "10 minutes"], [20, "20 minutes"], [30, "30 minutes"], [60, "1 hour"], [0, "No limit"]]],
  finish_when_quiet: ["Finishes when you stop talking", "Hands-free only. It counts down on the pill first, and goes on if you speak", [["off", "No, I finish it myself"], ["short", "After 2.5 seconds, short"], ["normal", "After 3.5 seconds, normal"], ["long", "After 6 seconds, long"]], "It listens for a voice, so a fan or a keyboard doesn’t keep it on. Nothing is sent unless you say “press enter”. Voice notes, meetings and answers to an agent go on until you end them."],
  other_sound: ["Other sound while you dictate", "Put back afterwards. For voice notes too, never meetings", [["leave", "Leave it"], ["lower", "Turn it down"], ["mute", "Mute it"], ["pause", "Pause music, mute the rest"]]],
  note_key: ["Voice note key", "Held with the talk key, records a voice note", [["", "None"], ..."abcdefghijklmnopqrstuvwxyz".split("").map((k) => [k, k.toUpperCase()])]],
  pause_key: ["Pause key", "With Control and Command, pauses a hands-free dictation, a voice note or a meeting, and goes on with it", [["", "None"], ..."abdefghijknopqrstuwxyz".split("").map((k) => [k, `⌃⌘${k.toUpperCase()}`])]],
  // Without the letters that Talkies or macOS has with these keys (panel.py TAKEN).
  panel_key: ["Find what you said, from any app", "Pressed with ⌃⌘, opens a small panel over the app you’re in", [["", "None"], ..."abeghijknoprstuwxyz".split("").map((k) => [k, `⌃⌘${k.toUpperCase()}`])]],
  agent_key: ["Key to a waiting agent", "With Control and Command, goes to the coding agent waiting longest, then the next", [["", "None"], ..."abdefghijknopqrstuwxyz".split("").map((k) => [k, `⌃⌘${k.toUpperCase()}`])], "Your agent tells Talkies through a hook you add to it once: “Hear that it waits” in the guide to coding agents (docs/agent-loop.md). While none waits, the key is left to the app you’re in."],
  talk_button: ["Talk with a mouse button", "Held as the talk key is; both work", [["off", "None"], ["back", "Back button"], ["forward", "Forward button"]]],
  correct_key: ["Correct the last dictation", "Held with the talk key: say the right word, and only that is changed", [["shift", "Shift"], ["control", "Control"], ["alt", "Alt"], ["super", "Super"], ["off", "Off"]]],
  // Drawn by commandKeyRow.
  command_key: ["Command Mode key", "Select text in any app, press it, say what to do, press it again", "", "“Make this shorter”, “translate to Spanish”. The result replaces the selection; with nothing selected, it is typed at the cursor. The model chosen under Rewriting writes it."],
  read_key: ["Shortcut", "Reads the text you selected, or your last dictation. Press it again to stop", ""],
  read_voice: ["Voice", "One of this computer’s own; nothing is sent anywhere", ""],
  read_speed: ["Speed", "", [0.8, 1, 1.25, 1.5, 2].map((speed) => [speed, `${speed}×`])],
  dictation_text_retention_days: ["Keeps dictations for", "Older ones are deleted for good, words and all. Those in a folder stay, and so do voice notes and meetings", [[0, "Always"], [365, "1 year"], [90, "3 months"], [30, "1 month"], [7, "1 week"], [1, "1 day"]]],
  dictation_audio_retention_days: ["Keeps dictation audio for", "Older audio is deleted; the text stays", RETENTION_DAYS],
  note_audio_retention_days: ["Keeps voice note audio for", "Older audio is deleted; the text stays", RETENTION_DAYS],
  meeting_audio_retention_days: ["Keeps meeting audio for", "Older audio is deleted; the transcript, your notes and the write-up stay", RETENTION_DAYS],
  // Drawn by the page of what left (ledger.js).
  left_retention_days: ["Keeps each line for", "Older lines are removed for good. A new choice takes effect within the hour", [[0, "Always"], [365, "1 year"], [90, "90 days"], [30, "30 days"]]],
  meeting_detection: ["When a call starts", "Automatic recording starts without asking you. Talkies doesn’t notify others. Tell them first and get any permission you need", [["notify", "Offer to record it"], ["calendar", "Record it if it’s in my calendar"], ["zoom_meet", "Record Zoom and Google Meet, ask for others"], ["auto", "Record all calls, ask for FaceTime"], ["off", "Do nothing"]]],
  always_record: ["Always record these calls", "Apps by name, with commas between", "Zoom, Google Meet", "Recorded whatever the choice above, unless that is Do nothing. Leave it empty for none."],
  meeting_timezone: ["Meeting time zone", "The date and time shown with each meeting title", meetingTimezoneChoices(), "EST stays at UTC−05:00 all year. Choose America/New_York for Eastern Time with daylight saving. The choice applies to past and future meetings."],
  speaker_separation: ["How voices are told apart", "Two ways to work out who spoke when. Automatic takes the better one you have", [["auto", "Automatic"], ["nemotron", "Newer (Nemotron)"], ["classic", "Older (pyannote)"]], "Both run on this computer. The newer one is a separate download."],
  transform_timeout_seconds: ["Waits for a rewrite", "Then pastes what you said as it is", [[2, "2 seconds"], [4, "4 seconds"], [6, "6 seconds"], [10, "10 seconds"], [20, "20 seconds"]]],
  cloud_edit_timeout_seconds: ["Waits for a rewrite", "Then pastes what you said as it is", [[10, "10 seconds"], [20, "20 seconds"], [30, "30 seconds"], [60, "1 minute"], [120, "2 minutes"]]],
  edit_provider_model: ["Model for editing", "Leave it empty for the usual one", "sonnet"],
  // Drawn by shadowGroup, with SHADOW_MODEL's words for the provider chosen.
  shadow_model: ["Model", "The second cleanup’s model, or the editor’s .gguf file", ""],
  notes_model_url: ["Model server", "Leave it empty, and Talkies finds one by itself", "http://127.0.0.1:11434/v1", "It looks for Ollama, LM Studio and llama-server."],
  notes_model: ["Model for meeting notes", "A model name, or the full path to a local .gguf file", "llama3.2", "Leave it empty for the server’s first model. With Model server empty, a .gguf file runs on this computer using an installed llama-server."],
  notes_provider_model: ["Model for meeting notes", "Leave it empty for your plan’s usual one", "sonnet"],
  clipboard_restore_delay_ms: ["Puts it back after", "Longer, if a slow app pastes what was there before", [[150, "0.15 seconds"], [350, "0.35 seconds"], [750, "0.75 seconds"], [1500, "1.5 seconds"]]],
  model_idle_timeout_seconds: ["Frees the speech model’s memory after", "After this long without using it. Adaptive waits 30 minutes, or 5 when memory is low. The next dictation waits for it to load", [[-1, "Adaptive"], [300, minutes(5)], [1800, minutes(30)], [7200, minutes(120)], [0, "Never"]]],
  system_audio_app: ["Record audio from one app", "A meeting then has your microphone and the sound of this app alone, from the next one on", "us.zoom.xos", "Browsers and FaceTime aren’t in the list: their sound comes from a helper with an ID of its own. For a call there, choose all of the Mac’s sound."],
  recorder: ["Records with", "Automatic uses the ffmpeg program", [["auto", "Automatic"], ["ffmpeg", "ffmpeg program"], ["pyav", "Built-in recorder (PyAV)"]]],
  sample_rate: ["Sample rate", "The speech models hear 16 kHz. Other rates turn off live transcription", [[16000, "16 kHz"], [22050, "22.05 kHz"], [32000, "32 kHz"], [44100, "44.1 kHz"], [48000, "48 kHz"]]],
  channels: ["Microphone channels", "Meetings always record two, you and the call", [[1, "Mono"], [2, "Stereo"]]],
  device: ["Runs Whisper on", "Automatic uses the NVIDIA graphics card", [["auto", "Automatic"], ["cpu", "Processor (CPU)"], ["cuda", "NVIDIA graphics card (CUDA)"]]],
  compute_type: ["Whisper precision", "Lower is faster and uses less memory", [["auto", "Automatic"], ["int8", "8-bit (int8)"], ["int8_float16", "8-bit, 16-bit maths (int8_float16)"], ["float16", "16-bit (float16)"], ["float32", "32-bit (float32)"]]],
  cpu_threads: ["Processor threads", "For Parakeet and Whisper. Automatic leaves two cores free", [[0, "Automatic"], [2, "2"], [4, "4"], [6, "6"], [8, "8"], [12, "12"], [16, "16"]]],
  beam_size: ["How widely Whisper searches", "Wider is a little more careful, and slower", [[1, "1 (fastest)"], [2, "2"], [3, "3"], [5, "5 (most careful)"]], "Parakeet doesn’t use it."],
  initial_prompt: ["Words Whisper should expect", "After “Glossary:”, they are also spelled your way", "Glossary: Talkies, Kubernetes.", "Parakeet takes no such hint, but the words after “Glossary:” are spelled your way with it too."],
};
// On a Mac, Parakeet runs on the GPU with MLX: the CPU threads are Whisper's alone.
const MAC_CORRECT_KEYS = { control: "⌃ Control", alt: "⌥ Option", shift: "⇧ Shift", super: "⌘ Command" };
const MAC_OPTION_DETAILS = {
  recorder: "Automatic is Talkies’ own recorder, which keeps every sample",
  cpu_threads: "For Whisper; Parakeet runs on the graphics chip. Automatic leaves two cores free",
};
// Said under a choice that costs something here, while it is chosen.
const MAC_OPTION_WARNINGS = {
  recorder: { ffmpeg: "On a Mac the ffmpeg program loses about a tenth of what you say. Choose Automatic unless you are testing it." },
};

// The recorder chosen (in config.toml, or before it was uninstalled) isn't here: nothing records.
const noFfmpeg = () => `The ffmpeg program isn’t on ${where()}, so nothing can be recorded. ${mac() ? "Choose Automatic, or run: brew install ffmpeg" : "Choose another, or run: sudo apt install ffmpeg"}`;

// ``offered``: the values this computer has for some (settings.choices). A setting with only
// one is left out, unless what is chosen isn't one of them (a config from another computer):
// then it shows, so another can be picked.
function optionRows(options, keys, offered = {}) {
  const here = (key) => offered?.[key] || null;
  return keys
    .filter((key) => key in options && OPTIONS[key] && !(here(key) && here(key).length < 2 && here(key).includes(options[key])))
    .map((key) => {
      let [label, detail, choices, more = ""] = OPTIONS[key];
      if (mac() && MAC_OPTION_DETAILS[key]) detail = MAC_OPTION_DETAILS[key];
      if (key === "talk_button" && S.hotkey?.talk_button_reaches_apps) detail += ". The app in front gets the click too: a browser also goes back or forward";
      if (here(key) && Array.isArray(choices)) choices = choices.filter(([v]) => here(key).includes(v));
      if (mac() && key === "correct_key") choices = choices.map(([v, name]) => [v, MAC_CORRECT_KEYS[v] || name]);
      const value = options[key];
      const missing = key === "recorder" && value === "ffmpeg" && here(key) && !here(key).includes(value);
      const warning = missing ? noFfmpeg() : mac() ? MAC_OPTION_WARNINGS[key]?.[value] : "";
      let control;
      if (Array.isArray(choices)) {
        const named = OPTIONS[key][2].find?.(([v]) => String(v) === String(value))?.[1];
        const extra = here(key) && named ? `${named} (not on this computer)` : key === "typing_wpm" ? `${fmt(value)} words a minute` : typeof value === "number" ? `${fmt(value)} (set by hand)` : String(value);
        const list = choices.some(([v]) => String(v) === String(value)) ? choices : [...choices, [value, extra]];
        control = `<select class="pop" data-input="option" data-key="${key}" data-number="${typeof value === "number"}" aria-label="${esc(label)}">${list
          .map(([v, name]) => `<option value="${esc(String(v))}"${String(v) === String(value) ? " selected" : ""}>${esc(name)}</option>`)
          .join("")}</select>`;
      } else {
        const typed = key in S.optDraft ? S.optDraft[key] : value || "";
        control = `<input class="field" data-input="option-text" data-key="${key}" value="${esc(typed)}" placeholder="${esc(choices)}" aria-label="${esc(label)}" spellcheck="false" autocomplete="off">`;
      }
      return `${settingRow(key, label, detail, control, { more })}${warning ? `<p class="why">${esc(warning)}</p>` : ""}`;
    });
}

// The one app a meeting's sound is taken from: picked from those on this Mac (S.soundApps), or by
// its ID, for one kept elsewhere. S.soundOther: the field for the ID is open.
function soundAppRows(options) {
  const key = "system_audio_app";
  if (!(key in options)) return [];
  if (!S.soundApps) return optionRows(options, [key]); // an older service, or not read yet
  const [label, detail, , more] = OPTIONS[key];
  const value = options[key] || "";
  const known = !value || S.soundApps.some((app) => app.id === value);
  const one = (id, name) => `<option value="${esc(id)}"${!S.soundOther && id === value ? " selected" : ""}>${esc(name)}</option>`;
  const group = (name, apps) => (apps.length ? `<optgroup label="${name}">${apps.map((app) => one(app.id, app.name)).join("")}</optgroup>` : "");
  const list = `<select class="pop" data-input="sound-app" data-focus="sound-app" aria-label="${esc(label)}">${one("", "All of the Mac’s sound")}${known ? "" : one(value, value)}${group("Call apps", S.soundApps.filter((app) => app.calls))}${group("Other apps", S.soundApps.filter((app) => !app.calls))}<option value="other"${S.soundOther ? " selected" : ""}>Another app, by its ID…</option></select>`;
  const rows = [settingRow(key, label, detail, list, { more })];
  if (S.soundOther) {
    const typed = key in S.optDraft ? S.optDraft[key] : value;
    rows.push(settingRow("sound-app-id", "The app’s bundle ID", "As in us.zoom.xos", `<input class="field" data-input="option-text" data-key="${key}" data-focus="sound-app-id" value="${esc(typed)}" placeholder="us.zoom.xos" aria-label="The app’s bundle ID" spellcheck="false" autocomplete="off">`));
  }
  return rows;
}

async function pickSoundApp(value) {
  S.soundOther = value === "other";
  delete S.optDraft.system_audio_app;
  if (!S.soundOther) {
    await setValue("system_audio_app", value);
    return;
  }
  updatePage();
  nodes.page.querySelector('[data-focus="sound-app-id"]')?.focus();
}

async function typeSoundApp(value) {
  await setValue("system_audio_app", value);
  if (optionNow("system_audio_app") !== value) return; // refused: it stays, to be put right
  S.soundOther = false; // the list has it now
  const here = document.activeElement?.dataset?.focus === "sound-app-id";
  if (here) document.activeElement.blur(); // a field being typed in is never drawn anew
  updatePage();
  if (here) nodes.page.querySelector('[data-focus="sound-app"]')?.focus();
}

async function loadSoundApps() {
  if (!mac()) return;
  try {
    S.soundApps = (await getJson("/api/sound-apps")).apps || null;
    if (S.page === "settings") updatePage();
  } catch {
    S.soundApps = null; /* an older service: the ID is typed */
  }
}

// Saves a switch or a choice, and what the page has to look at again because of it.
async function saveOption(key, value, { within = 0 } = {}) {
  const response = await sendJson("/api/options", "POST", { key, value }, { within });
  S.settings = response.settings || S.settings;
  delete S.optDraft[key];
  if (key === "notes_model_url" || key === "notes_model" || key === "notes_provider_model") await loadNotesModel({ fresh: true });
  if (key === "meeting_timezone") {
    // Re-read dated titles on the next visit, including a previously selected folder.
    S.lists.history.stale = true;
    S.meetings = null;
    S.mtgIn.items = null;
  }
  if (key === "typing_wpm") {
    S.insights.clear(); // time saved is counted again at the new speed
    await load(S.page);
  }
  if (key === "never_send") await neverSendChanged();
  if (["language", "model", "meeting_model", "microphone", "native_language_beta"].includes(key)) await loadSpeech();
  return response.settings || {};
}

async function setValue(key, value) {
  const was = optionNow(key);
  if (was !== value && unattendedRecording(key, value)) return openRecordConsent({ key, value, was });
  try {
    const { pending } = await saveOption(key, value);
    if (pending) showToast("Saved. It applies once this recording ends");
    if (!didOption(key, was, value, { quiet: Boolean(pending) }) && !pending) showToast("Saved");
  } catch (error) {
    showToast(error.message, "error");
  }
  updatePage();
}

async function setOption(button, key = button.dataset.key, value = button.getAttribute("aria-checked") !== "true") {
  button.setAttribute("aria-checked", String(value));
  const was = optionNow(key);
  try {
    const { pending } = await saveOption(key, value);
    didOption(key, was, value, { quiet: true }); // the switch says it
    // These show or hide a setting of their own.
    if (/^keep_/.test(key) || ["remember_voices", "separate_speakers", "separate_channels", "search_by_meaning"].includes(key)) updatePage();
    if (key === "screen_ocr" && value) setTimeout(loadHealth, 1500); // macOS has asked by then
    if (pending) showToast("Saved. It applies once this recording ends");
  } catch (error) {
    button.setAttribute("aria-checked", String(!value));
    showToast(error.message, "error");
  }
}

const STATUS_LABELS = { pasted: "Pasted", saved: "Saved", cancelled: "Cancelled", failed: "Not written" };
