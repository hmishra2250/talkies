"use strict";

/* ---------- state ---------- */

// A list with the item shown beside it: History's, or that of Voice notes. ``sel``: the one shown,
// while the other list is open.
const newList = (filter) => ({ items: [], filter, query: "", recoveryCounts: null, hasMore: false, next: null, loaded: false, stale: false, error: "", sel: null });

// Existing cache invalidations also retire reads begun before the change.
class InsightsCache extends Map {
  pending = new Map();
  // Already requested ranges must still finish, each checked against the confirmed speed.
  changeSpeed(speed) {
    super.clear();
    for (const request of this.pending.values()) request.typing = speed;
  }
  clear() {
    super.clear();
    this.pending.clear();
  }
}

const S = {
  page: "home",
  service: null,
  offline: false,
  awaySince: 0, // when it first didn't answer
  starting: { since: 0, at: 0 }, // when Talkies said that it starts again by itself: first, and last
  stats: null,
  count: null,
  settings: null,
  people: null,
  yourVoice: null,
  forgettingOwn: false,
  build: "", // the window files' fingerprint this page was loaded with
  hotkey: null,
  insights: new InsightsCache(),
  insightErrors: new Map(), // one range can fail while the others remain available
  insightDays: 30,
  recent: null, // Home's last dictations
  pins: [],
  recall: null, // Home's decisions and open action items from meetings (/api/home)
  // All of them (todos.js): { text, say, done, whose, group, older, meeting_id, title, created_at,
  // turned }, and which are shown: the open or the done ones, and the older ones of which groups.
  todos: { items: null, days: 0, done: false, unfolded: {} },
  // The day shown (day.js) as the service gave it, and what the user did there: which lines are
  // left out of the update, which dictations are added to it, which stretches are open.
  day: { first: "", days: 1, loaded: false, out: new Set(), added: new Set(), open: new Set() },
  year: { which: 0, data: null, facts: {}, look: "" }, // the year page: which year (0: the service says), what is on the picture, its colours
  // Setting up (setup.js): what the service says, and which step is open. setupOpen: opened again
  // from Settings, whatever the service says.
  setup: undefined,
  setupOpen: false,
  repair: false, // shorter setup after a permission, talk key or model stops working
  recheck: false, // test the microphone and key afresh in a replay or repair
  firstSetup: false,
  step: "",
  trial: null, // the rehearsal: { phase, item, text, ... }
  keep: { ask: null, days: 0, asked: false }, // what to keep: a choice waiting for its confirm
  lists: { history: newList("all"), notes: newList("note") },
  hist: null, // the one of them that is open, or was last (useList, history.js); sel is chosen in it
  sel: null,
  // The line of the item shown that a citation opened it at: { id, start, end, speaker, quote,
  // kind, fresh }, "fresh" until it has been scrolled to.
  at: null,
  multi: new Set(), // History items chosen with ⌘/Ctrl-click or Shift-click, to file together
  anchor: null, // the item last clicked or ⌘-clicked: where a Shift-click range starts, as in Finder
  folders: [], // { id, name, rule, count } (/api/folders)
  // Settings' folder form: open for a new one, or editing one (its id), with what is typed.
  fold: { open: false, editing: null, name: "", rule: "", error: "" },
  newFolder: null, // { ids, name }: "New folder…" chosen for these items, its name being typed
  destinations: [], // send-to destinations, without their secrets (/api/destinations)
  // Settings' destination form: open for a new one, or editing one (its id), with what is typed.
  dest: { open: false, editing: "", kind: "webhook", name: "", url: "", token: "", parent_kind: "page", parent_id: "", title_property: "Name", error: "", fields: {} },
  // The Send to panel of the item shown: where, which parts, what would go, and how it went.
  crm: null, // the CRM IDs being typed (send.js)
  send: null, // { id, destination, parts: [], preview, loading, busy, error }
  titleEdit: null, // { id, text }: a meeting or note being renamed
  further: null, // the short note whose write-up and chat were asked for (notes.js)
  thrownOpen: false, // what was discarded, folded under a list, is unfolded
  more: false, // More, the sheet over the shown item's bar, is open
  editing: false,
  drafts: new Map(), // id: { from, text }: corrections being typed, kept until saved or cancelled
  learned: null, // dictionary suggestions from the last edit: { id, pairs }
  // Suggestions from fixes made where dictations were pasted (/api/learned), and how many the
  // service said it had when they were fetched.
  appLearned: [],
  appLearnedRefused: 0, // how many fixes aren't to be suggested again
  appLearnedRevision: null, // the service's learned_revision the list was loaded at
  appLearnedLoading: false,
  // The folders whose projects' names dictation may use, and the one to ask about
  // (/api/project-names), with the service's projects_revision they were loaded at.
  projects: null,
  projectsRevision: null,
  projectsLoading: false,
  // The names that History shows in several spellings (/api/misspelled), and the list as drawn.
  misspelled: null,
  misspelledLoading: false,
  models: null, // { current, installed } speech models, loaded when first comparing
  compare: null, // { id, model, busy, text, seconds, error }
  busy: new Set(),
  files: [], // audio and video files being transcribed (/api/files)
  addingFiles: 0, // how many this window is sending: closing it would cut them off
  dictQuery: "",
  peaks: new Map(),
  playing: null,
  capture: null,
  serviceSig: "",
  live: null,
  meetings: null,
  mtgError: "", // why they couldn't be loaded, if so
  olderMeetings: null, // where the next page of them starts, while there are more
  // Ask about your meetings: the question typed, and where asking it has got to ("" until asked,
  // "searching", "asking", "done", "error"), with the service's answer or refusal.
  askMtg: { question: "", phase: "", result: null, error: "" },
  askWith: "claude",
  // A meeting's chat: the one on screen (chatPanel), its thread, and what is being asked.
  pausing: false, // Pause or Resume was pressed and hasn't answered yet
  chat: { key: "", target: null, loaded: false, thread: null, busy: false, model: null, consent: "", history_note: "", unavailable: "", private: false, draft: "", since: 0, pendingConsent: null, confirmClear: false, error: "" },
  chatTarget: null, // { transcript_id } or { started_at }: the meeting whose chat the page shows
  notesModel: undefined, // the model that writes up meetings: null when none is running
  notesHere: null, // the way to notes written here, for whoever has no model yet (notes-here.js)
  notesPending: null, // a cloud provider chosen in Settings, waiting for the user to confirm
  templates: [], // write-up templates: built in, then the user's own (/api/templates)
  template: "general",
  // Settings' template form: open for a new one, or editing one of the user's (its id), with
  // what is typed kept across redraws, and the service's complaints by field.
  tpl: { open: false, editing: "", name: "", instructions: "", sections: "", error: "", fields: {} },
  writing: [],
  meetingAnalysis: { preview: null, busy: false, error: "" },
  meeting: null, // the past meeting on its own page (meeting.js): { id, item, from, tab, … }
  returning: null, // where Back is taking the reader: { page, top, list, id }
  mtgShape: "",
  listTop: 0, // and how far down the list was
  reading: false, // at phone width: History shows the selected item's page instead of the list
  arriving: "", // the page an item was opened from, on the way to History
  landing: null, // the item opened from somewhere else, until the keyboard has come to it
  backTo: "", // where Back goes from an item opened that way
  toolsSig: "",
  meaningAsked: false, // finding by meaning was switched on, and waits for its download's button
  modelAsked: false, // the Download button was pressed and the service hasn't answered yet
  setupSavingSpeech: false, // wait for the chosen model and its size before offering Download again
  previewingPrompts: false,
  modelRefused: "", // why it answered no: setup's step says so until the next press
  update: null, // Settings' Updates: this build and what the last check found (/api/update)
  updateSig: "",
  updateAsked: null, // when the menu last asked to check: Settings scrolls to the answer
  updateScroll: 0, // until when it does (Date.now), while the groups above still load
  speech: null, // Settings' language, speech model and microphone choices (/api/speech)
  speechPending: null, // { key, value }: a choice that needs a download, waiting for a click
  ownStyle: { app: "", style: "" }, // Style by app: the app and style chosen in its form
  // Rewrite by app: the app chosen and the instruction typed, kept across redraws of Settings;
  // editing names the app whose saved instruction is being changed.
  xform: { app: "", text: "", editing: "" },
  editPending: null, // a CLI chosen to edit text, waiting for the user to confirm what it sends
  shadowPending: null, // a CLI chosen for the shadow cleanup, waiting for the same
  // Transforms: the form's name, instruction and shortcut, kept across redraws; editing names
  // the transform being changed; txState says how detecting its shortcut went.
  tx: { name: "", text: "", key: "", editing: "" },
  txState: "",
  // Modes (/api/modes): the mode being changed, what is typed in it and not yet saved, whether
  // its switches show, and what the last change to it said.
  modes: null,
  modeOpen: "",
  modeExample: undefined,
  modePreview: null,
  modeDraft: {},
  modeSwitches: false,
  modeState: "",
  modeWrong: "", // the field it is about, when the service refused what is in it
  // Its lists of a client's words: the one chosen to change ("" for a new one), whether they show,
  // and by list what is typed and not saved: { name, text, was: its words when it was opened }.
  wordSet: "",
  wordsOpen: false,
  wordDrafts: new Map(),
  wordState: "",
  wordSaving: false,
  // What left this computer (ledger.js): the counts Home and Settings show, and the page's list.
  left: null,
  trips: { who: "", items: [], more: false, loaded: false },
  clearing: false, // that page's Clear the record waits for its confirm
  forgetting: "", // whose voice Settings asks about before it is forgotten
  deleting: null, // the discarded item whose Delete permanently waits for its confirm
  replacing: null, // { id, action }: a corrected text, and what would replace it once agreed to
  again: null, // { id, offered, modes, mode }: Transcribe again for the item shown (again.js)
  spoken: null, // { id, mode, why }: its rewrite didn't come, and the words as spoken are offered
  calAddress: "", // Settings' calendar address as typed, before saving
  soundApps: null, // the apps a meeting's sound can be taken from: [{ id, name, calls }]
  soundOther: false, // one of another place is chosen by its ID
  optDraft: {}, // Settings' text fields (the notes model's address, ...) as typed, before saving
};
S.hist = S.lists.history;

