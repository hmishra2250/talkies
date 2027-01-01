"use strict";

/* ---------- pages ---------- */

function mountPage() {
  // Pages with inputs keep a fixed skeleton so typing never loses focus; the rest redraw whole.
  const split = onList();
  if (split || S.page === "meeting") {
    nodes.scroller.dataset.fill = "1";
    nodes.page.dataset.layout = split ? "split" : "meeting";
  } else {
    delete nodes.scroller.dataset.fill;
    delete nodes.page.dataset.layout;
  }
  if (split) {
    const lists = '<div class="list" data-region="list"></div><div class="reading" data-region="detail"></div>';
    // GNOME keeps search and the filter in the page, above the list and the pane.
    nodes.page.innerHTML = mac()
      ? lists
      : `<div class="tools-row">${searchTool(listTools())}${S.page === "history" ? `<span data-region="filter"></span>${buttonTool(listTools().button)}` : ""}</div><div class="cols">${lists}</div>`;
  } else if (S.page === "dictionary") {
    mountDictionary();
  } else if (S.page === "shortcuts") {
    nodes.page.innerHTML = `<div class="flow-2"><div data-region="keys"></div><div data-region="talk-key"></div><div data-region="spoken-edits"></div></div>`;
  } else if (S.page === "meetings") {
    mountMeetings();
    return;
  } else if (S.page === "meeting") {
    mountMeeting();
  } else if (S.page === "live") {
    mountLive();
    return;
  } else if (S.page === "home") {
    mountHome();
  } else if (S.page === "todos") {
    mountTodos();
  } else if (S.page === "day") {
    mountDay();
  } else if (S.page === "year") {
    mountYear();
  } else if (S.page === "things") {
    mountThings();
  } else if (S.page === "help") {
    mountHelp();
  } else {
    nodes.page.innerHTML = "";
  }
  updatePage();
}

function updatePage() {
  const page = S.page;
  if (page === "home") updateHome();
  else if (page === "insights") draw(nodes.page, insightsPage());
  else if (page === "settings") draw(nodes.page, settingsPage());
  else if (page === "modes") draw(nodes.page, modesPage());
  else if (page === "left") draw(nodes.page, leftPage());
  else if (page === "todos") updateTodos();
  else if (page === "day") updateDay();
  else if (page === "year") updateYear();
  else if (page === "history" || page === "notes" || page === "meeting") updateHistory();
  else if (page === "things") updateThings();
  else if (page === "help") updateHelp();
  else if (page === "dictionary") updateDictionary();
  else if (page === "shortcuts") updateShortcuts();
  else if (page === "meetings") updateMeetings();
  else if (page === "live") updateLive();
}

/* Home leads with the next useful action, from a recording to a saved dictation that needs
   copying, a meeting, or unfinished work. With nothing urgent, return to the day's words.
   How to dictate stays small after a successful recording. A new Talkies shows setup instead. */

const HOME_TODOS = 5; // shown beside
const HOME_SAID = 4; // dictations, which are longer: the two come out about as high

function mountHome() {
  if (settingUp()) {
    mountSetup();
    return;
  }
  leaveSetup();
  S.tip = ""; // it was seen, and Home is opened afresh
  nodes.page.innerHTML = `<div class="head home-head"><div data-region="home-top"></div><div class="home-do"><span data-region="home-talk"></span><span class="acts" data-region="home-acts"></span></div></div>
    <div data-region="home-next"></div>
    <div data-region="home-fix"></div>
    <div data-region="home-pins"></div>
    <div data-region="home-whats-new"></div>
    <div class="home-two"><div data-region="home-memory"></div><div data-region="home-recent"></div></div>
    <div data-region="home-ask"></div>
    <div class="home-foot"><div data-region="home-words"></div><div data-region="home-left"></div></div>`;
}

function updateHome() {
  const setup = settingUp();
  // Setup is over, or was opened: another page on the same address.
  if (setup !== Boolean(region("setup")) || (!setup && !region("home-top"))) mountHome();
  if (setup) {
    updateSetup();
    return;
  }
  if (setup === null) {
    paint("home-top", '<p class="empty">Loading…</p>');
    return;
  }
  paint("home-top", homeTop());
  paint("home-talk", leading() === "talk" ? "" : talkSmall());
  paint("home-acts", homeActs());
  paint("home-next", !["recording", "next"].includes(leading()) && S.recall?.next ? `<div class="grp pad next">${nextMeeting(S.recall.next, "h3")}</div>` : "");
  paint("home-fix", homeRows());
  paint("home-pins", homePins());
  paint("home-whats-new", homeUpdates());
  paintAsk();
  paint("home-memory", homeMemory());
  paint("home-recent", homeRecent());
  paint("home-words", homeWords());
  paint("home-left", leftLine()); // what left this computer (ledger.js)
}

// The question's box with what was typed in it: only where there is a meeting to ask about and a
// model to ask. How to get one is said on the Meetings page.
function paintAsk() {
  const before = region("home-ask")?.innerHTML;
  const field = paint("home-ask", S.recall?.latest && !nobodyAnswers() ? HOME_ASK : "");
  const input = field?.querySelector('[data-input="ask-meetings"]');
  if (input && before !== field.innerHTML) input.value = S.askMtg.question;
}

