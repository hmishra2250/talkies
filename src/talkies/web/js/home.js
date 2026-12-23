"use strict";

/* ---------- pages ---------- */

function mountPage() {
  // Pages with inputs keep a fixed skeleton so typing never loses focus; the rest redraw whole.
  const split = S.page === "history";
  if (split) {
    nodes.scroller.dataset.fill = "1";
    nodes.page.dataset.layout = "split";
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
    nodes.page.innerHTML = `<div class="form"><div data-region="keys"></div><div data-region="talk-key"></div></div>`;
  } else if (S.page === "meetings") {
    mountMeetings();
    return;
  } else if (S.page === "live") {
    mountLive();
    return;
  } else if (S.page === "home") {
    mountHome();
  } else {
    nodes.page.innerHTML = "";
  }
  updatePage();
}

function updatePage() {
  const page = S.page;
  if (page === "home") updateHome();
  else if (page === "insights") nodes.page.innerHTML = insightsPage();
  else if (page === "notes") nodes.page.innerHTML = notesPage();
  else if (page === "settings") nodes.page.innerHTML = settingsPage();
  else if (page === "modes") nodes.page.innerHTML = modesPage();
  else if (page === "left") nodes.page.innerHTML = leftPage();
  else if (page === "history") updateHistory();
  else if (page === "dictionary") {
    updateDictionary();
    updateSnippets();
  }
  else if (page === "shortcuts") updateShortcuts();
  else if (page === "meetings") updateMeetings();
  else if (page === "live") updateLive();
}

function region(name) {
  return nodes.page.querySelector(`[data-region="${name}"]`);
}

// Regions drawn again only when what they show has changed, so a poll never takes the focus, a
// menu being used or a screen reader's place with it.
const painted = new WeakMap();

function paint(name, html) {
  const el = region(name);
  if (!el || painted.get(el) === html) return el;
  const active = document.activeElement;
  const had = Boolean(el.contains?.(active)) && active !== el;
  const { focus, action, id } = (had && active.dataset) || {};
  el.innerHTML = html;
  painted.set(el, html);
  if (had) {
    const same = focus ? `[data-focus="${focus}"]` : action ? `[data-action="${action}"]${id ? `[data-id="${id}"]` : ""}` : "";
    const next = (same && el.querySelector(same)) || el.querySelector("button, a[href], select, input, textarea") || region("step-title");
    next?.focus();
  }
  return el;
}

/* Home: start something, then what your meetings left you with, then what you said. A new
   Talkies shows its setup here instead (setup.js). */

