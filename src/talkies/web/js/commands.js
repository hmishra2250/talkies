"use strict";

/* Everything Talkies can be told to do from its window: one table, which the palette (⌘K), the
   window's keys, the sheet of keyboard shortcuts (?) and the shells' menus all read.

   sweeps   it does away with much at once: never what Return takes, unless typed by its name
   name     what it does, or a function that says it as things stand
   also     other names people have for it
   icon     from IC
   keys     the window's keys for it: "mod" is ⌘ on a Mac and Ctrl elsewhere. A key a browser wants
            for itself is only used in Talkies' own window (OWN_WINDOW_KEYS)
   anywhere the keycaps that do it from any app (shown, not listened for here)
   when     whether it can be done now
   here     whether it is what this page is about: offered before anything is typed
   detail   said beside the name
   choices  it needs to know which: rows for a second step. Or ask: { hint, does, run }, a line of text
   rare     listed after the pages where both fit
   run      does it */

Object.assign(IC, {
  pin: '<path d="m14 3 7 7-3 1-4 4v4l-9-9h4l4-4zM9.5 14.5 3 21"/>',
  next: '<path d="m9 6 6 6-6 6"/>',
  stop: '<rect x="6" y="6" width="12" height="12" rx="2.5"/>',
  bin: '<path d="M4.5 7h15M9.5 7V4.5h5V7M6.5 7l.8 12a1 1 0 0 0 1 1h7.4a1 1 0 0 0 1-1l.8-12"/>',
  pen: '<path d="M4 20l1-4.5L16 4.5a1.8 1.8 0 0 1 2.6 0l.9.9a1.8 1.8 0 0 1 0 2.6L8.5 19z"/>',
  again: '<path d="M19.5 12a7.5 7.5 0 1 1-2.3-5.4"/><path d="M19.5 3.5v4.2h-4.2"/>',
  undo: '<path d="M8.5 5 4.5 9l4 4"/><path d="M4.5 9H15a5 5 0 0 1 0 10h-4"/>',
  redo: '<path d="m15.5 5 4 4-4 4"/><path d="M19.5 9H9a5 5 0 0 0 0 10h4"/>',
  folder: '<path d="M3.5 7a1.5 1.5 0 0 1 1.5-1.5h4l2 2.5h8a1.5 1.5 0 0 1 1.5 1.5V17a1.5 1.5 0 0 1-1.5 1.5H5A1.5 1.5 0 0 1 3.5 17z"/>',
  lock: '<rect x="5" y="10.5" width="14" height="9.5" rx="2"/><path d="M8 10.5V8a4 4 0 0 1 8 0v2.5"/>',
  save: '<path d="M12 4v11M7.5 10.5 12 15l4.5-4.5"/><path d="M5 19.5h14"/>',
  out: '<path d="M20 4 10.5 13.5M20 4l-6 16-3.5-6.5L4 10z"/>',
  file: '<path d="M7 3h7l5 5v12a1 1 0 0 1-1 1H7a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1z"/><path d="M14 3v5h5"/>',
  tick: '<rect x="4" y="4" width="16" height="16" rx="4"/><path d="m8.5 12.3 2.4 2.4 4.8-5"/>',
  ask: '<path d="M4 6.5A2.5 2.5 0 0 1 6.5 4h11A2.5 2.5 0 0 1 20 6.5v7a2.5 2.5 0 0 1-2.5 2.5H11l-4.5 4v-4A2.5 2.5 0 0 1 4 13.5z"/>',
  lines: '<path d="M5 7h14M5 12h14M5 17h8"/>',
});

// Talkies' own window has no tabs or address of its own to serve: every key is the page's.
const ownWindow = nativeShell || nativeMac;

/* ---------- what is on the page ---------- */

// The dictation, note or meeting that is open beside the list or as a page of its own.
function openThing() {
  if (S.page === "meeting") return shownItem();
  if (!onList() || S.editing || S.multi.size > 1 || (narrow() && !S.reading)) return null;
  return S.hist.items.find((item) => item.id === S.sel) || null;
}
const isLong = (item) => item?.mode === "meeting" || item?.mode === "note";
const isLive = (...modes) => !S.offline && S.service?.state === "recording" && (!modes.length || modes.includes(S.service.mode));
const canRecord = () => !S.offline && S.service?.state !== "recording";
const thingName = (item) => (item?.mode === "meeting" ? "meeting" : item?.mode === "note" ? "voice note" : "dictation");

// What a button of the page does, without the button: as if it had been pressed.
function press(action, data = {}) {
  const button = document.createElement("button");
  Object.assign(button.dataset, { action, ...data });
  return onClick({ target: { closest: (what) => (what === "[data-action]" ? button : null) } });
}

async function tell(path, body, done) {
  try {
    const answer = await sendJson(path, "POST", body);
    if (done) showToast(typeof done === "function" ? done(answer) : done);
    return answer;
  } catch (error) {
    showToast(error.message, "error");
    return null;
  }
}

async function dictate() {
  const said = `Listening. Click where you want the words, then press ${talkKey()} to finish`;
  if (await tell("/api/dictation/start", {}, said)) await loadHealth();
}