const hasHomeActivity = () => Boolean(Object.values(S.stats?.by_mode || {}).some((count) => Number(count) > 0) || S.recall?.latest || homeSaid().length);
// Only offer a day for a known, eligible recording. Resolve its local date afresh, including
// today's first recording, instead of inheriting an older range left open on the Day page.
function homeDay() {
  const dates = [S.recall?.latest?.created_at, ...homeSaid().map((item) => item.created_at)]
    .filter(Boolean).map((value) => new Date(value).getTime()).filter(Number.isFinite);
  return dates.length ? isoDay(new Date(Math.max(...dates))) : "";
}

// How many of the open to-dos are yours; from a service that doesn't say, those shown.
const yoursOpen = () => Number(S.recall?.yours ?? (S.recall?.actions || []).filter((item) => item.whose === "you").length);

const SPELLED = ["No", "One", "Two", "Three", "Four", "Five", "Six", "Seven", "Eight", "Nine", "Ten"];

// Priorities are independent of dictation count, so meeting users see their own work as well.
function leading() {
  const { state, mode } = S.service || {};
  if (state === "recording" && ["meeting", "note", "dictation"].includes(mode)) return "recording";
  if (S.recall?.to_copy && pasteReminder(S.recall.to_copy) !== (dismissedPaste ??= keptChoice("paste-dismissed", ""))) return "delivery";
  if (S.recall?.next) return "next";
  const work = openTodos();
  if (work.yours > 0 || work.today > 0 || work.late > 0 || S.recall?.to_retry?.count) return "waiting";
  if (callJustEnded()) return "call";
  return homeDay() ? "day" : hasHomeActivity() ? "saved" : "talk";
}

function homeTop() {
  const leads = leading();
  if (leads === "recording") return recordingNow(S.service.mode);
  if (leads === "delivery") return savedToCopy();
  if (leads === "next") return nextMeeting(S.recall.next);
  if (leads === "waiting") return waitingHead();
  if (leads === "call") return homeCall({ headline: true });
  if (leads === "day") return `<h2 class="big">Review your day</h2><p class="lead">Find your recordings and choose what to include in an update. Private recordings stay out of the update.</p><div class="acts home-acts"><button type="button" class="btn pri" data-action="home-day">Review the day</button></div>`;
  if (leads === "saved") return `<h2 class="big">Your recordings are here</h2><p class="lead">Open History to find, copy or correct your saved words.</p><div class="acts home-acts"><button type="button" class="btn pri" data-page-link="history">Open History</button></div>`;
  if (leads === "talk") return talkBig();
  return "";
}

// Dismissing the reminder never copies, changes History or counts as a successful paste.
const pasteReminder = (item) => `${item.id} ${item.created_at}`;
let dismissedPaste;

function hidePasteReminder(id) {
  const item = S.recall?.to_copy;
  if (item?.id !== id || leading() !== "delivery") return;
  dismissedPaste = pasteReminder(item);
  keepChoice("paste-dismissed", dismissedPaste);
  updateHome();
  focusPage();
  showToast("Reminder hidden. Your dictation is still in History.");
}

// Only the destination and id are shown here. The words stay in their own History item.
function savedToCopy() {
  const item = S.recall.to_copy;
  const into = item.app_name ? ` into ${esc(item.app_name)}` : "";
  return `<h2 class="big">Your words are saved</h2><p class="lead">Talkies couldn’t confirm a paste${into}. Review the saved text in History, then copy what you need.</p><div class="acts home-acts"><button type="button" class="btn pri" data-action="open-item" data-id="${Number(item.id)}">Review and copy</button><button type="button" class="link" data-action="home-hide-copy" data-id="${Number(item.id)}">Hide reminder</button></div>`;
}

function talkSmall() {
  if (dictationAccess().length || S.setup?.talk_key?.needs_restart || S.service?.needs_restart) return "";
  // One recording at a time: the key does nothing until this one ends.
  if (S.service?.state === "recording" && S.service.mode !== "dictation") return '<p class="hold">Dictation waits until you stop</p>';
  const talk = S.setup?.talk_key;
  if (talk && talk.on === false) {
    return `<p class="hold">${mac() ? "Dictate from the menu bar" : `Press <span class="keys">${caps(["Ctrl", "Super", "Space"], true)}</span> to talk`}</p>`;
  }
  const binding = S.hotkey?.binding || S.service?.hold_key || (mac() ? "Fn" : "Control_R");
  const name = describeBinding(binding);
  return `<p class="hold">Hold ${name.startsWith("the ") ? esc(name) : `<span class="keys">${caps(binding.split("+").filter(Boolean))}</span>`} to talk</p>`;
}

