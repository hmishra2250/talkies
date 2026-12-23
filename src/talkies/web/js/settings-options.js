"use strict";

// Each switch says what happens when it is on, in the group Settings shows it in.
const SWITCHES = [
  ["paste", "Pastes into the app you’re using", "When off, copies to the clipboard instead", "where"],
  ["readable_terminals", "Keeps long dictations readable in coding agents", "Claude Code and Codex fold a long paste away. In a terminal it’s pasted in short pieces instead, about a third of a second apart", "where"],
  ["fit_cursor", "Fits your words around the cursor", "The first capital, the space before and the full stop, from the text either side. Not in terminals; nothing is stored", "where"],
  ["voice_routing", "Types in the app you name", "“Type in Slack, running late” goes to Slack if it’s open. A name it can’t place is typed as you said it", "where"],
  ["voice_routing_return", "Sends to the app you name too", "“Press enter” at the end presses Return there, in an app you weren’t looking at", "where"],
  ["remove_fillers", "Leaves out “um” and “uh”", "", "dictate"],
  ["remove_verbal_tics", "Leaves out verbal tics", "“You know”, “I mean”, filler “like” and words said twice", "dictate"],
  ["backtrack", "Keeps the words you correct to", "“Tuesday, no, Wednesday” keeps Wednesday; “scratch that” takes back the last words", "dictate"],
  ["press_enter_command", "Presses Return when you say “press enter”", "At the end of a dictation, after pasting", "dictate"],
  ["spoken_edits", "Edits your last dictation when you say so", "Say only “change … to …”, “replace … with …”, “delete that”, “undo that”, “delete the last word” or “sentence”, “capitalize that” or “make that a list”, within 2 minutes, in the same app", "dictate"],
  ["spoken_lists", "Writes spoken lists as lists", "“First… second…” and “bullet point”", "dictate"],
  ["spoken_commands", "Writes spoken punctuation as marks", "“Comma”, “full stop”, “question mark” and “new line”", "dictate"],
  ["spoken_code", "Writes code you say as code", "“Snake case user id” is user_id, “dash dash force” is --force, “src slash index dot ts” is src/index.ts", "dictate"],
  ["spoken_numbers", "Writes developers’ numbers as digits", "“Port eighty eighty” is port 8080, “Python three point twelve” is Python 3.12. “Twenty people” stays", "dictate"],
  ["file_mentions", "Writes files as @ mentions", "“At file auth provider” is @src/AuthProvider.tsx, which coding agents open. For the folders allowed in Dictionary", "dictate"],
  ["spell_vocabulary", "Spells your dictionary words your way", "Even when they’re misheard a little", "dictate"],
  ["context_awareness", "Spells names as they appear on screen", "Reads the window you’re dictating into; nothing is stored", "dictate"],
  ["screen_ocr", "Reads the screen when an app shows no text", "For names in apps Accessibility can’t read. Needs Screen Recording; the picture is read on this Mac and never kept", "dictate"],
  ["learn_from_edits", "Learns from your fixes", "Fix a dictation where you dictated it, and Talkies offers to add the word to your dictionary; only the dictation is compared", "dictate"],
  ["sound_cues", "Plays a tone when recording starts and stops", "", "dictate"],
  ["live_words", "Shows words as you speak", "In the pill while you hold the key; what’s pasted is the final transcription", "dictate"],
  ["check_edits", "Checks each edit before it’s pasted", "If the model answers you, does what you said, or changes a name, a number or a “not”, your own words are pasted. History keeps its version", "editing"],
  ["hold_hotkey", "Listens for the talk key", "When off, only the shortcuts start a dictation", "keys"],
  ["keep_dictation_audio", "Keeps dictation audio", "So you can listen, and transcribe again, from History", "recordings"],
  ["keep_note_audio", "Keeps voice note audio", "Beside the note’s text, to listen to again", "recordings"],
  ["keep_meeting_audio", "Keeps meeting audio", "To listen to again, and to tell voices apart once more", "recordings"],
  ["live_transcription", "Transcribes meetings and notes as they record", "So they’re ready moments after you stop", "recordings"],
  ["separate_speakers", "Tells the people on a call apart", "After a meeting, each voice gets its own label", "meetings"],
  ["live_speakers", "Labels the speakers during the call", "Speaker 1, 2… in the live transcript, on one core at most and about 0.7 GB of memory; told apart again after the meeting", "meetings"],
  ["remember_voices", "Remembers the voices you name", "Names them in later meetings; voiceprints stay on this device", "meetings"],
  ["search_by_meaning", "Finds answers by meaning", "Ask your meetings finds “The release goes live on Monday” when you ask when you’ll ship. Private meetings are never read", "meetings"],
  ["search_by_meaning_older", "Reads older meetings too", "To find answers by meaning in them. When off, only the last 90 days are read, and older meetings are found by their words alone", "meetings"],
  ["stop_with_call", "Stops recording when the call ends", "When Talkies sees a Zoom, Teams or Meet call end, the meeting recording stops and is saved", "meetings"],
  ["open_live_panel", "Opens the live panel when a meeting starts", "The live transcript and the meeting’s chat in a small window, kept above the others where the desktop allows it. Show Live Panel in the top bar’s menu opens it any time", "meetings"],
  ["separate_channels", "Transcribes your mic and the call separately", "In meetings: keeps more of two people talking at once, and takes about 1.6× the processing time", "meetings"],
  ["never_send", "Never send anything", "Stops every way out: write-ups, edits and answers by Claude or Codex, Slack, Notion and webhooks, assistants reading from Talkies, handing a meeting to an app, calendar addresses, and downloads. Dictation works as before", "privacy"],
  ["restore_clipboard", "Puts back what was on the clipboard", "After pasting a dictation", "advanced"],
  ["mcp_allow_changes", "Lets AI assistants rename speakers and add notes", "Through Talkies’ MCP server (talkies mcp), in Claude Code, Codex and others. Never in private or discarded meetings. When off, assistants can only read", "advanced"],
  ["check_for_updates", "Checks for updates once a day", "Asks GitHub which releases there are, and tells you when there is a newer Talkies. GitHub sees this computer’s network address, as any website does; nothing about you or your recordings is sent. Nothing is downloaded until you click", "updates"],
  ["mcp_ask_by_voice", "Lets AI assistants ask you a question by voice", "Through the same server. The pill shows the question and who asks: hold the talk key to answer, or decline. Your answer goes to that assistant and is not pasted. Talkies never starts listening by itself", "advanced"],
  ["vad_filter", "Skips silence before Whisper transcribes", "Whisper makes up fewer words in long pauses. Parakeet finds the speech itself", "speech"],
  ["offline", "Never goes online to transcribe", "When off, a speech model that isn’t downloaded may be fetched as it loads. Download works either way", "speech"],
];