async function endDictation(how) {
  await tell(`/api/dictation/${how}`, {});
  await loadHealth();
}

async function startNote() {
  go("notes");
  await noteCommand("start");
}

async function startMeeting() {
  go("meetings");
  await openRecordConsent();
}

function modeChoices(now, run) {
  return (S.modes?.modes || []).map((mode) => ({ id: `mode ${mode.name}`, icon: "sliders", name: mode.name, checked: mode.name === now, run: () => run(mode.name) }));
}

function folderChoices(ids, now) {
  return [
    ...S.folders.map((folder) => ({ id: `folder ${folder.id}`, icon: "folder", name: folder.name, checked: folder.id === now, run: () => moveToFolder(ids, folder.id, folder.name) })),
    ...(now == null ? [] : [{ id: "folder none", icon: "x", name: "No folder", run: () => moveToFolder(ids, null) }]),
    { id: "folder new", icon: "folder", name: "New folder", ask: newFolderAsk(ids) },
  ];
}

const newFolderAsk = (ids) => ({
  hint: "Its name",
  does: (name) => `Make the folder “${name}”${ids.length ? " and move it there" : ""}`,
  run: (name) => {
    S.newFolder = { ids, name };
    return makeFolder(name);
  },
});

// "kubectl" is a word, "cube cuddle -> kubectl" what is heard and what is meant, as on its page.
function wordSaid(typed) {
  const word = readWord(typed);
  if (!word) return "Say what is meant after the arrow";
  return word.phrase === word.write ? `Add “${word.write}”` : `When it hears “${word.phrase}”, write “${word.write}”`;
}

async function addWord(typed) {
  const word = readWord(typed);
  if (!word) return;
  const before = wordsNow();
  const answer = await tell("/api/replacements", { phrase: word.phrase, replacement: word.write });
  if (!answer) return;
  S.settings = answer.settings || S.settings;
  didWords(before, { said: `Added ${word.write} to your dictionary`, undone: `${word.write} is out of your dictionary`, write: word.write });
  renderNav();
  if (S.page === "dictionary") updatePage();
}

// The switch that stops every way out, as Settings has it.
async function setNeverSend(on) {
  if (!(await tell("/api/options", { key: "never_send", value: on }, on ? `Nothing leaves ${where()} from now on` : "What you allowed can be sent again"))) return;
  cannot(SENDING);
  await loadSettings();
  await neverSendChanged();
  updatePage();
}

function fileFormats(item) {
  return [["txt", "Text"], ["md", "Markdown"], ...(!item.text_only && item.metadata?.segments?.length ? [["srt", "Subtitles, SRT"], ["vtt", "Subtitles, WebVTT"]] : [])];
}

/* ---------- the table ---------- */

const RECORDING = "Recording";
const THIS = "What is open";
const FIND = "Find and go";
const CHANGE = "Change";
const ABOUT_APP = "Talkies";