function recordingNow(mode) {
  const live = S.live?.active && S.live.mode === mode ? S.live : null;
  const named = mode === "meeting" && live ? meetingTitle(live, "") : "";
  const title = named ? `Recording ${esc(named)}` : mode === "meeting" ? "Recording a meeting" : mode === "dictation" ? "Recording a dictation" : "Recording a voice note";
  const paused = Boolean(S.service?.paused);
  const since = live?.meeting_stamp && named ? (paused ? "Paused" : "") : live?.started_at ? `${paused ? "Paused. Began" : "Since"} ${timeLabel(live.started_at)}` : paused ? "Paused" : "";
  const open = mode === "meeting" ? '<button type="button" class="btn" data-page-link="meetings">Open it</button>' : "";
  return `<h2 class="big">${title}</h2><p class="lead">${recordingDot(paused)}${esc(since || "Talkies is listening")}</p>
    <div class="acts home-acts"><button type="button" class="btn pri" data-action="${mode === "meeting" ? "mtg-stop" : mode === "dictation" ? "home-dictation-stop" : "note-stop"}">${mode === "dictation" ? "Finish the dictation" : "Stop and save"}</button>${open}</div>`;
}

// "in 11 min", "is starting", "began 8 min ago": how near the next meeting is, which stays here
// until it ends, for whoever comes late.
function startsIn(start) {
  const minutes = Math.ceil((new Date(start).getTime() - Date.now()) / 60000);
  if (minutes > 0) return `in ${minutes} min`;
  return minutes > -3 ? "is starting" : `began ${-minutes} min ago`;
}

// The next meeting: when, with whom, the one line of its brief worth reading now, and in.
function nextMeeting(next, tag = "h2") {
  const people = next.people || [];
  const more = people.length - 3;
  const who = people.length ? `, with ${more > 1 ? `${people.slice(0, 3).join(", ")} and ${more} others` : andList(people)}` : "";
  const at = `data-uid="${esc(next.uid)}" data-start="${esc(next.start)}"`;
  const line = next.line ? `<button type="button" class="owe" data-action="open-item" data-id="${Number(next.line.meeting_id)}" title="Open the meeting this is from">${esc(next.line.text)}</button>` : "";
  const join = next.call
    ? `<button type="button" class="btn pri" data-action="home-next" data-join="1" ${at}>Join and record<kbd>J</kbd></button><button type="button" class="btn" data-action="home-next" ${at}>Only record</button>`
    : `<button type="button" class="btn pri" data-action="home-next" ${at}>Record it<kbd>J</kbd></button>`;
  return `<${tag} class="${tag === "h2" ? "big" : "mid"}">${esc(next.title || "Your next meeting")} ${startsIn(next.start)}</${tag}>
    <p class="lead">${esc(`${timeLabel(next.start)} to ${timeLabel(next.end)}${who}`)}</p>${line}<div class="acts home-acts">${join}</div>`;
}

const andList = (names) => (names.length < 2 ? names.join("") : `${names.slice(0, -1).join(", ")} and ${names.at(-1)}`);

async function startNext(target) {
  const body = { uid: target.dataset.uid, start: target.dataset.start, ...(target.dataset.join ? { join: true } : {}) };
  target.disabled = true;
  try {
    await sendJson("/api/home/next", "POST", body);
    if (S.recall) S.recall.next = null;
    await loadHealth();
    await loadLive();
  } catch (error) {
    showToast(error.message, "error");
    target.disabled = false;
  }
  if (S.page === "home") updatePage();
}

// While Home is open: the minutes to the next meeting pass, and a new one comes near.
let homeRead = 0;
async function pollHome() {
  if (settingUp()) return;
  if (Date.now() - (S.setupAt || 0) > SETUP_STATUS_MS) await loadSetup();
  if (S.service?.state === "recording") await loadLive();
  if (Date.now() - homeRead > 30000) await Promise.all([loadRecall(), loadRecent(), loadNotesModel()]);
  if (S.page === "home") updatePage();
}

// Until it is learned the page's one big line is how to dictate, with the key itself in it, and
// under it the whole of it in order: where the words go, when to stop, and when one came out wrong.
const putRight = () => (Number(S.stats?.by_mode?.dictation || 0) ? '<p class="lead">A word came out wrong? Open the dictation in <button type="button" class="link" data-page-link="history">History</button> and press Fix a word: Talkies then offers to remember it.</p>' : "");
function talkBig() {
  if (dictationAccess().length || S.setup?.talk_key?.needs_restart || S.service?.needs_restart) {
    return '<h2 class="big">Finish setting up dictation</h2><p class="lead">Your settings and saved recordings stay in place while you check access.</p>';
  }
  const talk = S.setup?.talk_key;
  if (talk && talk.on === false) {
    return mac()
      ? `<h2 class="big">Dictate from the menu bar</h2><p class="lead">The talk key is off. Turn it on under Keys in <button type="button" class="link" data-page-link="settings" data-setting="hold_hotkey">${pageLabel("settings")}</button>.</p>`
      : `<h2 class="big">Press ${bigCaps(["Ctrl", "Super", "Space"])} and talk</h2><p class="lead">Click where the words should go first. Press it again to stop, and they are written there.</p>${putRight()}`;
  }
  const handsFree = mac() ? "To talk without holding it, add space." : "To talk without holding it, press it twice.";
  return `<h2 class="big">Hold ${talkCaps()} and talk</h2><p class="lead">Click where the words should go first. Let go when you have finished, and they are written there. ${handsFree}</p>${putRight() || HELP_LINE}`;
}