function go(page) {
  if (window.location.hash !== `#${page}`) {
    window.location.hash = page;
  } else {
    route();
  }
}

/* A correction being typed. Its textarea is redrawn from it, and going to another page or another
   item leaves it here, until it is saved or cancelled: Fix a word goes on with it. */
const draftOf = (item) => S.drafts.get(item?.id)?.text ?? null;

function keepDraft(item, text) {
  if (!item) return;
  const draft = S.drafts.get(item.id);
  const from = draft?.from ?? item.text;
  if (text === from) S.drafts.delete(item.id);
  else S.drafts.set(item.id, { from, text, shown: draft?.shown ?? item.shown });
}

function startEditing(item) {
  S.editing = true;
  // Its text is another one by now, as after a new transcription: that is the one to correct.
  if (S.drafts.has(item?.id) && S.drafts.get(item.id).from !== item.text) S.drafts.delete(item.id);
}

function stopEditing(item) {
  S.editing = false;
  S.drafts.delete(item?.id);
}

function leaveEditing() {
  if (!S.editing) return;
  S.editing = false;
  if (S.drafts.size) showToast("Your correction is kept until you go on with it");
}

const draftNote = (item) =>
  S.drafts.get(item.id)?.from === item.text ? '<p class="why">You began to correct this, and it isn’t saved. <button type="button" class="link" data-action="edit">Go on</button></p>' : "";