function mountHome() {
  if (settingUp()) {
    mountSetup();
    return;
  }
  leaveSetup();
  nodes.page.innerHTML = `<div data-region="home-top"></div>
    <div data-region="home-fix"></div>
    <div class="grp starts"><span class="starts-b" data-region="home-acts"></span><span class="starts-q" data-region="home-ask"></span></div>
    <div data-region="home-memory"></div>
    <div data-region="home-recent"></div>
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
  paint("home-acts", homeActs());
  const ask = Boolean(S.recall?.latest);
  const before = region("home-ask")?.innerHTML;
  const field = paint("home-ask", ask ? HOME_ASK : "");
  if (ask && !before) {
    const input = field?.querySelector('[data-input="ask-meetings"]');
    if (input) input.value = S.askMtg.question;
  }
  paint("home-memory", homeMemory());
  paint("home-recent", homeRecent());
  paint("home-words", homeWords());
  paint("home-left", leftLine()); // what left this computer (ledger.js)
}

// The page's one big line is how to dictate, with the key itself in it.
function homeTop() {
  const talk = S.setup?.talk_key;
  if (talk && talk.on === false) {
    return mac()
      ? `<h2 class="big">Dictate from the menu bar</h2><p class="lead">The talk key is off. Turn it on under Keys in <button type="button" class="link" data-page-link="settings">${pageLabel("settings")}</button>.</p>`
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

// Only what stops Talkies working, each with its one way out.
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
  return rows.length ? `<div class="grp todo fix">${rows.join("")}</div>` : "";
}

function homeActs() {
  const service = S.service || {};
  const mode = service.state === "recording" ? service.mode : "";
  if (mode === "meeting" || mode === "note") {
    const stop = mode === "meeting" ? "mtg-stop" : "note-stop";
    const what = mode === "meeting" ? "Recording a meeting" : "Recording a voice note";
    return `<span class="now"><span class="live-dot"></span>${what}</span>${mode === "meeting" ? '<button type="button" class="btn" data-page-link="meetings">Open it</button>' : ""}<button type="button" class="btn pri" data-action="${stop}">Stop and save</button>`;
  }
  const off = S.offline || mode || service.busy ? " disabled" : "";
  const keys = noteKeys();
  return `<button type="button" class="btn" data-action="mtg-start"${off}>${svg("people")}Record a meeting</button><span class="with-keys"><button type="button" class="btn" data-action="note-start"${off}>${svg("note")}New voice note</button>${keys ? `<span class="keys">${caps(keys, !mac())}</span>` : ""}</span>`;
}

const HOME_ASK = `<form class="askq" data-form="home-ask"><input class="field" name="question" data-input="ask-meetings" maxlength="500" placeholder="Ask your meetings a question" aria-label="Ask your meetings a question" autocomplete="off" spellcheck="true"><button type="submit" class="btn">Ask</button></form>`;

// Asked on the Meetings page, which says who answers. Only a model on this computer is asked
// straight away: with a cloud one, that page says what would be sent, and waits for its button.
async function askFromHome() {
  if (!S.askMtg.question.trim()) return;
  S.askMtg = { ...S.askMtg, phase: "", result: null, error: "" };
  go("meetings");
  await loadNotesModel();
  if (S.notesModel && !S.notesModel.cloud) await askMeetings();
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

function homeMemory() {
  const data = S.recall;
  if (!data) return "";
  const day = (value) => dayLabel(value).replace(/^(Today|Yesterday)$/, (word) => word.toLowerCase());
  const from = (item) => `${esc(item.title)}, ${esc(day(item.created_at))}`;
  const teach = (title, text, action = "") => `<div class="sh"><h2>${title}</h2></div><div class="grp teach"><p>${text}</p>${action}</div>`;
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
  const decisions = data.decisions || [];
  if (!actions.length && !decisions.length) return "";
  const more = data.open_actions > actions.length ? `<span class="aside">${fmt(actions.length)} of ${fmt(data.open_actions)}</span>` : "";
  const todo = actions
    .map((item, i) => {
      const done = Boolean(item.done);
      return `<li class="mem${done ? " done" : ""}"><input type="checkbox" class="check" data-input="home-tick" data-index="${i}" data-focus="tick-${i}"${done ? " checked" : ""} aria-label="Done: ${esc(item.text)}"><button type="button" class="mem-b" ${meetingLink(item)}><span class="say">${esc(item.text)}</span><span class="app-n">${from(item)}</span></button></li>`;
    })
    .join("");
  const decided = decisions
    .map((item) => `<li class="mem"><button type="button" class="mem-b" ${meetingLink(item)}><span class="say">${esc(item.text)}</span><span class="app-n">${from(item)}</span></button></li>`)
    .join("");
  return `<div class="two memory"><div><div class="sh"><h2>Still to do</h2>${more}</div>${todo ? `<ul class="grp">${todo}</ul>` : '<div class="grp"><p class="empty">Nothing is left open from the last month’s meetings.</p></div>'}</div>
    <div><div class="sh"><h2>Decided</h2></div>${decided ? `<ul class="grp">${decided}</ul>` : '<div class="grp"><p class="empty">No decisions in the last month’s write-ups.</p></div>'}</div></div>`;
}

async function tickAction(box) {
  const item = S.recall?.actions[Number(box.dataset.index)];
  if (!item) return;
  const done = Boolean(box.checked);
  item.done = done;
  updatePage();
  try {
    const response = await sendJson("/api/home/action", "POST", { meeting_id: item.meeting_id, text: item.text, done });
    S.hist.stale = true; // the meeting's write-up changed with it
    if (response.note_error) showToast(response.note_error, "error");
  } catch (error) {
    item.done = !done;
    updatePage();
    showToast(error.message, "error");
  }
}

function homeRecent() {
  if (!S.recent) return "";
  if (!S.recent.length) {
    return `<div class="sh"><h2>Recent dictations</h2></div><div class="grp teach"><p>What you dictate is kept here, to copy or correct. Click into any text field, hold ${esc(talkKey())} and talk.</p></div>`;
  }
  return `<div class="sh"><h2>Recent dictations</h2><button type="button" class="link" data-page-link="history">Show all</button></div>
    <div class="grp">${S.recent.slice(0, 3).map((item) => histRow(item, { link: true })).join("")}</div>`;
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

// Words per day as bars: the week before in grey, this week in aqua; the peak is labelled, and
// every day's value is in the chart's label for screen readers, zeros included.
function chart(days, firstCurrent) {
  const values = days.map((d) => d.words);
  const top = Math.max(0, ...values);
  const peak = top ? values.indexOf(top) : -1;
  const month = days.length > 14;
  const label = `Words per day: ${days
    .map((d, i) => `${parseDay(d.date).toLocaleDateString(undefined, { day: "numeric", month: "long" })}: ${fmt(values[i])}`)
    .join(", ")}`;
  const bars = values
    .map(
      (v, i) =>
        `<i class="${i >= firstCurrent ? "wk" : ""}${i === peak ? " top" : ""}" data-v="${fmt(v)}" style="height:${
          v ? Math.max(2, (v / top) * 100) : 0
        }%" title="${esc(
          parseDay(days[i].date).toLocaleDateString(undefined, { weekday: "short", day: "numeric", month: "short" }),
        )}: ${fmt(v)} ${plural(v, "word")}"></i>`,
    )
    .join("");
  const labels = days
    .map((d, i) => {
      const date = parseDay(d.date);
      if (!month) return `<span>${esc(shortDay(d.date))}<b>${date.getDate()}</b></span>`;
      // A month reads like a calendar: every day's date, and the month's name where the
      // chart starts and where a new month begins; weekends a shade quieter.
      const monthName = i === 0 || date.getDate() === 1 ? date.toLocaleDateString(undefined, { month: "short" }) : "";
      const weekend = date.getDay() === 0 || date.getDay() === 6;
      return `<span class="${weekend ? "we" : ""}">${monthName ? esc(monthName) : "&nbsp;"}<b>${date.getDate()}</b></span>`;
    })
    .join("");
  return `<div class="grp chart${month ? " month" : ""}" style="--n:${days.length}" role="img" aria-label="${esc(label)}"><div class="bars" aria-hidden="true">${bars}</div><div class="days" aria-hidden="true">${labels}</div></div>`;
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