const HELP_LINE = '<p class="lead"><button type="button" class="link" data-page-link="help">Nothing appears when you talk?</button></p>';

function bigCaps(labels) {
  return `<span class="cap-run">${labels.map((label) => `<kbd class="cap">${esc(label)}</kbd>`).join("")}</span>`;
}

function talkCaps() {
  const binding = S.hotkey?.binding || S.service?.hold_key || (mac() ? "Fn" : "Control_R");
  const name = describeBinding(binding);
  if (name.startsWith("the ")) return esc(name); // "the Copilot key" is one key with no name on it
  return bigCaps(binding.split("+").filter(Boolean).map(keyLabel));
}

// One quiet line: its mark, what it is, a few words more, and what can be done.
function homeRow(mark, title, detail, acts) {
  return `<div class="row home-row"><span class="row-i" aria-hidden="true">${mark}</span><span class="step"><span>${title}</span>${detail ? `<span class="s">${detail}</span>` : ""}</span><span class="acts">${acts}</span></div>`;
}

function homeRows() {
  // What went wrong, the meeting that just ended, and one offer at a time.
  const rows = `${homeFix()}${leading() === "call" ? "" : homeCall()}${homeTip() || calendarRow() || homeYear()}`;
  return rows ? `<div class="grp todo fix">${rows}</div>` : "";
}

// A significant update is explained once, when there is no immediate problem to solve.
// Only dismissal is kept, and a failed save leaves the explanation available to try again.
const HOME_UPDATE = "updates-2026-12";
let homeUpdateSaving = false;

function homeUpdates() {
  const service = S.service || {};
  if (settingUp() !== false || !S.setup?.steps || Number(S.count) <= 0 || S.setup.steps.includes(HOME_UPDATE)
    || S.offline || document.hidden || service.state !== "idle" || service.busy
    || service.writing_up?.length || service.separating?.length || !modelState(service).usable
    || !stepDone("access") || homeFix() || onlyRecordingsWaiting() || leading() === "delivery") return "";
  return `<section aria-labelledby="home-update-title"><div class="sh"><h2 id="home-update-title">What’s new in Talkies</h2><button type="button" class="link" data-action="home-update-dismiss"${homeUpdateSaving ? " disabled" : ""}>${homeUpdateSaving ? "Saving…" : "Got it"}</button></div>
    <div class="grp todo">${homeRow(svg("search"), "Check the details", "Open a recording and choose Check details to review numbers, addresses and code before using the text.", '<button type="button" class="btn" data-page-link="history">Open History</button>')}
    ${homeRow(svg("book"), "Reuse a phrase", "Save a recording’s words as a snippet, then copy it from Dictionary or the command palette.", '<button type="button" class="btn" data-page-link="dictionary">Open Dictionary</button>')}
    ${homeRow(svg("info"), "Recover a missed paste", "When a paste can’t be confirmed, Home offers the saved recording so you can review and copy the words.", "")}</div></section>`;
}

async function dismissHomeUpdate() {
  if (homeUpdateSaving || !S.setup || S.setup.steps.includes(HOME_UPDATE)) return;
  homeUpdateSaving = true;
  updateHome();
  try {
    await sendJson("/api/setup", "POST", { step: HOME_UPDATE });
    if (S.setup && !S.setup.steps.includes(HOME_UPDATE)) S.setup.steps.push(HOME_UPDATE);
    if (S.page === "home") {
      updateHome();
      focusPage();
      tellReader("What’s new dismissed. The features are available in History and Dictionary.");
    }
  } catch (error) {
    showToast(`Couldn’t save your choice. ${error.message}`, "error");
  } finally {
    homeUpdateSaving = false;
    if (S.page === "home") updateHome();
  }
}

// What went wrong, each with its one way out.
function homeFix() {
  const service = S.service || {};
  const fetching = ["downloading", "loading"].includes(service.model_download?.state) && service.model_download_for !== "meetings";
  const rows = [];
  if (homeError) rows.push(homeRow(svg("info"), "Couldn’t load your latest work", S.recall ? "Showing the last loaded work. Try again for the latest changes." : "Your saved recordings are still in History. Try again to load Home.", '<button type="button" class="btn" data-action="home-refresh">Try again</button>'));
  if (!S.offline && (service.model_ready === false || service.model_upgrade || fetching)) rows.push(modelStep(service, false));
  const blocker = setupBlocker();
  if (blocker && blocker !== "access" && service.state !== "recording") {
    const issue = blocker === "key" ? "Talkies can’t hear the talk key yet" : "Check your speech model";
    rows.push(homeRow(svg("info"), issue, "Check the model, microphone, talk key and pasting.", '<button type="button" class="btn" data-action="setup-repair">Check dictation</button>'));
  }
  const lost = S.recall?.to_retry;
  if (lost?.count && !(leading() === "waiting" && onlyRecordingsWaiting())) rows.push(lostRow(lost));
  return rows.join("");
}