/* What was pressed went with the page it was on: the keyboard goes to the new page itself, so that
   its name is read out and Tab comes to its first control. It can be focused only for that time: a
   click beside everything on it is no reason to. */
let pageOpen = "";
// To what had the keyboard before, if it is still there, and else to the page.
function giveBack(before) {
  if (before && before !== document.body && before.isConnected) before.focus({ preventScroll: true });
  else focusPage();
}

function focusPage() {
  nodes.page.setAttribute("tabindex", "-1");
  nodes.page.focus({ preventScroll: true });
}

let pageRevision = 0;

function route() {
  pageRevision++;
  const [key, pane] = window.location.hash.slice(1).split("/"); // settings/keys: one of its panes
  if (key === "settings" && pane) openPane(pane);
  // "live", the live panel's page, has no place in the sidebar; nor has "left", which opens
  // from Settings and Home and goes back to whichever it was, nor "todos", "day" and "year", which Home opens.
  const from = S.page;
  const opened = key.match(/^meeting-(\d+)$/); // a past meeting's own page
  const looked = key.match(/^look-(\d+)$/); // a dictation to look over, from the pill (Linux)
  S.page = opened ? "meeting" : looked ? "history" : NAV.some((n) => n[0] === key) || key === "live" || OTHER_PAGES.includes(key) ? key : "home";
  if (from === "settings" && S.page !== "settings" && S.move) {
    Object.assign(S.move, { upload: null, fileRequest: null, found: null, on: {}, error: "" });
  }
  if (from === "modes" && S.page !== "modes") {
    S.modeExample = undefined;
    S.modePreview = null;
  }
  if (S.page !== "meetings") stopSoundCheck();
  if (opened) meetingAt(Number(opened[1]));
  if (looked) openLook(Number(looked[1]));
  leaveEditing();
  useList(S.page);
  S.clearing = false;
  // An item opened from another page (Home's Recent, a meeting) opens as its own page when the
  // window is narrow; Back returns to where it was opened.
  S.reading = Boolean(S.arriving) && onList() && narrow();
  S.backTo = S.reading ? S.arriving : S.page === "left" ? (from === "home" ? "home" : "settings") : S.page === "help" ? (NAV.some((n) => n[0] === from) ? from : "home") : "";
  S.arriving = "";
  if (S.page !== "home") {
    leaveSetup();
    if (S.setupOpen) S.step = "";
    S.setupOpen = false;
    S.repair = S.recheck = false;
  }
  showSide(false, { back: false });
  // What plays goes on only where its player is.
  if (S.playing !== null && (!showsItem() || S.playing !== shownItem()?.id)) stopAudio();
  renderNav();
  nodes.scroller.scrollTop = 0;
  mountPage();
  returnToPlace();
  renderHeader();
  const moved = pageOpen && pageOpen !== window.location.hash;
  pageOpen = window.location.hash || "#home";
  if (moved && !S.returning && document.activeElement === document.body) focusPage();
  renderBanner(); // a call being on is said on every page but the Meetings page
  if (S.page === "settings") landOnSetting();
  else S.set.land = "";
  load(S.page);
}

