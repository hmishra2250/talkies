"use strict";

/* ---------- pages ---------- */

function mountPage() {
  // Pages with inputs keep a fixed skeleton so typing never loses focus; the rest redraw whole.
  const split = S.page === "history";
  if (split || S.page === "meeting") {
    nodes.scroller.dataset.fill = "1";
    nodes.page.dataset.layout = split ? "split" : "meeting";
  } else {
    delete nodes.scroller.dataset.fill;
    delete nodes.page.dataset.layout;
  }
  if (S.page === "history") {
    const lists = '<div class="list" data-region="list"></div><div class="reading" data-region="detail"></div>';
    // GNOME keeps search and the filter in the page, above the list and the pane.
    nodes.page.innerHTML = mac()
      ? lists
      : `<div class="tools-row">${searchTool(toolSpec())}<span data-region="filter"></span></div><div class="cols">${lists}</div>`;
  } else if (S.page === "dictionary") {
    nodes.page.innerHTML = `
      ${mac() ? "" : `<div class="tools-row">${searchTool(toolSpec())}</div>`}
      <div data-region="app-learned"></div>
      <div data-region="misspelled"></div>
      <div class="sh"><h2>Add a word</h2></div>
      <form class="grp addform" data-form="dict">
        <label>When it hears<input class="field" name="phrase" maxlength="100" placeholder="cube control (optional)" autocomplete="off" spellcheck="false"></label>
        <label>Write<input class="field" name="replacement" maxlength="200" required placeholder="kubectl" autocomplete="off" spellcheck="false"></label>
        <button type="submit" class="btn pri">Add word</button>
      </form>
      <p class="form-state" data-region="dict-state" role="status"></p>
      <div class="sh"><h2>Your words</h2><span class="aside" data-region="dict-cap"></span></div>
      <div data-region="dict"></div>
      <p class="note">Talkies spells these your way. Fixing a dictation in History, or where you dictated it, suggests words to add here. Coming from another dictation app? <button type="button" class="link" data-action="move-open">Bring its words over</button></p>
      <div data-region="project-names"></div>
      <div class="sh"><h2>Snippets</h2></div>
      <form class="grp addform" data-form="snip">
        <label>When you say<input class="field" name="trigger" maxlength="60" required placeholder="my calendar link" autocomplete="off" spellcheck="false"></label>
        <label>Write<textarea class="field" name="expansion" maxlength="4000" required rows="1" placeholder="https://cal.com/you" spellcheck="false"></textarea></label>
        <button type="submit" class="btn pri">Add snippet</button>
      </form>
      <p class="form-state" data-region="snip-state" role="status"></p>
      <div data-region="snips"></div>
      <p class="note">Say a phrase, and Talkies writes your saved text in its place: a link, an address, a sign-off. In dictations and notes, not meetings.</p>`;
  } else if (S.page === "shortcuts") {
    nodes.page.innerHTML = `<div class="form"><div data-region="keys"></div><div data-region="talk-key"></div><div data-region="spoken-edits"></div></div>`;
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
  } else {
    nodes.page.innerHTML = "";
  }
  updatePage();
}

function updatePage() {
  const page = S.page;
  if (page === "home") updateHome();
  else if (page === "insights") draw(nodes.page, insightsPage());
  else if (page === "notes") draw(nodes.page, notesPage());
  else if (page === "settings") draw(nodes.page, settingsPage());
  else if (page === "modes") draw(nodes.page, modesPage());
  else if (page === "left") draw(nodes.page, leftPage());
  else if (page === "todos") updateTodos();
  else if (page === "day") updateDay();
  else if (page === "year") updateYear();
  else if (page === "history" || page === "meeting") updateHistory();
  else if (page === "dictionary") {
    updateDictionary();
    updateSnippets();
  }
  else if (page === "shortcuts") updateShortcuts();
  else if (page === "meetings") updateMeetings();
  else if (page === "live") updateLive();
}

/* Home: what is waiting for you, then what you said last, then a question. The one big line is the
   most pressing thing: a recording under way, the next meeting, how much is waiting, or that
   nothing is. How to dictate is that line until you have done it a few times, and small beside it
   from then on. A new Talkies shows its setup here instead (setup.js). */