// Saved audio is the task itself when there are no personal to-dos to lead with.
function onlyRecordingsWaiting() {
  const { yours, today, late } = openTodos();
  return Boolean(S.recall?.to_retry?.count && !yours && !today && !late);
}

function lostTitle(lost) {
  const count = Number(lost.count);
  return `${SPELLED[count] || fmt(count)} ${plural(count, "recording")} ${count === 1 ? "needs" : "need"} transcription`;
}

function lostDetail(lost) {
  const where = lost.app_name && lost.mode === "dictation" ? ` in ${lost.app_name}` : "";
  const when = whenLong(lost.created_at).replace(/^(Today|Yesterday)/, word => word.toLowerCase());
  return lost.count > 1
    ? `Your audio is saved. Latest recorded ${when}${where}.`
    : `Your audio is saved${lost.seconds ? ` (${fmtSeconds(lost.seconds)})` : ""}. Recorded ${when}${where}.`;
}

function lostActions(lost, prominent = false) {
  const review = prominent ? "btn pri" : "btn";
  return lost.count > 1
    ? `<button type="button" class="${review}" data-action="home-lost">Review recordings</button>`
    : `<button type="button" class="btn" data-action="home-listen" data-id="${lost.id}">Listen</button><button type="button" class="${review}" data-action="home-retry" data-id="${lost.id}"${S.busy.has(lost.id) ? " disabled" : ""}>${S.busy.has(lost.id) ? "Transcribing…" : "Try again"}</button>`;
}

function lostHead(lost) {
  return `<h2 class="big">${esc(lostTitle(lost))}</h2><p class="lead">${esc(lostDetail(lost))}</p><div class="acts home-acts">${lostActions(lost, true)}</div>`;
}

function lostRow(lost) {
  return homeRow('<i class="lost-dot"></i>', esc(lostTitle(lost)), esc(lostDetail(lost)), lostActions(lost));
}

async function retryLost(id) {
  S.busy.add(id);
  updatePage();
  try {
    await sendJson(`/api/transcripts/${id}/retry`, "POST", {});
    showToast("Written. It’s in History");
  } catch (error) {
    showToast(error.message, "error");
  }
  S.busy.delete(id);
  staleLists();
  await Promise.all([loadStats(), loadRecall(), loadRecent()]);
  if (S.page === "home") updatePage();
}

function homeActs() {
  const service = S.service || {};
  const recording = service.state === "recording";
  if (recording) return ""; // said in the big line, with its Stop
  const off = S.offline || recording || service.busy ? " disabled" : "";
  return `<button type="button" class="btn" data-action="mtg-start"${off}>${svg("people")}Record a meeting</button><button type="button" class="btn" data-action="note-start"${off}>${svg("note")}Record a voice note${caps(noteKeys(), !mac())}</button>`;
}

const HOME_ASK = `<form class="askq" data-form="home-ask"><input class="field" name="question" data-input="ask-meetings" maxlength="500" placeholder="Ask your meetings a question" aria-label="Ask your meetings a question" autocomplete="off" spellcheck="true"><kbd class="in" aria-hidden="true">/</kbd><button type="submit" class="btn">Ask</button></form>`;

// Asked on the Meetings page, which says who answers. Only a model on this computer is asked
// straight away: with a cloud one, that page says what would be sent, and waits for its button.
// What you promised is answered from your to-dos, with no model at all (ask_todos.py).
// ``folder``: only that one's meetings; from Home, all of them, whichever was chosen before.
async function askFromHome(folder = 0) {
  if (!S.askMtg.question.trim()) return;
  if (folder !== S.mtgIn.id) chooseMeetingsIn(folder);
  askAnew();
  go("meetings");
  await loadNotesModel();
  if ((S.notesModel && !S.notesModel.cloud) || (await askTodos())) await askMeetings();
  else {
    updatePage();
    nodes.page.querySelector('[data-input="ask-meetings"]')?.focus();
  }
}

// Settings, Move from another app (import.js), which looks for the apps once it is chosen.
const MOVE_LINE = 'Coming from another dictation app? <button type="button" class="link" data-action="move-open">Bring its words over</button>';

// How Home opens the meeting something was said in: the one place to point it at a line, once
// meetings can be opened at one.
function meetingLink(source) {
  return `data-action="open-item" data-id="${Number(source.meeting_id)}"`;
}

const teach = (title, text, action = "") => `<div class="sh"><h2>${title}</h2></div><div class="grp teach"><p>${text}</p>${action}</div>`;

function homeMemory() {
  const data = S.recall;
  if (!data) return "";
  const actions = data.actions || []; // with those added by hand, there are some before any write-up
  if (!data.latest && !actions.length) {
    return teach("From your meetings", `Record a meeting, and what was decided and who does what are listed here. Talkies also offers to record when a call starts.`);
  }
  if (!data.written && !actions.length) {
    const last = data.latest;
    return last.written
      ? ""
      : teach("From your meetings", `Write up ${esc(last.title)}, and its decisions and action items are listed here.`, `<button type="button" class="btn" ${meetingLink(last)}>Open the meeting</button>`);
  }
  if (!actions.length) return "";
  // Yours, when a write-up says any are (meeting_recall.py puts those first); else what is open
  // for whoever. The rest are a click away. One ticked just now stays, to be unticked.
  const mine = actions.some((item) => item.whose === "you");
  const rows = actions
    .map((item, i) => (mine && item.whose !== "you" ? "" : todoItem(item, i, "home-tick", item.say)))
    .filter(Boolean)
    .slice(0, HOME_TODOS);
  const more = `<button type="button" class="link" data-page-link="todos">${openTodos().all > rows.length ? `Show all ${fmt(openTodos().all)}` : "Show all"}</button>`;
  return `<div class="sh"><h2>${mine ? "Still to do" : "Still open, whoever does it"}</h2>${more}</div><div class="memory"><ul class="grp">${rows.join("")}</ul></div>`;
}