// Mac only: Linux reads windows through AT-SPI and has no OCR (linux_context.py).
const MAC_SWITCHES = new Set(["screen_ocr"]);
// On the Mac one listener hears the talk key and the Control+Command shortcuts alike.
const MAC_DETAILS = {
  hold_hotkey: "When off, the Control+Command shortcuts are off too: start from the menu bar or the pill",
  open_live_panel: "The live transcript and the meeting’s chat in a small window over the call. Show Live Panel in the menu bar, or ⌃⌘L, opens it any time",
};

// A group's switches; ``skip`` leaves some out (the cleanup switches, under Cleanup), and
// ``only`` draws just those, whatever their group (Cleanup's Custom).
function switchRows(switches, group, { skip = null, only = null } = {}) {
  const wanted = ([key, , , where]) => (only ? only.has(key) : where === group && !skip?.has(key));
  return SWITCHES.filter((spec) => wanted(spec) && spec[0] in switches && (mac() || !MAC_SWITCHES.has(spec[0]))).flatMap(([key, label, detail]) => {
    if (mac() && MAC_DETAILS[key]) detail = MAC_DETAILS[key];
    const on = Boolean(switches[key]);
    if (key === "search_by_meaning") return meaningRows(label, detail, on);
    if (key === "search_by_meaning_older") return olderMeaningRow(label, detail, on, switches);
    const row = `<div class="fr"><span><b>${esc(label)}</b>${detail ? `<span class="s">${esc(detail)}</span>` : ""}</span><button type="button" class="sw" role="switch" aria-checked="${on}" data-action="option" data-key="${key}" aria-label="${esc(label)}"><span></span></button></div>`;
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
    ...optionRows(options, ["paste_where"]),
    ...only("fit_cursor"),
    ...only("readable_terminals"),
    ...only("voice_routing"),
    ...(switches.voice_routing ? [...optionRows(options, ["app_aliases"]), ...only("voice_routing_return")] : []),
  ];
}

const minutes = (n) => (n >= 60 && n % 60 === 0 ? `${n / 60} ${plural(n / 60, "hour")}` : `${n} ${plural(n, "minute")}`);
const RETENTION_DAYS = [[1, "1 day"], [7, "1 week"], [14, "2 weeks"], [30, "1 month"], [90, "3 months"], [365, "1 year"], [0, "Always"]];
// Settings with a value (config.CHOICES, NUMBERS, TEXTS): [label, detail, choices or a text
// field's placeholder]. A number's choices are [value, name]; one set by hand is added to them.
const OPTIONS = {
  paste_where: ["If you move while it’s transcribing", "Asking means nothing is pasted anywhere but the field you started in. If Talkies can’t tell the field, it asks", [["follow", "Paste where I am now"], ["ask", "Ask me where"], ["return", "Go back and paste"]]],
  app_aliases: ["Your names for apps", "What you say, then the app’s name", "editor = Visual Studio Code, chat = Slack"],
  typing_wpm: ["Your typing speed", "Time saved compares each dictation with typing it at this speed", [[20, "20 wpm"], [30, "30 wpm"], [40, "40 wpm, about average"], [50, "50 wpm"], [60, "60 wpm"], [80, "80 wpm"], [100, "100 wpm"]]],
  dictation_text: ["How dictations are transcribed", "For one over 12 seconds. In one go, fewer words are misheard; when that would add over 0.3 seconds, it is joined from parts all the same", [["whole", "In one go when you let go"], ["pieces", "Joined from parts transcribed as you speak"], ["pauses", "In one go at each pause, ready when you let go; uses more battery"]]],
  // Drawn by the Modes page, with the modes there are.
  default_mode: ["Default mode", "For every dictation nothing else chose a mode for", ""],
  max_dictation_minutes: ["Stops a dictation after", "A stuck key can’t record for ever", [[5, "5 minutes"], [10, "10 minutes"], [20, "20 minutes"], [30, "30 minutes"], [60, "1 hour"], [0, "No limit"]]],
  other_sound: ["Other sound while you dictate", "Put back as it was after. Voice notes too, never meetings", [["leave", "Leave it"], ["lower", "Turn it down"], ["mute", "Mute it"], ["pause", "Pause music, mute the rest"]]],
  note_key: ["Voice note key", "Held with the talk key, records a voice note", [["", "None"], ..."abcdefghijklmnopqrstuvwxyz".split("").map((k) => [k, k.toUpperCase()])]],
  talk_button: ["Talk with a mouse button", "Held as the talk key is; both work", [["off", "None"], ["back", "Back button"], ["forward", "Forward button"]]],
  correct_key: ["Correct the last dictation", "Held with the talk key: say the right word, and only that is changed", [["shift", "Shift"], ["control", "Control"], ["alt", "Alt"], ["super", "Super"], ["off", "Off"]]],
  read_key: ["Shortcut", "Reads the text you selected, or your last dictation. Press it again to stop", ""],
  read_voice: ["Voice", "One of this computer’s own; nothing is sent anywhere", ""],
  read_speed: ["Speed", "", [0.8, 1, 1.25, 1.5, 2].map((speed) => [speed, `${speed}×`])],
  dictation_audio_retention_days: ["Keeps dictation audio for", "Older audio is deleted; the text stays", RETENTION_DAYS],
  note_audio_retention_days: ["Keeps voice note audio for", "Older audio is deleted; the text stays", RETENTION_DAYS],
  meeting_audio_retention_days: ["Keeps meeting audio for", "Older audio is deleted; the transcript, your notes and the write-up stay", RETENTION_DAYS],
  // Drawn by the page of what left (ledger.js).
  left_retention_days: ["Keeps each line for", "Older lines are removed for good. A new choice takes effect within the hour", [[0, "Always"], [365, "1 year"], [90, "90 days"], [30, "30 days"]]],
  meeting_detection: ["When a call starts", "Zoom, Teams, FaceTime, Meet and other calls using the microphone", [["notify", "Offer to record it"], ["calendar", "Record it if it’s in my calendar"], ["zoom_meet", "Record Zoom and Google Meet, ask for others"], ["auto", "Record all calls, ask for FaceTime"], ["off", "Do nothing"]]],
  always_record: ["Always record these calls", "Whatever the choice above, unless it is Do nothing. Names with commas between; empty for none", "Zoom, Google Meet"],
  speaker_separation: ["How voices are told apart", "Automatic uses Nemotron once it’s downloaded", [["auto", "Automatic"], ["nemotron", "Nemotron"], ["classic", "Classic (pyannote)"]]],
  transform_timeout_seconds: ["Waits for the rewrite", "Then pastes what you said as it is", [[2, "2 seconds"], [4, "4 seconds"], [6, "6 seconds"], [10, "10 seconds"], [20, "20 seconds"]]],
  cloud_edit_timeout_seconds: ["Waits for the rewrite", "Claude Code or Codex; then pastes what you said as it is", [[10, "10 seconds"], [20, "20 seconds"], [30, "30 seconds"], [60, "1 minute"], [120, "2 minutes"]]],
  edit_provider_model: ["Model", "Empty uses the CLI’s default", "sonnet"],
  // Drawn by shadowGroup, with SHADOW_MODEL's words for the provider chosen.
  shadow_model: ["Model", "The shadow cleanup’s model, or the editor’s .gguf file", ""],
  notes_model_url: ["Model server", "Empty finds Ollama, LM Studio or llama-server by itself", "http://127.0.0.1:11434/v1"],
  notes_model: ["Model", "Empty uses the server’s first model", "llama3.2"],
  notes_provider_model: ["Model", "Empty uses the subscription’s default", "sonnet"],
  clipboard_restore_delay_ms: ["Restores the clipboard after", "Longer if a slow app pastes what was there before", [[150, "0.15 seconds"], [350, "0.35 seconds"], [750, "0.75 seconds"], [1500, "1.5 seconds"]]],
  model_idle_timeout_seconds: ["Releases the speech model after", "Its memory is freed when idle; the next dictation waits for it to load", [[300, minutes(5)], [1800, minutes(30)], [7200, minutes(120)], [0, "Never"]]],
  recorder: ["Records with", "Automatic uses the ffmpeg program. Applies at the next recording", [["auto", "Automatic"], ["ffmpeg", "ffmpeg program"], ["pyav", "Built-in recorder (PyAV)"]]],
  sample_rate: ["Sample rate", "The speech models hear 16 kHz; other rates turn off live transcription. Applies at the next recording", [[16000, "16 kHz"], [22050, "22.05 kHz"], [32000, "32 kHz"], [44100, "44.1 kHz"], [48000, "48 kHz"]]],
  channels: ["Microphone channels", "Meetings always record two, you and the call. Applies at the next recording", [[1, "Mono"], [2, "Stereo"]]],
  device: ["Runs Whisper on", "Automatic uses the NVIDIA GPU. Reloads the speech model between recordings", [["auto", "Automatic"], ["cpu", "CPU"], ["cuda", "NVIDIA GPU (CUDA)"]]],
  compute_type: ["Whisper precision", "Lower is faster and uses less memory. Reloads the speech model between recordings", [["auto", "Automatic"], ["int8", "8-bit (int8)"], ["int8_float16", "8-bit, 16-bit maths (int8_float16)"], ["float16", "16-bit (float16)"], ["float32", "32-bit (float32)"]]],
  cpu_threads: ["CPU threads", "For Parakeet and Whisper. Automatic leaves two cores free. Reloads the speech model between recordings", [[0, "Automatic"], [2, "2"], [4, "4"], [6, "6"], [8, "8"], [12, "12"], [16, "16"]]],
  beam_size: ["Whisper search width", "Wider is a little more careful and slower. Parakeet doesn’t use it. Reloads the speech model between recordings", [[1, "1 (fastest)"], [2, "2"], [3, "3"], [5, "5 (most careful)"]]],
  initial_prompt: ["Whisper prompt", "Words Whisper should expect. Parakeet takes no prompt; words after “Glossary:” are also spelled your way. Reloads the speech model between recordings", "Glossary: Talkies, Kubernetes."],
};
// On a Mac, Parakeet runs on the GPU with MLX: the CPU threads are Whisper's alone.
const MAC_CORRECT_KEYS = { control: "⌃ Control", alt: "⌥ Option", shift: "⇧ Shift", super: "⌘ Command" };
const MAC_OPTION_DETAILS = {
  recorder: "Automatic is Talkies’ own microphone helper, which keeps every sample. Applies at the next recording",
  cpu_threads: "For Whisper; Parakeet runs on the GPU. Automatic leaves two cores free. Reloads the speech model between recordings",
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
      let [label, detail, choices] = OPTIONS[key];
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
        const extra = here(key) && named ? `${named} (not on this computer)` : typeof value === "number" ? `${fmt(value)} (set by hand)` : String(value);
        const list = choices.some(([v]) => String(v) === String(value)) ? choices : [...choices, [value, extra]];
        control = `<select class="pop" data-input="option" data-key="${key}" data-number="${typeof value === "number"}" aria-label="${esc(label)}">${list
          .map(([v, name]) => `<option value="${esc(String(v))}"${String(v) === String(value) ? " selected" : ""}>${esc(name)}</option>`)
          .join("")}</select>`;
      } else {
        const typed = key in S.optDraft ? S.optDraft[key] : value || "";
        control = `<input class="field" data-input="option-text" data-key="${key}" value="${esc(typed)}" placeholder="${esc(choices)}" aria-label="${esc(label)}" spellcheck="false" autocomplete="off">`;
      }
      return `<div class="fr"><span><b>${esc(label)}</b>${detail ? `<span class="s">${esc(detail)}</span>` : ""}</span>${control}</div>${warning ? `<p class="why">${esc(warning)}</p>` : ""}`;
    });
}