async function refreshAll() {
  await loadHealth();
  await Promise.all([loadStats(), loadSettings(), loadHotkey()]);
  load(S.page);
}

// What the pages keep once fetched, forgotten so each loads afresh when next shown.
function forgetLoaded() {
  S.insights.clear();
  staleLists();
  S.meetings = null;
  S.notesModel = undefined;
}

async function poll() {
  const wasOffline = S.offline;
  await loadHealth();
  if (S.offline) return;
  if (wasOffline) {
    await refreshAll();
    return;
  }
  const before = S.count;
  await loadStats();
  if (before !== null && S.count !== before) {
    S.insights.clear();
    // Every list is out of date, not just this page's: History and Meetings load afresh
    // when next opened (History kept showing the morning's dictations under Home's new ones).
    staleLists();
    S.meetings = null;
    await load(S.page, { fresh: true });
  }
  if (onList() && S.hist.error) await load(S.page);
  if (S.page === "meetings" && (S.mtgError || S.mtgIn.error)) await (S.mtgError ? loadMeetings() : Promise.resolve()).then(() => loadMeetingsIn()).then(updatePage, () => {});
  if (S.page === "left") await pollTrips();
  if (S.page === "home") await pollHome();
  if (S.page === "help") {
    await loadHelp();
    if (S.page === "help") updateHelp();
  }
}

async function load(page, { fresh = false } = {}) {
  try {
    if (page === "home") {
      await Promise.all([loadInsights(7), loadRecent(), loadRecall(), loadSetup(), loadLeft(), S.service?.state === "recording" ? loadLive() : null, loadNotesModel()]);
    } else if (page === "insights") {
      await Promise.all([loadInsights(S.insightDays), loadMisspelled()]);
    } else if (page === "history" || page === "notes") {
      const stale = !S.hist.loaded || fresh || S.hist.stale;
      S.again = null; // a mode, or who edits text, may have changed on another page
      S.hist.stale = false;
      await Promise.all([loadPins(), loadNotesModel(), loadFolders(), loadDestinations(), loadFiles(), stale ? loadHistory({ reset: true }) : null]);
    } else if (page === "meetings") {
      await Promise.all([loadLive(), loadNotesModel(), loadFolders(), !S.meetings || fresh ? loadMeetings() : null]);
      if (S.page === page) updatePage(); // the list, before what is asked about its folder
      await loadMeetingsIn();
    } else if (page === "live") {
      await Promise.all([loadLive(), !S.meetings || fresh ? loadMeetings() : null]);
    } else if (page === "meeting") {
      await Promise.all([loadPins(), loadMeeting()]);
    } else if (page === "left") {
      await Promise.all([loadTrips(), S.settings ? null : loadSettings()]);
    } else if (page === "things") {
      await Promise.all([loadThings(), S.settings ? null : loadSettings()]);
    } else if (page === "help") {
      await loadHelp();
    } else if (page === "todos") {
      await Promise.all([loadTodos(), S.recall ? null : loadRecall()]); // what was decided, below them
    } else if (page === "day") {
      await loadDay();
    } else if (page === "year") {
      await loadYear();
    } else if (page === "dictionary") {
      await Promise.all([fresh ? loadSettings() : null, loadMisspelled()]);
    } else if (page === "modes") {
      await Promise.all([loadModes(), loadSettings(), loadNotesModel()]); // the apps dictated into, and who edits
    } else if (page === "shortcuts") {
      await loadModes();
    } else if (page === "settings") {
      // Listed afresh each time Settings opens: a microphone plugged in since shows up, and a
      // setting changed elsewhere (the menu bar, another window, the CLI) shows as it is now.
      await Promise.all([loadSettings(), loadSpeech(), loadTemplates(), loadFolders(), loadDestinations(), loadConnections(), loadLeft(), loadSoundApps(), S.settings?.calendar?.names ? loadCalendar() : null, loadRecordingFolders(), loadUpdate()]);
    }
  } catch (error) {
    if (page === "meeting" && S.meeting && !S.meeting.item) S.meeting.error = error.message;
    if (!S.offline) showToast(error.message, "error");
  }
  if (S.page === page) {
    updatePage();
    returnToPlace({ last: true });
    renderHeader();
    if (page === "settings") {
      showUpdates();
      landOnSetting(); // again, as the rows above it may have grown
      S.set.land = "";
    }
  }
}