// What the last meetings decided: nothing to do about it, so it comes last in To-dos.
function decidedLately() {
  const rows = (S.recall?.decisions || [])
    .slice(0, 3)
    .map((item) => `<li class="mem">${memLine(item, item.text)}</li>`)
    .join("");
  return rows ? `<div class="memory decided"><div class="sh"><h2>Decided lately</h2></div><ul class="grp">${rows}</ul></div>` : "";
}

async function tickAction(box) {
  await tickTodo(S.recall?.actions[Number(box.dataset.index)], Boolean(box.checked));
}

let homeCopied = 0; // the dictation just copied from Home: its button says so for a moment
let copiedTimer = null;

const homeSaid = () => (S.recent || []).filter((item) => canPin(item) && compact(item.text)).slice(0, HOME_SAID);

// The first words of a longer text, ending at a word.
function firstWords(text, most) {
  if (text.length <= most) return text;
  const cut = text.slice(0, most + 1);
  return `${cut.slice(0, cut.lastIndexOf(" ") > most / 2 ? cut.lastIndexOf(" ") : most).replace(/[\s,;:.]+$/, "")}…`;
}

function homeRecent() {
  if (!S.recent) return "";
  const said = homeSaid();
  if (!said.length) {
    return `<div class="sh"><h2>Last dictations</h2><button type="button" class="link" ${homeDay() ? 'data-action="home-day"' : 'data-page-link="day"'}>Your day</button></div><div class="grp teach"><p>What you dictate is kept here, to copy or correct. Click into any text field, hold ${esc(talkKey())} and talk.</p></div>`;
  }
  const rows = said.map((item, i) => {
    const text = inLine(item.text);
    const day = dayLabel(item.created_at);
    const when = day === "Today" ? timeLabel(item.created_at) : day === "Yesterday" ? `yesterday at ${timeLabel(item.created_at)}` : whenLong(item.created_at);
    const done = homeCopied === item.id;
    return `<li class="mem"><button type="button" class="mem-b" data-action="open-item" data-id="${item.id}"><span class="say">${esc(firstWords(text, 100))}</span><span class="app-n">${esc([appName(item), when].filter(Boolean).join(", "))}</span></button><button type="button" class="btn copy-b${done ? " done" : ""}" data-action="home-copy" data-id="${item.id}" data-focus="home-copy-${i}" aria-label="${done ? "Copied" : `Copy: ${esc(text.slice(0, 80))}`}">${done ? `${svg("check")}Copied` : `<span>Copy</span><kbd>${i + 1}</kbd>`}</button></li>`;
  });
  return `<div class="sh"><h2>Last dictations</h2><span class="sh-links"><button type="button" class="link" ${homeDay() ? 'data-action="home-day"' : 'data-page-link="day"'}>Your day</button><button type="button" class="link" data-page-link="history">Show all</button></span></div><div class="memory said"><ul class="grp">${rows.join("")}</ul></div>`;
}

async function copySaid(id) {
  try {
    await sendJson(`/api/transcripts/${id}/paste`, "POST", {});
  } catch (error) {
    showToast(error.message, "error");
    return;
  }
  homeCopied = id;
  if (S.page === "home") updatePage();
  tellReader(`Copied. Paste anywhere with ${mac() ? "⌘V" : "Ctrl+V"}.`);
  window.clearTimeout(copiedTimer);
  copiedTimer = window.setTimeout(() => {
    homeCopied = 0;
    if (S.page === "home") updatePage();
  }, 1500);
}

// Home's own keys: a dictation's number copies it, J joins the next meeting, / asks. Never while
// something is being typed, or with a modifier: those belong to the window and the system.
function homeKey(event) {
  if (S.page !== "home" || settingUp() !== false || event.defaultPrevented) return;
  if (event.metaKey || event.ctrlKey || event.altKey || event.repeat) return;
  if (typesText(event.target) || event.target?.isContentEditable || answererSheet.open) return;
  if (/^[1-9]$/.test(event.key)) {
    const item = homeSaid()[Number(event.key) - 1];
    if (!item) return;
    event.preventDefault();
    copySaid(item.id);
  } else if (event.key === "/") {
    const field = nodes.page.querySelector('[data-input="ask-meetings"]');
    if (!field) return;
    event.preventDefault();
    field.focus();
  } else if (event.key.toLowerCase() === "j" && S.recall?.next && S.service?.state !== "recording") {
    const button = nodes.page.querySelector('[data-action="home-next"]');
    if (!button || button.disabled) return;
    event.preventDefault();
    startNext(button);
  }
}
document.addEventListener("keydown", homeKey);