const COMMANDS = [
  // Recording: what is running can be stopped first of all.
  { id: "note-stop", group: RECORDING, name: "Stop and save the voice note", also: ["end", "finish", "done"], icon: "stop", when: () => isLive("note"), here: () => true, run: () => noteCommand("stop") },
  { id: "meeting-stop", group: RECORDING, name: "Stop and save the meeting", also: ["end", "finish", "done"], icon: "stop", when: () => isLive("meeting"), here: () => true, run: () => press("mtg-stop") },
  { id: "dictation-stop", group: RECORDING, name: "Finish the dictation", also: ["stop", "end", "done"], icon: "stop", when: () => isLive("dictation"), here: () => true, run: () => endDictation("stop") },
  { id: "dictation-cancel", group: RECORDING, name: "Cancel the dictation", also: ["stop", "throw away"], icon: "x", when: () => isLive("dictation"), here: () => true, detail: () => "Kept in History", run: () => endDictation("cancel") },
  { id: "pause", group: RECORDING, name: "Pause the recording", also: ["hold", "mute"], icon: "pause", when: () => isLive("note", "meeting") && !S.service.paused, here: () => true, run: () => pauseCommand("pause") },
  { id: "resume", group: RECORDING, name: "Resume the recording", also: ["continue", "unpause", "go on"], icon: "play", when: () => isLive("note", "meeting") && S.service.paused, here: () => true, run: () => pauseCommand("resume") },
  { id: "live-private", group: RECORDING, name: () => (S.live?.private ? "Let assistants see this meeting" : "Make this meeting private"), also: ["hide", "secret", "confidential"], icon: "lock", when: () => isLive("meeting") && Boolean(S.live?.active), here: () => S.page === "meetings", run: () => press("private", S.live.private ? { on: "1" } : {}) },
  { id: "dictate", group: RECORDING, name: "Start dictating, hands-free", also: ["dictation", "record", "talk", "speak", "listen", "without holding a key", "keep listening", "long dictation"], icon: "mic", anywhere: () => handsFreeCaps(), when: () => canRecord() && S.service?.model_ready !== false, here: () => S.page === "home", run: dictate },
  { id: "note", group: RECORDING, name: "Record a voice note", also: ["new note", "memo", "start a note"], icon: "note", anywhere: () => noteCaps(), when: canRecord, here: () => ["home", "notes"].includes(S.page), keys: ["mod+n"], run: startNote },
  { id: "meeting", group: RECORDING, name: "Record a meeting", also: ["start a call", "new meeting"], icon: "people", when: canRecord, here: () => ["home", "meetings"].includes(S.page), keys: ["mod+shift+m"], run: startMeeting },
  { id: "file", group: RECORDING, name: "Transcribe a file", also: ["audio", "video", "import", "upload", "open", "video to text"], icon: "file", when: () => !S.offline, here: () => S.page === "home", keys: ["mod+o"], run: () => nodes.filePick.click() },
  { id: "copy-last", group: RECORDING, name: "Copy the last dictation", also: ["clipboard", "paste"], icon: "copy", anywhere: () => (mac() ? caps(["⌃", "⌘", "C"], true) : ""), when: () => !S.offline && Boolean(S.count), run: () => tell("/api/last/copy", {}, `Copied. Paste anywhere with ${mac() ? "⌘V" : "Ctrl+V"}.`) },
  { id: "panel", group: RECORDING, name: "Find what you said, from any app", also: ["panel", "search", "history", "overlay", "spotlight"], icon: "search", anywhere: panelCaps, when: () => mac() && !S.offline && S.service?.panel_key != null, rare: true, run: () => tell("/api/panel", {}) },
  { id: "correct", group: RECORDING, name: "Correct the last dictation by voice", also: ["say the right word", "change one word", "wrong word", "fix a word", "say it again", "misheard", "typo"], icon: "pen", anywhere: correctCaps, when: () => Boolean(correctCaps()), run: () => go("shortcuts") },
  { id: "command-mode", group: RECORDING, name: "Command Mode", also: ["edit by voice", "change the selected text", "rewrite the selection", "say what to do"], icon: "pen", anywhere: commandModeCaps, when: () => S.settings?.options?.command_key !== undefined, detail: () => (commandModeCaps() ? "Select text in any app first" : "Choose its key"), run: () => (commandModeCaps() ? go("shortcuts") : goSetting({ id: "command_key", key: "command_key" })) },
  { id: "live-panel", group: RECORDING, name: "Show or hide the live panel", also: ["transcript", "overlay", "captions"], icon: "lines", anywhere: () => (mac() ? caps(["⌃", "⌘", "L"], true) : ""), when: () => !S.offline, here: () => isLive("meeting"), rare: true, run: () => tell("/api/live-panel", {}) },

  // The dictation, note or meeting that is open.
  { id: "copy", group: THIS, name: "Copy", also: ["clipboard"], icon: "copy", when: () => Boolean(openThing()?.text), here: () => true, run: () => press("copy") },
  { id: "receipt-open", group: THIS, name: "Receipt of what left…", also: ["privacy", "proof", "client", "record", "did it go anywhere", "never send"], icon: "lines", when: () => S.page === "meeting" && canReceipt(shownItem()), here: () => true, run: () => openReceipt(shownItem()) },
  { id: "check-details", group: THIS, name: "Check details…", also: ["check numbers", "review email", "identifiers", "code", "written copy"], icon: "search", when: () => canCheckDetails(openThing()), here: () => true, run: () => press("check-details") },
  { id: "pin-toggle", group: THIS, name: () => pinLabel(openThing()), also: ["bookmark", "favorite", "keep on home"], icon: "pin", when: () => canPin(openThing()), run: () => press("pin-toggle") },
  { id: "save-as-snippet", group: THIS, name: "Save as snippet…", also: ["reuse text", "spoken shortcut", "template"], icon: "book", when: () => canSnippet(openThing()), here: () => true, run: () => press("save-as-snippet") },
  { id: "copy-notes", group: THIS, name: "Copy the notes", also: ["summary", "write-up"], icon: "copy", when: () => isLong(openThing()) && Boolean(openThing().metadata?.summary), here: () => true, run: () => press("copy-notes") },
  { id: "read-out", group: THIS, name: () => (openThing()?.metadata?.summary ? "Read the notes aloud" : "Read it aloud"), also: ["speak", "listen", "voice", "say"], icon: "play", when: () => Boolean(openThing()) && canRead(openThing()), run: () => press("read-out") },
  { id: "shape", group: THIS, name: "Show the note another way", also: ["shape", "tidy", "list", "message", "prompt", "agent", "as said", "rewrite"], icon: "lines", when: () => canShape(openThing()), here: () => true, detail: () => SHAPE_NAMES[shapeShown(openThing()) || "said"], choices: () => SHAPES.map(([which, name]) => ({ id: `shape ${which}`, icon: "lines", name, checked: which === (shapeShown(openThing()) || "said"), run: () => press("shape", { shape: which }) })) },
  { id: "line-todo", group: THIS, name: "Make a line a to-do", also: ["task", "action item", "promise", "add a to-do"], icon: "tick", when: () => S.page === "meeting" && Boolean(drawn?.paras.length) && !S.editing, here: () => true, run: lineTodoHere },
  { id: "retry", group: THIS, name: "Try again", also: ["retry transcription", "transcribe again", "recover"], icon: "again", when: () => openThing()?.status === "failed" && (!deliveryFailed(openThing()) || deliveryPartial(openThing())) && Boolean(openThing().audio_path), here: () => true, run: () => press("retry") },
  { id: "edit", group: THIS, name: "Fix a word", also: ["edit", "correct", "change the text"], icon: "pen", when: () => Boolean(openThing()?.text) && (openThing().status !== "failed" || deliveryFailed(openThing())), here: () => true, run: () => press("edit") },
  { id: "line-edit", group: THIS, name: () => (S.page === "meeting" && meetingTab(openThing()) === "mine" ? "Type in my notes" : "Correct the notes"), also: ["edit the notes", "change a decision", "fix the write-up", "reword", "add a line"], icon: "pen", when: () => S.page === "meeting" && Boolean(openThing()) && (notesShown(openThing()) || meetingTab(openThing()) === "mine"), here: () => true, run: () => press("line-edit") },
  { id: "my-notes", group: THIS, name: "Write my own notes", also: ["type notes", "my notes", "jot", "add a note"], icon: "note", when: () => S.page === "meeting" && Boolean(openThing()) && openThing().status !== "failed" && meetingTab(openThing()) !== "mine", run: () => openMine(openThing()) },
  { id: "again", group: THIS, name: "Transcribe again", also: ["redo", "retry", "rerun"], icon: "again", when: () => Boolean(openThing()) && canAgain(openThing()) && S.again?.id === S.sel && S.again.offered, here: () => true, run: () => press("again") },
  { id: "again-in", group: THIS, name: "Transcribe again in another mode", also: ["redo", "exact", "polished"], icon: "again", when: () => Boolean(openThing()) && canAgain(openThing()) && S.again?.id === S.sel && S.again.offered && S.again.modes.length > 1, choices: () => againChoices(openThing()) },
  { id: "play", group: THIS, name: () => (S.playing === S.sel ? "Stop playing" : "Play the recording"), also: ["listen", "audio", "hear"], icon: "play", when: () => Boolean(openThing()?.audio_path), here: () => true, run: () => press("play") },
  { id: "rename", group: THIS, name: "Rename", also: ["title", "name"], icon: "pen", when: () => isLong(openThing()), here: () => true, run: () => { press("title-edit"); nodes.page.querySelector('[data-input="title-text"]')?.focus(); } },
  { id: "write-up", group: THIS, name: "Write up the notes", also: ["summarise", "summarize", "summary", "minutes"], icon: "note", when: () => canWriteUp(openThing()), here: () => true, detail: () => S.notesModel?.model || `On ${where()}`, run: () => (S.notesModel ? press("write-up", { id: String(openThing().id), with: "local" }) : press("notes-here", { id: String(openThing().id) })) },
  { id: "move", group: THIS, name: "Move to a folder", also: ["file", "project", "organise"], icon: "folder", when: () => Boolean(openThing()), here: () => true, detail: () => openThing()?.folder || "", choices: () => folderChoices([S.sel], openThing()?.folder_id ?? null) },
  { id: "share-open", group: THIS, name: "Share the notes", also: ["send notes", "email", "mail", "pdf", "slack", "notion", "webhook", "send to an app", "export"], icon: "share", keys: ["s"], when: () => canShare(openThing()), here: () => true, run: () => press("share-open") },
  { id: "clip", group: THIS, name: "Cut a clip", also: ["excerpt", "part of the recording", "passage", "extract", "highlight", "trim", "share the sound"], icon: "save", when: () => canClip(openThing()), detail: () => "Its sound, text and subtitles", run: () => openClip(openThing()) },
  { id: "crm-ids", group: THIS, name: () => (Object.keys(crmOf(openThing())).length ? "Change its CRM IDs" : "Add its CRM IDs"), also: ["crm", "hubspot", "salesforce", "pipedrive", "deal", "contact", "company"], icon: "pen", when: () => canCrm(openThing()), detail: () => "They go with it to a webhook", run: () => openCrm(openThing()) },
  { id: "save-as", group: THIS, name: "Save as a file", also: ["export", "download", "markdown", "subtitles"], icon: "save", when: () => isLong(openThing()) && Boolean(openThing().text), choices: () => fileFormats(openThing()).map(([format, name]) => ({ id: `save ${format}`, icon: "file", name, run: () => press("save-as", { format }) })) },
  { id: "private", group: THIS, name: () => (openThing()?.metadata?.private ? "Let assistants see it" : "Make it private"), also: ["hide", "secret", "confidential", "private"], icon: "lock", when: () => Boolean(openThing()) && openThing().status !== "failed", run: () => press("private", { id: String(S.sel), ...(openThing().metadata?.private ? { on: "1" } : {}) }) },
  { id: "compare", group: THIS, name: "Compare speech models on it", also: ["whisper", "parakeet"], icon: "sliders", when: () => Boolean(openThing()?.audio_path) && openThing().status !== "failed", rare: true, run: () => press("compare-open") },
  { id: "discard", group: THIS, name: "Discard", also: ["trash", "delete", "remove", "bin"], icon: "bin", tone: "del", when: () => Boolean(openThing()) && openThing().status !== "cancelled", here: () => true, detail: () => "Can be restored", run: () => press("discard") },
  { id: "restore", group: THIS, name: "Restore", also: ["undo", "undelete", "bring back"], icon: "again", when: () => openThing()?.status === "cancelled", here: () => true, run: () => press("restore") },
  { id: "delete", group: THIS, name: "Delete permanently", also: ["erase", "trash", "remove"], icon: "bin", tone: "del", when: () => openThing()?.status === "cancelled", here: () => true, detail: () => "Asks first", run: () => press("delete-ask") },
  { id: "discard-many", group: THIS, name: () => `Discard ${fmt(S.multi.size)} items`, also: ["trash", "delete", "remove", "bin"], icon: "bin", tone: "del", when: () => onList() && S.multi.size > 1 && chosenItems().some((one) => !isGone(one)), here: () => true, detail: () => "Can be restored", run: () => press("bulk-discard") },
  { id: "move-many", group: THIS, name: () => `Move ${fmt(S.multi.size)} items to a folder`, also: ["file", "project"], icon: "folder", when: () => onList() && S.multi.size > 1, here: () => true, choices: () => folderChoices([...S.multi], null) },
  { id: "select-none", group: THIS, name: "Clear the selection", also: ["deselect", "none"], icon: "x", when: () => onList() && S.multi.size > 1, here: () => true, run: () => press("multi-clear") },

  // Finding and going.
  { id: "palette", group: FIND, name: "Find a command or a recording", icon: "search", keys: ["mod+k"], hidden: true, run: () => PALETTE.open() },
  // Hidden when there is nothing to take back; the keys then say so.
  { id: "undo", group: FIND, name: "Undo", also: ["take back", "revert", "restore"], icon: "undo", keys: ["mod+z"], rare: true, get hidden() { return !lastStep("undo"); }, detail: () => lastStep("undo")?.said || "", run: () => takeBack("undo") },
  { id: "redo", group: FIND, name: "Redo", also: ["do it again"], icon: "redo", keys: ["mod+shift+z"], rare: true, get hidden() { return !lastStep("redo"); }, detail: () => lastStep("redo")?.said || "", run: () => takeBack("redo") },
  { id: "find", group: FIND, name: () => (S.page === "dictionary" ? "Search the dictionary" : "Search this page"), also: ["find", "look for"], icon: "search", keys: ["mod+f", "/"], rare: true, run: findOnPage },
  { id: "back", group: FIND, name: "Back", also: ["previous"], icon: "back", keys: ["mod+["], rare: true, when: () => ownWindow, run: () => goBack() || window.history.back?.() },
  { id: "next-call", group: FIND, name: "Show the next meeting in your calendar", also: ["next call", "brief", "briefing", "prepare", "agenda", "upcoming", "schedule", "what’s next", "before the call"], icon: "calendar", when: () => !S.offline && Boolean(S.settings?.calendar), detail: () => (calendarOn() ? S.recall?.next?.title || "With its brief" : "Your calendar is off"), run: () => openNextCall() },
  { id: "filter", group: FIND, name: "Show only some of History", also: ["filter", "failed", "meetings only"], icon: "filter", when: () => S.page === "history", choices: () => histFilters().map(([key, name]) => ({ id: `filter ${key}`, icon: "filter", name, checked: key === S.hist.filter, run: () => setHistFilter(key) })) },
  { id: "range", group: FIND, name: "Change the dates shown", also: ["week", "month", "all time", "range"], icon: "chart", when: () => S.page === "insights", here: () => true, choices: () => INSIGHT_RANGES.map(([days, name]) => ({ id: `range ${days}`, icon: "chart", name, checked: days === S.insightDays, run: () => setRange(days) })) },

  // Changing how Talkies works, without going to Settings for it.
  { id: "mode-next", group: CHANGE, name: "Switch mode for the next dictation", also: ["use a mode", "exact", "polished", "everyday"], icon: "sliders", when: () => Boolean(S.modes?.modes?.length), here: () => S.page === "modes", short: "Next dictation", detail: () => S.modes.next || S.modes.default, choices: () => modeChoices(S.modes.next || S.modes.default, nextMode) },
  { id: "mode-default", group: CHANGE, name: "Change the default mode", also: ["always use a mode"], icon: "sliders", when: () => Boolean(S.modes?.modes?.length), here: () => S.page === "modes", short: "Default mode", detail: () => S.modes.default, choices: () => modeChoices(S.modes.default, setDefaultMode) },
  { id: "microphone", group: CHANGE, name: "Change microphone", also: ["mic", "input", "audio device", "headset"], icon: "mic", when: () => Boolean(S.speech?.microphones?.length), here: () => S.page === "settings", short: "Microphone", detail: () => microphoneChoices(S.speech).find((choice) => choice.value === microphoneNow(S.speech))?.text || "", choices: () => microphoneChoices(S.speech).map((choice) => ({ id: `mic ${choice.value}`, icon: "mic", name: choice.text, checked: choice.value === microphoneNow(S.speech), run: () => saveSpeech("microphone", choice.value) })) },
  { id: "language", group: CHANGE, name: "Change the language you speak", also: ["speech language", "hindi"], icon: "ask", when: () => Boolean(S.speech?.languages?.length), short: "Language", detail: () => S.speech.languages.find((choice) => choice.value === S.speech.language)?.label || "", choices: () => S.speech.languages.map((choice) => ({ id: `language ${choice.value}`, icon: "ask", name: choice.label, checked: choice.value === S.speech.language, run: () => setLanguage(choice.value) })) },
  { id: "background", group: CHANGE, name: "Change the window’s background", also: ["dark", "light", "appearance", "theme", "colour", "color", "gradient"], icon: "side", rare: true, when: () => Boolean(S.settings), short: "Background", detail: () => `Dark or light follows ${where()}`, choices: () => BACKGROUNDS.map(([value, name]) => ({ id: `background ${value}`, icon: "side", name, checked: (S.settings?.background || "rich") === value, run: () => setBackground({ value }) })) },
  { id: "never-send", group: CHANGE, name: () => (S.settings?.switches?.never_send ? "Allow sending again" : "Never send anything"), also: ["offline", "private", "privacy", "cloud", "local only"], icon: "lock", rare: true, when: () => "never_send" in (S.settings?.switches || {}), here: () => S.page === "left", run: () => setNeverSend(!S.settings.switches.never_send) },
  { id: "word", group: CHANGE, name: "Add a word to the dictionary", also: ["vocabulary", "spelling", "new word", "name"], icon: "book", when: () => !S.offline, here: () => S.page === "dictionary", ask: { hint: "The word, or what is heard -> what is meant", does: (typed) => wordSaid(typed), run: addWord } },
  { id: "word-lists", group: CHANGE, name: "Client and project dictionaries", also: ["client dictionary", "project dictionary", "client words", "client names", "named dictionary", "word list", "separate dictionary"], icon: "book", when: () => !S.offline, detail: () => "On the Modes page", run: () => openWordLists() },
  { id: "open-pin", group: FIND, name: "Open a pinned item…", also: ["bookmark", "favorite"], icon: "pin", when: () => S.pins.length > 0, choices: () => S.pins.map(({ id, label }) => ({ id: `pin ${id}`, icon: "pin", name: label, run: () => openPin(id) })) },
  { id: "adapt-snippet", group: FIND, name: "Adapt a snippet…", also: ["customize a copy", "fill template", "reuse a phrase"], icon: "book", when: () => snippets().length > 0, choices: () => snippets().map(({ trigger }, i) => ({ id: `adapt ${i}`, icon: "book", name: trigger, run: () => openSnippetAdapt(trigger) })) },
  { id: "copy-snippet", group: FIND, name: "Copy a snippet…", also: ["reuse a phrase", "copy template", "insert snippet"], icon: "book", when: () => snippets().length > 0, choices: () => snippets().map(({ trigger }, i) => ({ id: `snippet ${i}`, icon: "book", name: trigger, run: () => copySnippet(trigger) })) },
  { id: "snippet", group: CHANGE, name: "Add a snippet", also: ["shortcut text", "template", "expansion"], icon: "book", here: () => S.page === "dictionary", run: () => toField("dictionary", '[name="trigger"]') },
  { id: "todo-add", group: CHANGE, name: "Add a to-do", also: ["task", "reminder", "action item", "remember to"], icon: "tick", when: () => !S.offline, here: () => S.page === "todos", ask: ownAsk },
  { id: "folder", group: CHANGE, name: "New folder", also: ["project", "make a folder", "create"], icon: "folder", when: () => !S.offline, ask: newFolderAsk([]) },
  { id: "pill", group: CHANGE, name: "Put the pill back in its place", also: ["reset the pill", "overlay position"], icon: "again", rare: true, when: () => !S.offline, run: () => press("pill-reset") },

  { id: "discard-today", group: CHANGE, name: "Discard everything I dictated today", also: ["delete today", "delete everything", "clear history", "erase", "remove"], icon: "bin", tone: "del", rare: true, sweeps: true, when: () => !S.offline, detail: () => "Can be restored", run: () => discardToday() },
  { id: "show-discarded", group: FIND, name: "Show what I discarded", also: ["trash", "bin", "deleted", "delete everything", "empty the trash", "restore"], icon: "bin", rare: true, when: () => !S.offline, run: () => { if (S.page !== "history") { go("history"); useList("history"); } return setHistFilter(DISCARDED); } },

  // The day page's update.
  { id: "copy-day", group: "This day", name: "Copy as an update", also: ["stand-up", "standup"], icon: "copy", keys: ["c"], here: () => S.page === "day", when: () => S.page === "day" && Boolean(S.day.loaded && dayText(S.day)), run: () => copyDay() },
  { id: "save-year", group: "This year", name: "Save picture", also: ["png", "share"], icon: "save", here: () => S.page === "year", when: () => S.page === "year" && Boolean(S.year.data?.words), run: () => saveYear() },

  // Talkies itself.
  { id: "updates", group: ABOUT_APP, name: "Check for updates", also: ["new version", "upgrade", "release", "what’s new"], icon: "again", rare: true, when: () => !S.offline, here: () => S.page === "settings", run: () => { goSetting({ id: "check_for_updates", key: "check_for_updates", group: "Updates" }); return updateStep("check"); } },
  { id: "setup", group: ABOUT_APP, name: "Go through setup again", also: ["permissions", "missing permission", "first run", "welcome", "onboarding"], icon: "check", rare: true, when: () => !S.offline, run: () => press("setup-open") },
  { id: "import", group: ABOUT_APP, name: "Move from another app", also: ["import", "wispr flow", "superwhisper", "macwhisper", "hex", "hexwords", "dictionary file", "csv"], icon: "save", rare: true, when: () => !S.offline, run: () => press("move-open") },
  { id: "bigger", group: ABOUT_APP, name: "Bigger text", also: ["text size", "font", "zoom in", "larger letters"], icon: "lines", rare: true, when: () => nativeShell, run: () => nativePost({ size: 1 }) },
  { id: "smaller", group: ABOUT_APP, name: "Smaller text", also: ["text size", "font", "zoom out"], icon: "lines", rare: true, when: () => nativeShell, run: () => nativePost({ size: -1 }) },
  { id: "keys", group: ABOUT_APP, name: "Show keyboard shortcuts", also: ["keys", "hotkeys", "cheat sheet"], icon: "kbd", keys: ["?", "mod+/"], rare: true, here: () => S.page === "shortcuts", run: () => openKeySheet() },
];