async function setValue(key, value) {
  try {
    const response = await sendJson("/api/options", "POST", { key, value });
    S.settings = response.settings || S.settings;
    delete S.optDraft[key];
    if (key === "notes_model_url" || key === "notes_model" || key === "notes_provider_model") await loadNotesModel({ fresh: true });
    if (key === "typing_wpm") {
      S.insights.clear(); // time saved is counted again at the new speed
      await load(S.page);
    }
    showToast(response.settings?.pending ? "Saved. It applies once this recording ends" : "Saved");
  } catch (error) {
    showToast(error.message, "error");
  }
  updatePage();
}

async function setOption(button, key = button.dataset.key, value = button.getAttribute("aria-checked") !== "true") {
  button.setAttribute("aria-checked", String(value));
  try {
    const response = await sendJson("/api/options", "POST", { key, value });
    S.settings = response.settings || S.settings;
    // These show or hide a setting of their own.
    if (/^keep_/.test(key) || ["remember_voices", "separate_speakers", "search_by_meaning"].includes(key)) updatePage();
    if (key === "never_send") await neverSendChanged();
    if (key === "screen_ocr" && value) setTimeout(loadHealth, 1500); // macOS has asked by then
    if (response.settings?.pending) showToast("Saved. It applies once this recording ends");
  } catch (error) {
    button.setAttribute("aria-checked", String(!value));
    showToast(error.message, "error");
  }
}

const STATUS_LABELS = { pasted: "Pasted", saved: "Saved", cancelled: "Cancelled", failed: "Transcription failed" };