async function homeAction(action, target) {
  if (action === "home-copy") await copySaid(Number(target.dataset.id));
  else if (action === "home-hide-copy") hidePasteReminder(Number(target.dataset.id));
  else if (action === "home-next") await startNext(target);
  else if (action === "home-retry") await retryLost(Number(target.dataset.id));
  else if (action === "home-refresh") await retryHome();
  else if (action === "home-update-dismiss") await dismissHomeUpdate();
  else if (action === "home-day") {
    const day = homeDay();
    if (day) await openDay(day);
    else go("history");
  }
  else if (action === "home-call-dismiss") dismissCall(Number(target.dataset.id));
  else if (action === "home-dictation-stop") await endDictation("stop");
  else if (action === "home-lost") openHistory("", "failed");
  else if (action === "home-listen") {
    await openItem(Number(target.dataset.id));
    const item = shownItem();
    if (item?.id === Number(target.dataset.id)) await playFrom(item, 0);
  }
  else if (action === "home-tip") return (S.tip = ""), updateHome(), true;
  else if (action === "home-year") return seeYear(Number(target.dataset.year), target.dataset.see === "1"), true;
  else return false;
  return true;
}

/* One tip, once: after the tenth dictation, when the key is known and what is left to learn is that
   the words needn't be ready. Kept as given the moment it is on screen (first_run.py), and gone
   when this page is next opened. Never to somebody with many more behind them, nor where nothing
   is tidied. */
const TIP_AFTER = 10;
const TIP_UNTIL = 40;

function homeTip() {
  if (dictationAccess().length || S.setup?.talk_key?.needs_restart) return "";
  const said = Number(S.stats?.by_mode?.dictation || 0);
  const due = said >= TIP_AFTER && said <= TIP_UNTIL && S.setup?.steps && !S.setup.steps.includes("tip");
  // Something that went wrong comes first: the tip waits until it is seen to.
  if (due && !document.hidden && !homeFix() && ["standard", "polished"].includes(S.settings?.cleanup_level)) {
    markStep("tip");
    S.tip = "shown";
  }
  if (S.tip !== "shown") return "";
  return homeRow(svg("info"), "You don’t have to know the sentence before you start.", "Say it badly; it’s tidied.", '<button type="button" class="btn" data-action="home-tip">Got it</button>');
}

/* The year as a picture (year.js), offered while people look back: from December 20 to January 10,
   to someone with enough of a year to draw, and until it was seen or put away. */
const YEAR_WORDS = 2000;
const YEAR_SEEN = "year-seen";

function yearOffered(now = new Date()) {
  const [month, day] = [now.getMonth(), now.getDate()];
  if (month === 11 && day >= 20) return now.getFullYear();
  return month === 0 && day <= 10 ? now.getFullYear() - 1 : 0;
}

function homeYear() {
  const year = yearOffered();
  if (!year || Number(S.stats?.total_words || 0) < YEAR_WORDS || keptChoice(YEAR_SEEN, 0) >= year) return "";
  const button = (see, words, look) => `<button type="button" class="btn${look}" data-action="home-year" data-year="${year}" data-see="${see}">${words}</button>`;
  return homeRow(svg("chart"), `Your ${year} is ready`, `Every day you talked, as one picture. It stays on ${where()}.`, `${button("", "Not now", "")}${button("1", "See it", "")}`);
}

function seeYear(year, see) {
  keepChoice(YEAR_SEEN, year);
  if (!see) return updateHome();
  S.year = { ...S.year, which: year };
  go("year");
}

// The numbers are Insights' own page now: one line says how the week went, and links there. With
// nothing dictated yet there is no week, but there may be another app's words to bring.
function homeWords() {
  const data = S.insights.get(7);
  if (data && !data.first_day) return `<p class="home-words">${MOVE_LINE}</p>`;
  if (!data) return "";
  const before = sum(data.daily.slice(-14, -7).map((d) => d.words));
  return `<p class="home-words">${fmt(data.words)} ${plural(data.words, "word")} this week. ${esc(compareLead(data.words, before, data.first_day))} <button type="button" class="link" data-page-link="insights">Insights</button></p>`;
}

let homeError = false;
let homeAsked = 0;

async function loadRecall() {
  const asked = ++homeAsked;
  const pinRead = ++pinsAsked;
  homeRead = Date.now();
  const revision = savedContentRevision;
  try {
    const { pins, ...recalled } = await getJson("/api/home");
    if (asked !== homeAsked) return;
    takePins(pinRead, pins);
    S.recall = recalled;
    homeError = false;
    loadProofs([...(S.recall.actions || []), ...(S.recall.decisions || [])].map((item) => item.meeting_id), { again: true });
  } catch (error) {
    if (asked !== homeAsked) return;
    // Do not restore words removed during this request, or retain them after an auth refusal.
    if (revision !== savedContentRevision || error.body?.auth) {
      S.recall = null;
      takePins(pinRead, []);
    }
    homeError = true;
  }
}