// Each page is a command too: the sidebar's, in its order, with ⌘1 to ⌘8, then the others.
const PAGE_ALSO = {
  home: ["start", "today", "what needs you"], history: ["dictations", "transcripts", "past", "search what I said", "search history", "needs a look"], insights: ["stats", "statistics", "numbers", "words per minute"],
  dictionary: ["vocabulary", "words", "names", "spelling", "snippets", "replacements", "custom words", "names from your projects"], notes: ["memos", "shapes of a note"],
  meetings: ["calls", "ask", "chat about a meeting", "hear the proof", "correct a line", "type my own notes", "by client", "share", "save as PDF"],
  modes: ["exact", "polished", "default mode", "new mode", "custom mode", "custom prompt", "cue words", "cues", "modes per app", "app rules", "websites"],
  shortcuts: ["talk key", "change hotkeys"], settings: ["preferences", "options"], todos: ["tasks", "action items", "due", "promises"], left: ["sent", "cloud", "privacy", "network", "what left this computer"],
  day: ["yesterday", "stand-up", "standup", "what did I do", "week"], year: ["2026", "wrapped", "review", "picture"],
  things: ["export", "backup", "back up", "import", "disk space", "storage", "move to another computer"],
  help: ["what else Talkies can do", "commands", "doctor", "report a problem"],
};
function pageCommands() {
  const beside = NAV.filter(([key]) => key !== "settings");
  const page = (key, icon, keys) => ({ id: `page ${key}`, group: FIND, page: key, name: pageLabel(key), also: PAGE_ALSO[key] || [], icon, keys, run: () => go(key) });
  return [
    ...beside.map(([key, , icon], at) => page(key, icon, at < 8 ? [`mod+${at + 1}`] : [])),
    page("settings", "gear", ["mod+,"]),
    page("todos", "tick", []),
    page("day", "clock", []),
    page("year", "chart", []),
    page("left", "out", []),
    page("things", "folder", []),
    page("help", "ask", []),
  ];
}

