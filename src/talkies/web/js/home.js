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
      <div class="sh"><h2>Add a word</h2></div>
      <form class="grp addform" data-form="dict">
        <label>When it hears<input class="field" name="phrase" maxlength="100" placeholder="cube control (optional)" autocomplete="off" spellcheck="false"></label>
        <label>Write<input class="field" name="replacement" maxlength="200" required placeholder="kubectl" autocomplete="off" spellcheck="false"></label>
        <button type="submit" class="btn pri">Add word</button>
      </form>
      <p class="form-state" data-region="dict-state" role="status"></p>
      <div class="sh"><h2>Your words</h2><span class="aside" data-region="dict-cap"></span></div>
      <div data-region="dict"></div>
      <p class="note">Talkies spells these your way. Fixing a dictation in History, or where you dictated it, suggests words to add here.${
        mac() ? " Coming from Wispr Flow? Run <code>talkies import-wispr</code> in Terminal to bring your dictionary over." : ""
      }</p>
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
  } else {
    nodes.page.innerHTML = "";
  }
  updatePage();
}

function updatePage() {
  const page = S.page;
  if (page === "home") nodes.page.innerHTML = homePage();
  else if (page === "insights") nodes.page.innerHTML = insightsPage();
  else if (page === "notes") nodes.page.innerHTML = notesPage();
  else if (page === "settings") nodes.page.innerHTML = settingsPage();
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

/* Home: is this worth it? */

function homePage() {
  const data = S.insights.get(S.homeDays);
  if (!data) return `<p class="empty">Loading…</p>`;
  if (!data.first_day) return firstRunPage();
  const week = S.homeDays === 7;
  const words = data.words;
  const daily = data.daily;
  const shown = week ? daily.slice(-14) : daily.slice(-30);
  const lead = week
    ? compareLead(words, sum(daily.slice(-14, -7).map((d) => d.words)), data.first_day)
    : `${fmt(data.dictations)} ${plural(data.dictations, "dictation")} since ${longDate(data.since)}.`;
  const legend = week
    ? `<span class="legend"><span><i style="background:var(--barThen)"></i>Last week</span><span><i style="background:var(--barNow)"></i>This week</span></span>`
    : "";
  return `
    <div class="head"><div><h2 class="big">${fmt(words)} ${plural(words, "word")} ${week ? "this week" : "this month"}</h2>
      <p class="lead">${esc(lead)}</p></div>${mac() ? "" : rangeTool(toolSpec())}</div>
    ${modelMissing() ? setupPanel() : ""}
    <div class="sh"><h2>Words per day</h2>${legend}</div>
    ${chart(shown, week ? 7 : 0)}
    <div class="sh"><h2>Recent</h2><button type="button" class="link" data-page-link="history">Show all</button></div>
    ${
      S.recent.length
        ? `<div class="grp">${S.recent.slice(0, 3).map((item) => histRow(item, { link: true })).join("")}</div>`
        : '<div class="grp"><p class="empty">Nothing yet.</p></div>'
    }
    ${modelMissing() ? "" : setupPanel()}`;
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

function firstRunPage() {
  const live = S.service?.state === "recording";
  const key = talkKey();
  const noteChord = noteKeys();
  const notes = noteChord ? caps(noteChord, !mac()) : "";
  const first = modelMissing() ? setupPanel() : "";
  return `
    <h2 class="big">Welcome to Talkies</h2>
    <p class="lead">Speech becomes text on ${where()}. No account, and nothing is uploaded.</p>
    ${first}
    <div class="sh"><h2>Try it</h2></div>
    <div class="grp try">
      <span class="keycap${live ? " lit" : ""}">${esc(key)}</span>
      <b>${live ? "Listening. Let go to paste." : `Hold ${esc(key)}, say something, then let go`}</b>
      <p>Click into any text field first. What you say is pasted at the cursor, and every dictation shows up here.</p>
      ${notes ? `<p>For a voice note that is kept and never pasted, press <span class="keys">${notes}</span>.</p>` : ""}
    </div>
    ${first ? "" : setupPanel()}`;
}

// The service has said its speech model isn't downloaded (an older service says nothing).
function modelMissing() {
  return S.service?.model_ready === false && !S.offline;
}

function setupPanel() {
  const service = S.service || {};
  const steps = [];
  // First: nothing is transcribed until the speech model is on this computer. A better default
  // (Parakeet v3 where v2 or Whisper stands in) is offered the same way; dictation works meanwhile.
  const fetching = ["downloading", "loading"].includes(service.model_download?.state);
  const modelDone = Boolean(service.model_ready) && !service.model_upgrade && !fetching;
  if (service.model_ready !== undefined && !S.offline) steps.push(["model", modelDone, null]);
  if (service.permissions) {
    const ok = Object.values(service.permissions).every(Boolean);
    steps.push(["Allow Accessibility and Input Monitoring", ok, "settings"]);
  }
  steps.push(["Choose a talk key", Boolean(S.hotkey?.binding || service.hold_key), "shortcuts"]);
  steps.push(["Try your first dictation", Boolean(S.count), null]);
  steps.push(["Add a word Talkies gets wrong", Boolean(S.settings?.replacements?.length), "dictionary"]);
  const done = steps.filter((step) => step[1]).length;
  if (done === steps.length) return "";
  return `<div class="sh"><h2>Finish setting up</h2><span class="aside">${done} of ${steps.length} done</span></div>
    <div class="grp todo">${steps
      .map(
        ([text, ok, page]) =>
          text === "model" ? modelStep(service, ok) : `<div class="row"><span class="tick${ok ? " done" : ""}" aria-label="${ok ? "Done" : "To do"}">${ok ? svg("check") : ""}</span><span>${esc(text)}</span>${
            !ok && page ? `<button type="button" class="link" data-page-link="${page}">${page === "settings" ? `Open ${pageLabel("settings")}` : page === "shortcuts" ? "Choose" : "Add one"}</button>` : "<span></span>"
          }</div>`,
      )
      .join("")}</div>`;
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
  return `<div class="row model-step" data-region="model-step"><span class="tick${ok ? " done" : ""}" aria-label="${ok ? "Done" : "To do"}">${ok ? svg("check") : ""}</span><span class="step"><span>${better ? "Download the better speech model" : "Download the speech model"}</span><span class="s${tone}" aria-live="polite">${esc(detail)}</span>${extra}</span>${action}</div>`;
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
  updatePage();
  try {
    const response = await sendJson("/api/model/download", "POST", body);
    S.service = { ...(S.service || {}), ...response };
    // Another download holds the line: one at a time.
    if (response.started === false && ["downloading", "loading"].includes(response.model_download?.state)) {
      showToast(`${modelName(response.model_download.model)} is downloading. Try again once it’s done`);
    }
  } catch (error) {
    showToast(error.message, "error");
  }
  S.modelAsked = false;
  await loadHealth();
  if (S.page === "home") updatePage();
}