async function retryHome() {
  await loadRecall();
  if (S.page === "home") updateHome();
}

// The sentence under the weekly total: the comparison that explains it. Only gains are called
// out; a quieter week is stated, not scored.
function compareLead(now, before, firstDay) {
  const started = parseDay(firstDay);
  if (Date.now() - started.getTime() < 7 * 86400000) return "Your first week with Talkies.";
  if (!before) return "Nothing the week before.";
  const last = `last week’s ${fmt(before)} ${plural(before, "word")}`;
  const ratio = now / before;
  const spelled = ["", "", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten"];
  if (ratio >= 2.5) {
    const n = Math.round(ratio);
    return `About ${spelled[n] || fmt(n)} times ${last}.`;
  }
  if (ratio >= 2.05) return `More than twice ${last}.`;
  if (ratio >= 1.95) return `Twice ${last}.`;
  if (ratio >= 1.75) return `Nearly twice ${last}.`;
  if (ratio >= 1.1) return `${Math.round((ratio - 1) * 100)}% more than ${last}.`;
  if (ratio > 0.9) return `About the same as ${last}.`;
  return `Last week, ${fmt(before)} ${plural(before, "word")}.`;
}

function sum(values) {
  return values.reduce((a, b) => a + b, 0);
}

// The service has said its speech model isn't downloaded (an older service says nothing).
function modelMissing() {
  return S.service?.model_ready === false && !S.offline;
}

// The speech model's step: its size and a Download button; then a progress bar in megabytes
// and percent; an error with Try again when the download failed.
function modelStep(service, ok) {
  // A download of the model for meetings is shown under Settings, Meetings, not here.
  const download = service.model_download_for === "meetings" ? {} : service.model_download || {};
  const current = modelState(service);
  const name = current.target;
  const size = current.size;
  const better = Boolean(service.model_ready && service.model_upgrade);
  let detail = better
    ? `${name}${size ? `, ${size}` : ""}: fewer mistakes than ${modelName(service.model)}, which you dictate with until it’s here.`
    : `${name}${size ? `, ${size}` : ""}. It stays on ${where()}, and transcribing never needs the internet.`;
  let extra = "";
  let action = "<span></span>";
  if (ok) {
    detail = `${name} is on ${where()}.`;
  } else if (download.state === "downloading") {
    const percent = Math.max(0, Math.min(100, Number(download.percent) || 0));
    const total = download.total ? ` of ${fmt(megabytes(download.total))} MB` : " MB";
    detail = `${fmt(megabytes(download.done))}${total}, ${percent}%${largerCopy(download)}`;
    extra = `<span class="meter" role="progressbar" aria-label="Speech model download" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${percent}"><i style="width:${percent}%"></i></span>`;
  } else if (download.state === "loading") {
    detail = "Downloaded. Getting it ready…";
    extra = '<span class="meter" role="progressbar" aria-label="Speech model download" aria-valuemin="0" aria-valuemax="100" aria-valuenow="100"><i style="width:100%"></i></span>';
  } else if (current.failed) {
    detail = `Couldn’t ${current.loadFailed ? "load" : "download"} it. ${current.error}.`;
    action = '<button type="button" class="btn pri" data-action="model-download">Try again</button>';
  } else {
    action = `<button type="button" class="btn pri" data-action="model-download"${S.modelAsked ? " disabled" : ""}>Download</button>`;
  }
  const tone = current.failed && !ok ? " err" : "";
  const title = current.loadFailed ? "Load the speech model" : better ? "Download the better speech model" : "Download the speech model";
  return `<div class="row model-step" data-region="model-step"><span class="row-i"><span class="tick${ok ? " done" : ""}" aria-label="${ok ? "Done" : "To do"}">${ok ? svg("check") : ""}</span></span><span class="step"><span>${title}</span><span class="s${tone}">${esc(detail)}</span>${extra}</span>${action}</div>`;
}

function megabytes(bytes) {
  return Math.round((Number(bytes) || 0) / 1e6);
}

// Bytes as Finder and Files show them: "2.5 GB", "661 MB".
function sizeLabel(bytes) {
  const value = Number(bytes) || 0;
  if (!value) return "";
  return value >= 1e9 ? `${(value / 1e9).toFixed(1)} GB` : `${fmt(megabytes(value))} MB`;
}

async function downloadModel(body = {}) {
  if (S.modelAsked) return;
  S.modelAsked = true;
  S.fetched = null;
  S.modelRefused = "";
  updatePage();
  try {
    const response = await sendJson("/api/model/download", "POST", body);
    S.service = { ...(S.service || {}), ...response };
    // Another download holds the line: one at a time.
    if (response.started === false && ["downloading", "loading"].includes(response.model_download?.state)) {
      showToast(`${modelName(response.model_download.model)} is downloading. Try again once it’s done`);
    }
  } catch (error) {
    const setup = Boolean(region("setup"));
    if (setup) S.modelRefused = error.message;
    if (!setup || S.step !== "model") showToast(error.message, "error");
  }
  S.modelAsked = false;
  await loadHealth();
  if (S.page === "home") updatePage();
}