const allCommands = () => [...COMMANDS, ...pageCommands(), ...helpCommands()];
const can = (command) => !command.when || Boolean(command.when());
const commandName = (command) => (typeof command.name === "function" ? command.name() : command.name);

function canWriteUp(item) {
  if (!isLong(item) || !item.text || S.writing.includes(item.id)) return false;
  if (!S.notesModel) return nobodyAnswers() && item.status !== "cancelled";
  return !(S.notesModel.cloud && (item.metadata?.private || item.status === "cancelled"));
}

function againChoices(item) {
  return S.again.modes.map((mode) => ({
    id: `again ${mode.name}`,
    icon: "again",
    name: mode.name,
    checked: mode.name === S.again.mode,
    detail: mode.rewrite?.to ? `Your words go to ${mode.rewrite.to}` : "",
    run: () => {
      S.again.mode = mode.name;
      return replaceText(item, "again");
    },
  }));
}

// One whose model isn't here changes nothing by itself: Settings says what it would download.
function setLanguage(value) {
  chooseSpeech("language", value);
  if (S.speechPending) goSetting({ id: "language", key: "speech-language", group: "Transcription" });
}

function handsFreeCaps() {
  const key = S.hotkey?.binding || S.service?.hold_key || (mac() ? "Fn" : "Control_R");
  return mac() ? caps([key.split("+")[0], "space"]) : `${caps(key)}<span class="how">twice</span>`;
}