const LEARNED = 20; // dictations, after which the talk key needs no headline
const HOME_TODOS = 5; // shown beside
const HOME_SAID = 4; // dictations, which are longer: the two come out about as high

function mountHome() {
  if (settingUp()) {
    mountSetup();
    return;
  }
  leaveSetup();
  nodes.page.innerHTML = `<div data-region="home-top"></div>
    <div data-region="home-fix"></div>
    <div data-region="home-year"></div>
    <div class="home-two"><div data-region="home-memory"></div><div data-region="home-recent"></div></div>
    <div class="grp starts"><span class="starts-q" data-region="home-ask"></span><span class="starts-b" data-region="home-acts"></span></div>
    <div data-region="home-decided"></div>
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
  paint("home-fix", homeFix());
  paint("home-year", homeYear());
  paint("home-acts", homeActs());
  paintAsk("home-ask", S.recall?.latest ? HOME_ASK : "");
  paint("home-memory", homeMemory());
  paint("home-recent", homeRecent());
  paint("home-decided", homeDecided());
  paint("home-words", homeWords());
  paint("home-left", leftLine()); // what left this computer (ledger.js)
}

// The question's box with what was typed in it, or, when nobody can answer, how to change that.
function paintAsk(name, box) {
  const before = region(name)?.innerHTML;
  const field = paint(name, box && nobodyAnswers() ? needModel() : box);
  const input = field?.querySelector('[data-input="ask-meetings"]');
  if (input && before !== field.innerHTML) input.value = S.askMtg.question;
}

const learned = () => Number(S.stats?.by_mode?.dictation || 0) >= LEARNED;

// How many of the open to-dos are yours; from a service that doesn't say, those shown.
const yoursOpen = () => Number(S.recall?.yours ?? (S.recall?.actions || []).filter((item) => item.whose === "you").length);

const SPELLED = ["No", "One", "Two", "Three", "Four", "Five", "Six", "Seven", "Eight", "Nine", "Ten"];

function homeTop() {
  const service = S.service || {};
  const mode = service.state === "recording" ? service.mode : "";
  if (mode === "meeting" || mode === "note") return homeHead(recordingNow(mode));
  if (!learned()) return `${talkBig()}${S.recall?.next ? `<div class="grp pad next">${nextMeeting(S.recall.next, "h3")}</div>` : ""}`;
  if (S.recall?.next) return homeHead(nextMeeting(S.recall.next));
  if (!S.recall) return homeHead(""); // not known yet, so nothing is claimed
  const waiting = yoursOpen() + Number(S.recall.to_retry?.count || 0);
  if (!waiting) return homeHead('<h2 class="big">Nothing waiting</h2>');
  return homeHead(`<h2 class="big">${SPELLED[waiting] || fmt(waiting)} ${plural(waiting, "thing")} waiting</h2>`);
}

// What leads, with the talk key small beside it.
function homeHead(html) {
  return `<div class="head home-head"><div>${html}</div>${talkSmall()}</div>`;
}

function talkSmall() {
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
  const title = named ? `Recording ${esc(named)}` : mode === "meeting" ? "Recording a meeting" : "Recording a voice note";
  const paused = Boolean(S.service?.paused);
  const since = live?.started_at ? `${paused ? "Paused. Began" : "Since"} ${timeLabel(live.started_at)}` : paused ? "Paused" : "";
  const open = mode === "meeting" ? '<button type="button" class="btn" data-page-link="meetings">Open it</button>' : "";
  return `<h2 class="big">${title}</h2><p class="lead">${recordingDot(paused)}${esc(since || "Talkies is listening")}</p>
    <div class="acts home-acts"><button type="button" class="btn pri" data-action="${mode === "meeting" ? "mtg-stop" : "note-stop"}">Stop and save</button>${open}</div>`;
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
    ? `<button type="button" class="btn pri" data-action="home-next" data-join="1" ${at}>Join and record<kbd class="k">J</kbd></button><button type="button" class="btn" data-action="home-next" ${at}>Only record</button>`
    : `<button type="button" class="btn pri" data-action="home-next" ${at}>Record it<kbd class="k">J</kbd></button>`;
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
  if (S.service?.state === "recording") await loadLive();
  if (Date.now() - homeRead > 30000) await Promise.all([loadRecall(), loadNotesModel()]);
  if (S.page === "home") updatePage();
}

// Until it is learned the page's one big line is how to dictate, with the key itself in it.
function talkBig() {
  const talk = S.setup?.talk_key;
  if (talk && talk.on === false) {
    return mac()
      ? `<h2 class="big">Dictate from the menu bar</h2><p class="lead">The talk key is off. Turn it on under Keys in <button type="button" class="link" data-page-link="settings" data-setting="hold_hotkey">${pageLabel("settings")}</button>.</p>`
      : `<h2 class="big">Press ${bigCaps(["Ctrl", "Super", "Space"])} and talk</h2><p class="lead">Press it again to stop, and your words are pasted at your cursor.</p>`;
  }
  const handsFree = mac() ? "Add space to go hands-free." : "Press it twice to go hands-free.";
  return `<h2 class="big">Hold ${talkCaps()} and talk</h2><p class="lead">Let go to paste at your cursor. ${handsFree}</p>`;
}

function bigCaps(labels) {
  return `<span class="cap-run">${labels.map((label) => `<kbd class="cap">${esc(label)}</kbd>`).join("")}</span>`;
}

function talkCaps() {
  const binding = S.hotkey?.binding || S.service?.hold_key || (mac() ? "Fn" : "Control_R");
  const name = describeBinding(binding);
  if (name.startsWith("the ")) return esc(name); // "the Copilot key" is one key with no name on it
  return bigCaps(binding.split("+").filter(Boolean).map(keyLabel));
}

// What went wrong, each with its one way out.
function homeFix() {
  const service = S.service || {};
  const fetching = ["downloading", "loading"].includes(service.model_download?.state) && service.model_download_for !== "meetings";
  const rows = [];
  if (!S.offline && (service.model_ready === false || service.model_upgrade || fetching)) rows.push(modelStep(service, false));
  const needed = (S.setup?.access || []).filter((item) => item.state === "needed");
  // On a Mac the banner above the page says so already.
  if (needed.length && !service.permissions) {
    rows.push(`<div class="row"><span class="tick" aria-hidden="true"></span><span class="step"><span>${needed.some((item) => item.key === "keyboards") ? "Talkies can’t hear the talk key yet" : "Talkies can’t paste into other apps yet"}</span></span><button type="button" class="btn" data-action="setup-open" data-step="access">Put it right</button></div>`);
  }
  const lost = S.recall?.to_retry;
  if (lost?.count) rows.push(lostRow(lost));
  return rows.length ? `<div class="grp todo fix">${rows.join("")}</div>` : "";
}

// A recording that no words came of: its sound is there, so it can be tried again.
function lostRow(lost) {
  const what = { note: "voice note", meeting: "meeting" }[lost.mode] || "dictation";
  const many = lost.count > 1;
  const title = many ? `${SPELLED[lost.count] || fmt(lost.count)} recordings weren’t written` : `A ${what} wasn’t written`;
  const where = lost.app_name && lost.mode === "dictation" ? `, in ${lost.app_name}` : "";
  const detail = many
    ? `The sound of all of them is kept. The latest is from ${shortWhen(lost.created_at)}${where}.`
    : `Its sound is kept: ${lost.seconds ? `${fmtSeconds(lost.seconds)} ` : ""}from ${whenLong(lost.created_at).replace(/^(Today|Yesterday)/, (word) => word.toLowerCase())}${where}.`;
  const act = many
    ? '<button type="button" class="btn" data-action="home-lost">See them</button>'
    : `<span class="acts"><button type="button" class="btn" data-action="open-item" data-id="${lost.id}">Listen</button><button type="button" class="btn" data-action="home-retry" data-id="${lost.id}"${S.busy.has(lost.id) ? " disabled" : ""}>${S.busy.has(lost.id) ? "Writing it…" : "Try again"}</button></span>`;
  return `<div class="row"><span class="lost-dot" aria-hidden="true"></span><span class="step"><span>${esc(title)}</span><span class="s">${esc(detail)}</span></span>${act}</div>`;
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
  S.hist.stale = true;
  await Promise.all([loadStats(), loadRecall(), loadRecent()]);
  if (S.page === "home") updatePage();
}

function homeActs() {
  const service = S.service || {};
  const recording = service.state === "recording";
  if (recording && ["meeting", "note"].includes(service.mode)) return ""; // said in the big line, with its Stop
  const off = S.offline || recording || service.busy ? " disabled" : "";
  const keys = noteKeys();
  return `<button type="button" class="btn" data-action="mtg-start"${off}>${svg("people")}Record a meeting</button><span class="with-keys"><button type="button" class="btn" data-action="note-start"${off}>${svg("note")}New voice note</button>${keys ? `<span class="keys">${caps(keys, !mac())}</span>` : ""}</span>`;
}

const HOME_ASK = `<form class="askq" data-form="home-ask"><input class="field" name="question" data-input="ask-meetings" maxlength="500" placeholder="Ask your meetings a question" aria-label="Ask your meetings a question" autocomplete="off" spellcheck="true"><kbd class="k in" aria-hidden="true">/</kbd><button type="submit" class="btn">Ask</button></form>`;

// Asked on the Meetings page, which says who answers. Only a model on this computer is asked
// straight away: with a cloud one, that page says what would be sent, and waits for its button.
// What you promised is answered from your to-dos, with no model at all (ask_todos.py).
async function askFromHome() {
  if (!S.askMtg.question.trim()) return;
  S.askMtg = { ...S.askMtg, phase: "", result: null, error: "" };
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
  if (!data.latest) {
    return teach("From your meetings", `Record a meeting, and what was decided and who does what are listed here. Talkies also offers to record when a call starts.`);
  }
  if (!data.written) {
    const last = data.latest;
    return last.written
      ? ""
      : teach("From your meetings", `Write up ${esc(last.title)}, and its decisions and action items are listed here.`, `<button type="button" class="btn" ${meetingLink(last)}>Open the meeting</button>`);
  }
  const actions = data.actions || [];
  if (!actions.length) return "";
  // Yours, when a write-up says any are (meeting_recall.py puts those first); else what is open
  // for whoever. The rest are a click away. One ticked just now stays, to be unticked.
  const mine = actions.some((item) => item.whose === "you");
  const rows = actions
    .map((item, i) => (mine && item.whose !== "you" ? "" : todoItem({ ...item, text: item.say || item.text }, i, "home-tick")))
    .filter(Boolean)
    .slice(0, HOME_TODOS);
  const more = `<button type="button" class="link" data-page-link="todos">${data.open_actions > rows.length ? `Show all ${fmt(data.open_actions)}` : "Show all"}</button>`;
  return `<div class="sh"><h2>${mine ? "Still to do" : "Still open, whoever does it"}</h2>${more}</div><div class="memory"><ul class="grp">${rows.join("")}</ul></div>`;
}

// What the last meetings decided: nothing to do about it, so it comes last.
function homeDecided() {
  const rows = (S.recall?.decisions || [])
    .slice(0, 3)
    .map((item) => `<li class="mem"><button type="button" class="mem-b" ${meetingLink(item)}><span class="say">${esc(item.text)}</span><span class="app-n">${saidIn(item)}</span></button></li>`)
    .join("");
  return rows ? `<div class="sh"><h2>Decided lately</h2></div><div class="memory decided"><ul class="grp">${rows}</ul></div>` : "";
}

async function tickAction(box) {
  await tickTodo(S.recall?.actions[Number(box.dataset.index)], Boolean(box.checked));
}

let homeCopied = 0; // the dictation just copied from Home: its button says so for a moment
let copiedTimer = null;

const homeSaid = () => (S.recent || []).filter((item) => !["failed", "cancelled"].includes(item.status) && compact(item.text)).slice(0, HOME_SAID);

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
    return `<div class="sh"><h2>Last dictations</h2></div><div class="grp teach"><p>What you dictate is kept here, to copy or correct. Click into any text field, hold ${esc(talkKey())} and talk.</p></div>`;
  }
  const rows = said.map((item, i) => {
    const text = compact(item.text);
    const day = dayLabel(item.created_at);
    const when = day === "Today" ? timeLabel(item.created_at) : day === "Yesterday" ? `yesterday at ${timeLabel(item.created_at)}` : whenLong(item.created_at);
    const done = homeCopied === item.id;
    return `<li class="mem"><button type="button" class="mem-b" data-action="open-item" data-id="${item.id}"><span class="say">${esc(firstWords(text, 100))}</span><span class="app-n">${esc([appName(item), when].filter(Boolean).join(", "))}</span></button><button type="button" class="btn copy-b" data-action="home-copy" data-id="${item.id}" data-focus="home-copy-${i}" aria-label="${done ? "Copied" : `Copy: ${esc(text.slice(0, 80))}`}">${done ? `${svg("check")}Copied` : `Copy<kbd class="k">${i + 1}</kbd>`}</button></li>`;
  });
  return `<div class="sh"><h2>Last dictations</h2><span class="sh-links"><button type="button" class="link" data-page-link="day">Your day</button><button type="button" class="link" data-page-link="history">Show all</button></span></div><div class="memory said"><ul class="grp">${rows.join("")}</ul></div>`;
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
  else if (action === "home-next") await startNext(target);
  else if (action === "home-retry") await retryLost(Number(target.dataset.id));
  else if (action === "home-lost") openHistory("", "failed");
  else if (action === "home-year") return seeYear(Number(target.dataset.year), target.dataset.see === "1"), true;
  else return false;
  return true;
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
  return `<div class="grp todo fix"><div class="row"><span class="year-i" aria-hidden="true">${svg("chart")}</span><span class="step"><span>Your ${year} is ready</span><span class="s">Every day you talked, as one picture. It is made and kept on ${where()}.</span></span><span class="acts">${button("", "Not now", "")}${button("1", "See it", "")}</span></div></div>`;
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

async function loadRecall() {
  homeRead = Date.now();
  try {
    S.recall = await getJson("/api/home");
  } catch {
    S.recall = null;
  }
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
// and percent; an error with Retry when the download failed.
function modelStep(service, ok) {
  // A download of the model for meetings is shown under Settings, Meetings, not here.
  const download = service.model_download_for === "meetings" ? {} : service.model_download || {};
  const name = modelName(download.model || service.model_needed);
  const size = sizeLabel(download.total || service.model_size);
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
    detail = `${fmt(megabytes(download.done))}${total}, ${percent}%`;
    extra = `<span class="meter" role="progressbar" aria-label="Speech model download" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${percent}"><i style="width:${percent}%"></i></span>`;
  } else if (download.state === "loading") {
    detail = "Downloaded. Getting it ready…";
    extra = '<span class="meter" role="progressbar" aria-label="Speech model download" aria-valuemin="0" aria-valuemax="100" aria-valuenow="100"><i style="width:100%"></i></span>';
  } else if (download.state === "failed") {
    detail = `Couldn’t download it. ${String(download.error || "Something went wrong").replace(/\.$/, "")}.`;
    action = '<button type="button" class="btn pri" data-action="model-download">Retry</button>';
  } else {
    action = `<button type="button" class="btn pri" data-action="model-download"${S.modelAsked ? " disabled" : ""}>Download</button>`;
  }
  const tone = download.state === "failed" && !ok ? " err" : "";
  return `<div class="row model-step" data-region="model-step"><span class="tick${ok ? " done" : ""}" aria-label="${ok ? "Done" : "To do"}">${ok ? svg("check") : ""}</span><span class="step"><span>${better ? "Download the better speech model" : "Download the speech model"}</span><span class="s${tone}">${esc(detail)}</span>${extra}</span>${action}</div>`;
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
  S.modelAsked = true;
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