function noteCaps() {
  const keys = noteKeys();
  return keys ? caps(keys, !mac()) : "";
}

/* ---------- the window's keys ---------- */

// In a browser these are its own: tabs, finding in the page, its settings, going back, a new
// window. There ⌘K, / and ? are Talkies', and ⌘K leads to the rest.
const OWN_WINDOW_KEYS = /^mod\+(\d|[,fno[]|shift\+m)$/;
const usableKeys = (command) => (command.keys || []).filter((key) => ownWindow || !OWN_WINDOW_KEYS.test(key));

function windowCaps(key) {
  const names = mac() ? { mod: "⌘", shift: "⇧", alt: "⌥" } : { mod: "Ctrl", shift: "Shift", alt: "Alt" };
  // As they are written on each system: ⇧⌘M, Ctrl Shift M.
  const parts = key.split("+");
  if (mac() && parts[0] === "mod" && parts[1] === "shift") parts.splice(0, 2, "shift", "mod");
  return caps(parts.map((part) => names[part] || part.toUpperCase()), true);
}

// The keys of the open item belong to its list (item.js), which has them by the same names.
function itemCaps(command) {
  if (command.group !== THIS || typeof itemCommands !== "function" || !openThing()) return "";
  const key = itemCommands(openThing()).find((one) => one.action === command.id)?.key;
  return key ? caps([keyName(key)], true) : "";
}

const commandCaps = (command) => {
  const key = usableKeys(command)[0] || "";
  const ofItem = key ? "" : itemCaps(command);
  if (ofItem) return ofItem;
  return key ? windowCaps(key) : command.anywhere?.() || "";
};

function keyPressed(event) {
  const mod = mac() ? event.metaKey : event.ctrlKey;
  if (mac() ? event.ctrlKey : event.metaKey) return "";
  let key = event.key.length === 1 ? event.key.toLowerCase() : event.key;
  // By its place where a digit needs Shift (AZERTY).
  if (mod && /^Digit\d$/.test(event.code || "")) key = event.code.slice(5);
  const shift = event.shiftKey && /^[a-z]$/.test(key);
  return [mod && "mod", shift && "shift", event.altKey && "alt", key].filter(Boolean).join("+");
}

function onWindowKey(event) {
  if (event.defaultPrevented || event.isComposing || event.repeat) return;
  const pressed = keyPressed(event);
  if (!pressed) return;
  const command = allCommands().find((one) => usableKeys(one).includes(pressed) && can(one));
  if (!command) return;
  // A letter or a mark by itself is typing, in a field or on a menu.
  if (!pressed.startsWith("mod+") && (typesText(document.activeElement) || document.activeElement?.matches?.("select"))) return;
  // In a field ⌘Z takes back what was typed there: that is the field's own.
  if (["undo", "redo"].includes(command.id) && undoesTyping(document.activeElement)) return;
  event.preventDefault();
  if (command.id === "palette" && PALETTE.isOpen()) PALETTE.close();
  else runCommand(command);
}

function runCommand(command) {
  if (SHEET.isOpen()) SHEET.close();
  if (command.id !== "palette" && PALETTE.isOpen()) PALETTE.close(true);
  usedCommand(command.id);
  return command.run ? command.run() : PALETTE.open({ ...command, name: commandName(command) });
}

// For the shells: a menu's item, by the command's name in the table.
function talkiesCommand(id) {
  const command = allCommands().find((one) => one.id === id);
  if (!command || !can(command)) return false;
  if (id === "palette" && PALETTE.isOpen()) PALETTE.close();
  else runCommand(command);
  return true;
}

/* The page's search, wherever it stands: in the page, in its toolbar, or in the Mac window's own
   toolbar, which is asked to give it the cursor. A page without one: what you said is searched. */
async function findOnPage() {
  const inPage = () => nodes.page.querySelector('input[type="search"]') || nodes.tools.querySelector('input[type="search"]');
  // A page with nothing to search: looking for something is what the palette is for.
  if (!inPage() && toolSpec()?.kind !== "search") {
    PALETTE.open();
    return;
  }
  const field = inPage();
  if (field) {
    field.focus();
    field.select?.();
  } else if (toolSpec()?.kind === "search") nativePost({ find: true });
}

// Folded away on the Modes page: opened there, with the cursor where a list is chosen. Only once
// the page has all it shows: drawn again, it is folded.
async function openWordLists() {
  go("modes");
  await sleep(0);
  await load("modes");
  const at = nodes.page.querySelector('[data-input="dictionary-choose"]');
  const lists = at?.closest("details");
  if (!lists) return;
  lists.open = true;
  lists.scrollIntoView?.({ block: "start" });
  at.focus({ preventScroll: true });
}

async function toField(page, which) {
  go(page);
  await sleep(0);
  nodes.page.querySelector(which)?.focus();
}
