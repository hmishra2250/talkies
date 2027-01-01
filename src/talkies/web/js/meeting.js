"use strict";

/* One past meeting on a page of its own: its notes, what was said and what you wrote, with its
   player at the foot. "Meetings" stays lit; Back returns to where it was opened, as it was left.
   Everything drawn here goes through regions, so what a poll or an answer changes is all that is
   drawn again. The item shown is S.meeting.item; updateHistory() draws this page while it is open,
   as every action on an item calls it. */

const MEETING_TABS = [["notes", "Notes", "1"], ["words", "Transcript", "2"], ["mine", "My notes", "3"]];
const TWO_COLUMNS = 960; // points of page: the window's sidebar takes 222 more
const find = { query: "", hits: [], at: -1 };
let findTimer = null;
let titleAway = false; // scrolled out of view

/* ---------- which item an action is about ---------- */

// The meeting on its own page, or the item beside History's list.
function shownItem() {
  if (S.page === "meeting") return S.meeting?.item || null;
  return S.hist.items.find((candidate) => candidate.id === S.sel) || null;
}

const showsItem = () => onList() || S.page === "meeting";

function knownItem(id) {
  const lists = [S.meeting?.item ? [S.meeting.item] : [], ...everyList()];
  for (const list of lists) {
    const found = list.find((item) => item.id === id);
    if (found) return found;
  }
  return null;
}

/* ---------- coming and going ---------- */

// Where the reader is, to come back to: the page, how far it is scrolled, and the row pressed.
function placeNow(id) {
  return { page: S.page === "meeting" ? "meetings" : S.page, top: nodes.scroller.scrollTop, list: region("list")?.scrollTop || 0, id };
}

function openMeeting(item, at = null) {
  const from = S.page === "meeting" ? S.meeting.from : placeNow(item.id);
  const other = S.meeting?.id !== item.id;
  S.meeting = { id: item.id, item, from, tab: at ? tabOf(item, at) : "", allLanes: false, naming: null };
  if (other) forgetFind();
  if (S.hist.items.some((one) => one.id === item.id)) S.sel = S.anchor = item.id; // chosen in History too
  S.at = at && { ...at, id: item.id, fresh: true };
  Object.assign(S, { send: null, crm: null, titleEdit: null, newFolder: null, deleting: null });
  go(`meeting-${item.id}`);
}

// Where a line that was cited or searched for is to be read.
function tabOf(item, at) {
  if (at.kind !== "notes") return "words";
  const plain = (text) => compact(String(text || "").replace(/[*_#`]/g, "")); // quoted without its marks
  const has = (text) => plain(text).includes(plain(at.quote));
  return has(item.metadata?.notes) && !has(item.metadata?.summary) ? "mine" : "notes";
}

// The page's address was opened by itself (the window was loaded again): the meeting it names.
function meetingAt(id) {
  if (S.meeting?.id === id) return;
  S.meeting = { id, item: knownItem(id), from: { page: "meetings" }, tab: "", allLanes: false, naming: null };
  forgetFind();
}

function leaveMeeting() {
  const { item, from } = S.meeting;
  S.returning = from;
  go(from.page);
}

// Back on the page it was opened from: scrolled as it was, the row pressed under the focus.
function returnToPlace({ last = false } = {}) {
  const back = S.returning;
  if (!back || back.page !== S.page) {
    S.returning = null;
    return;
  }
  if (back.top) nodes.scroller.scrollTop = back.top;
  const list = region("list");
  if (list && back.list) list.scrollTop = back.list;
  if (back.id != null) nodes.page.querySelector(`[data-id="${back.id}"]`)?.focus({ preventScroll: true });
  if (last) S.returning = null;
}

async function loadMeeting() {
  const { id } = S.meeting;
  const [answer] = await Promise.all([getJson(`/api/transcripts/${id}`), loadNotesModel(), loadFolders(), loadDestinations()]);
  if (S.meeting?.id !== id) return;
  callOpened(id); // Read notes may leave Home. Unwritten or stale follow-up stays until put away.
  const { found } = knownItem(id) || {};
  replaceItem(found ? { ...answer.item, found } : answer.item); // a search's row stays as it was found
  loadWordTimes(S.meeting.item);
}

/* ---------- the page ---------- */

function twoColumns(item) {
  const about = item?.metadata || {};
  return nodes.scroller.clientWidth >= TWO_COLUMNS && Boolean(about.summary || String(about.notes || "").trim() || S.meeting?.tab === "mine");
}

const hasMine = (item) => Boolean(String(item.metadata?.notes || "").trim());

// The tab shown: the one chosen here, else the one last used, else what this meeting has.
function meetingTab(item) {
  if (S.meeting.tab) return S.meeting.tab;
  const wanted = item.metadata?.summary || S.writing.includes(item.id) ? keptChoice("meeting-tab", "notes") : "words";
  return wanted === "mine" && !hasMine(item) ? "notes" : wanted;
}

function showTab(tab, { focus = false } = {}) {
  const item = shownItem();
  if (!item) return;
  S.meeting.tab = tab;
  keepChoice("meeting-tab", tab);
  updateMeeting();
  if (!twoColumns(item)) region("mt-sheet").scrollTop = 0;
  if (focus) nodes.page.querySelector(`[data-action="mt-tab"][data-value="${tab}"]`)?.focus();
  else if (tab === "mine") mineBox()?.focus({ preventScroll: true }); // nothing in it yet: type
}

function mountMeeting() {
  titleAway = false;
  nodes.page.innerHTML = `<div class="mt" data-region="mt">
    <div class="mt-bar"><span data-region="mt-tabs"></span><span class="mt-find" data-region="mt-find"><label class="mt-q">${svg("search")}<input type="search" data-input="mt-find" placeholder="Find in this meeting" aria-label="Find in this meeting" autocomplete="off" spellcheck="false" value="${esc(find.query)}"><span data-region="mt-hits"></span></label></span><span class="mt-acts" data-region="mt-acts"></span></div>
    <div class="mt-sheet" data-region="mt-sheet">
      <div class="mt-left" data-region="mt-left"><header><div data-region="mt-title"></div><div data-region="mt-facts"></div></header><div data-region="mt-said"></div><div data-region="mt-text"></div><div class="mt-chat" data-region="mt-chat"></div></div>
      <section class="mt-words" data-region="mt-words" aria-label="Transcript"><div data-region="mt-names"></div><div data-region="mt-lanes"></div><div class="mt-lines lit-in" data-region="mt-lines"></div><div data-region="mt-foot"></div></section>
    </div>
    <div class="mt-foot"><button type="button" class="btn mt-back" data-action="listen-back" hidden></button><div data-region="mt-player"></div></div>
  </div>`;
}

function updateMeeting() {
  const item = shownItem();
  const page = region("mt");
  if (!page) return;
  if (!item) {
    paint("mt-title", S.meeting?.error ? `<p class="lead">${esc(S.meeting.error)}</p>` : '<p class="note">Loading…</p>');
    return;
  }
  const failed = item.status === "failed";
  const wide = twoColumns(item) && !failed && !S.editing;
  const tab = failed || S.editing ? "words" : meetingTab(item);
  const reading = document.activeElement?.matches?.(".at");
  page.dataset.wide = wide ? "1" : "";
  page.dataset.tab = tab;
  region("mt-words").hidden = !wide && tab !== "words";
  region("mt-find").hidden = failed || S.editing || !item.text;
  paint("mt-tabs", failed || S.editing ? "" : tabsHtml(item, tab, wide));
  paint("mt-acts", failed ? moreMenu(item) : S.editing ? "" : actsHtml(item, tab, wide));
  paint("mt-title", meetingHead(item));
  paint("mt-facts", meetingFacts(item) + partialHistoryNote(item));
  paint("mt-said", failed ? "" : meetingSaid(item));
  const left = wide && tab === "words" ? "notes" : tab;
  const chatting = chatFocus();
  S.chatTarget = null;
  paint("mt-text", failed ? failedMeeting(item) : left === "notes" ? notesTab(item) : left === "mine" ? mineTab(item) : "");
  dressLine();
  dressMine();
  const chat = left === "notes" && !failed && item.text && item.status !== "cancelled" ? chatPanel({ transcript_id: item.id }) : "";
  setHtml(region("mt-chat"), chat);
  if (!region("mt-words").hidden && !failed) wordsTab(item);
  paint("mt-player", listenPlayer(item));
  paintListening();
  paintHits();
  updateChat(chatting);
  if (item.metadata?.voices_status === "working") watchVoices(item.id);
  if (S.at?.id === item.id) showMoment(page, reading);
}

function tabsHtml(item, tab, wide) {
  const tabs = MEETING_TABS.filter(([key]) => key !== "words" || !wide);
  const on = wide && tab === "words" ? "notes" : tab;
  return `<span class="seg flat" role="tablist" aria-label="Show">${tabs
    .map(([key, label, press]) => `<button type="button" role="tab" data-action="mt-tab" data-value="${key}" data-focus="tab-${key}" aria-selected="${key === on}" title="${label} (${press})">${label}<kbd aria-hidden="true">${press}</kbd></button>`)
    .join("")}</span>`;
}

function actsHtml(item, tab, wide) {
  const busy = S.busy.has(item.id) ? " disabled" : "";
  const left = wide && tab === "words" ? "notes" : tab;
  const what = left === "notes" && item.metadata?.summary ? ["copy-notes", " notes"] : left === "mine" ? ["copy-mine", " my notes"] : ["copy", " transcript"];
  const none = left === "mine" && !hasMine(item) ? " disabled" : busy;
  // The field of My notes is open already.
  const edit = (left === "notes" && item.metadata?.summary) || (left === "mine" && hasMine(item) && !S.mine.has(item.id)) ? `<button type="button" class="btn" data-action="line-edit" data-focus="line-edit" title="${left === "mine" ? "Type in your notes" : "Correct a line. A double click on it does the same"}">${svg("pen")}<span>Edit</span><kbd aria-hidden="true">E</kbd></button>` : "";
  // One accent on a page: where nothing is written yet, it is on writing the notes.
  const quiet = left === "notes" && what[0] === "copy" && !S.writing.includes(item.id);
  const copy = item.text ? `<button type="button" class="btn${quiet ? "" : " pri"}" data-action="${what[0]}" data-focus="copy" aria-label="Copy${what[1]}"${none}>${svg("copy")}<span>Copy<span class="what">${what[1]}</span></span></button>` : "";
  const share = canShare(item) ? `<button type="button" class="btn" data-action="share-open" data-focus="share-open" aria-haspopup="dialog">${svg("share")}<span>Share</span><kbd aria-hidden="true">S</kbd></button>` : "";
  return `${edit}${copy}${share}${moreMenu(item)}`;
}

function moreMenu(item) {
  const about = item.metadata || {};
  const entry = (action, label, more = "") => `<button type="button" role="menuitem" data-action="${action}"${more}>${label}</button>`;
  const timed = !item.text_only && about.segments?.length;
  const formats = [["txt", "Text"], ["md", "Markdown"], ...(timed ? [["srt", "Subtitles, SRT"], ["vtt", "Subtitles, WebVTT"]] : [])];
  const groups = [
    [
      wantsNames(item, { all: true }) ? entry("mt-names", "Name the speakers…") : "",
      timed && item.audio_path && about.voices_status !== "working" ? entry("voices-again", "Tell the voices apart again") : "",
      item.text && item.status !== "failed" ? entry("edit", "Fix a word") : "",
      canPin(item) ? entry("pin-toggle", pinLabel(item)) : "",
      canCheckDetails(item) ? entry("check-details", "Check details…") : "",
      canReceipt(item) ? entry("receipt-open", "Receipt of what left…") : "",
      canRedact(item) ? entry("redact-open", "Remove sensitive words…") : "",
      item.text && !["failed", "cancelled"].includes(item.status) ? entry("mt-chat", "Chat about it") : "",
      canRead(item) && about.summary ? entry("read-out", "Read the notes aloud") : "",
      item.audio_path && item.status !== "failed" ? entry("compare-open", "Compare speech models…") : "",
    ],
    item.text ? formats.map(([format, label]) => entry("save-as", `Save as ${label}`, ` data-format="${format}"`)) : [],
    [
      item.status === "failed" ? "" : entry("private", about.private ? "Allow AI assistants" : "Make private", ` data-id="${item.id}" data-on="${about.private ? "1" : ""}" title="What is private is never handed to Claude, ChatGPT or other assistants"`),
      item.status === "cancelled" ? entry("restore", "Restore") + entry("delete-ask", "Delete permanently…", ' class="del"') : entry("discard", "Discard", ' class="del"') + entry("delete-ask", "Delete permanently…", ' class="del"'),
    ],
  ];
  const menu = groups.map((group) => group.filter(Boolean).join("")).filter(Boolean).join("<hr>");
  return `<details class="more"><summary class="btn icon" aria-label="More" title="More">${svg("more")}</summary><div class="menu-pop" role="menu">${menu}</div></details>`;
}

/* ---------- its title and its facts ---------- */

// Read the suggestion from the current notes. Editing, undo and redaction never
// leave a second copy of an unaccepted title behind.
function suggestedMeetingTitle(item) {
  const about = item.metadata || {};
  if (item.mode !== "meeting" || item.status === "cancelled" || item.status === "failed" ||
      about.title || about.calendar?.title || item.summary_stale || about.summary_partial ||
      about.summary_template !== "general" || S.writing.includes(item.id)) return "";
  const lines = String(about.summary || "").trim().split(/\r?\n/);
  const title = lines[0].match(/^# +(.+)$/)?.[1].trim();
  if (!title || title.length > 120 || !lines.slice(1).some((line) => line.trim())) return "";
  if (/[<>\[\]*`\u0000-\u001f\u202a-\u202e\u2066-\u2069]|https?:\/\//i.test(title)) return "";
  return /^(?:summary|meeting|meeting (?:summary|notes)|notes|title|key points|decisions|action items)\s*:?$/i.test(title) ? "" : title;
}

function meetingHead(item) {
  if (S.titleEdit?.id === item.id) {
    return `<form class="mt-rename" data-form="title"><input name="title" data-input="title-text" maxlength="120" value="${esc(S.titleEdit.text)}" aria-label="Title" placeholder="${esc(appName({ ...item, metadata: {} }))}" autocomplete="off" spellcheck="true"></form>`;
  }
  const title = suggestedMeetingTitle(item);
  const offer = title ? `<button type="button" class="link mt-suggestion" data-action="mt-use-title" data-id="${item.id}" data-value="${esc(title)}">Use “${esc(title)}” as title</button>` : "";
  return `<h2 class="mt-title"><button type="button" data-action="title-edit" title="Rename">${esc(appName(item))}</button>${meetingTime(item)}</h2>${offer}`;
}

// "Priya, Leo and 2 more"; "3 voices" while nobody has a name.
function whoWasThere(item) {
  const names = tookPart(item.metadata?.voices).replace(/^with /, "");
  const voices = Object.keys(item.metadata?.voices || {}).length;
  return names || (voices > 1 ? `${voices} voices` : "");
}

function meetingFacts(item) {
  const seconds = item.duration_seconds;
  const folder = item.folder || "";
  const facts = [
    item.meeting_stamp ? "" : esc(whenLong(item.created_at)),
    seconds ? (seconds >= 600 ? fmtMin(seconds / 60) : fmtSeconds(seconds)) : "",
    whoWasThere(item),
    `<label class="mt-folder" title="Folder">${folder ? esc(folder) : "Add to a folder"}${svg("down")}<select data-input="item-folder" aria-label="Folder">${folderOptions(item.folder_id ?? null)}</select></label>`,
    item.metadata?.private ? '<span title="Kept away from AI assistants">Private</span>' : "",
    item.status === "cancelled" ? "Discarded" : "",
    `<button type="button" class="mt-no" data-action="mt-number" data-focus="mt-number" aria-label="Copy its number, ${item.id}" title="Its number, which commands in a terminal ask for. Press to copy it">No. ${item.id}</button>`,
  ];
  return `<p class="mt-facts">${facts.filter(Boolean).map((fact) => `<span>${fact}</span>`).join("")}</p>${newFolderForm([item.id])}`;
}

// What there is to say or to answer about it, above whichever tab is shown.
function meetingSaid(item) {
  const discarded = item.status === "cancelled" ? `<p class="why">Discarded: it no longer counts in your stats, and Ask and AI assistants leave it out. Restore brings it back.</p>${deleteCard(item)}` : deleteCard(item);
  const send = S.send?.id === item.id ? sendPanel(item) : "";
  return `${discarded}${redactionNotice(item)}${fileNote(item)}${callParts(item)}${pagesShown(item)}${sendRecords(item)}${crmShown(item)}${send}`;
}

/* ---------- Notes ---------- */

// A line that is all bold is a heading: models write both.
const readable = (...drawn) => markdown(...drawn).replace(/<p( data-at="\d+" tabindex="-1")?><b>([^<]*)<\/b><\/p>/g, "<h4$1>$2</h4>");

// A to-do's box in the notes, the one To-dos and Home have. The proof of a line knows what its
// to-do is called there: a topic or a person over it can be part of that.
const noteTick = (item) => (at, words, done) => {
  const text = S.proofs.get(item.id)?.lines.find((one) => one.line === at && one.item)?.item || words.trim();
  return `<input type="checkbox" class="check" data-input="note-tick" data-id="${item.id}" data-text="${esc(text)}" data-focus="note-tick-${at}"${done ? " checked" : ""} aria-label="Done: ${esc(text.replaceAll("**", ""))}">`;
};

async function tickNote(box) {
  const { id, text } = box.dataset;
  const done = box.checked;
  if (!(await tickTodo({ meeting_id: Number(id), text, done: !done }, done))) box.checked = !done;
}

function notesTab(item) {
  const about = item.metadata || {};
  const kept = Boolean(about.private) || item.status === "cancelled";
  const canWrite = !kept || localNotes() || (nobodyAnswers() && item.status !== "cancelled");
  const writing = S.writing.includes(item.id);
  if (!about.summary) {
    return `<div class="mt-none"><p class="lead">${writing ? "Writing up the notes. They appear here when they are ready." : "Not written up yet."}</p>${canWrite && !writing ? writeUpRow(item.id, { privateOnly: kept }) : ""}</div>`;
  }
  const rewrite = S.notesModel && !(S.notesModel.cloud && (kept || S.settings?.switches?.never_send)) ? ` <button type="button" class="link" data-action="write-up" data-with="local" data-id="${item.id}"${writing ? " disabled" : ""}>Rewrite</button>` : "";
  const stale = item.summary_stale ? `<p class="why stale">${OUT_OF_DATE}.${rewrite}</p>` : "";
  const template = templateLabel(about.summary_template);
  const draw = (text, unit, group) => {
    // The title or its offer already appears above the notes. Blank just the heading
    // for display, keeping line numbers intact for evidence, edits and checkboxes.
    if (about.summary_template === "general" && !lineDraft(item) && !S.titleEdit) {
      const shown = suggestedMeetingTitle(item) || appName(item);
      text = text.replace(/^# +([^\n]+)/, (line, title) => {
        const redundant = about.title && /^(?:meeting (?:notes|summary)|meeting|notes|title)\s*:?$/i.test(title.trim());
        return title.trim() === shown || redundant ? "" : line;
      });
    }
    return readable(text, unit, group, noteTick(item), lineEditing(item));
  };
  return `${stale}${lostLine(item)}${proofSummary(item, draw, " read")}
    <p class="why mt-by">Written up by ${esc(about.summary_model || "a local model")}${template ? ` with the ${esc(template)} template` : ""}${about.corrected ? ", and corrected by you" : ""}.</p>${replaceNotesCard(item) || (canWrite ? writeUpRow(item.id, { privateOnly: kept }) : "")}`;
}

function failedMeeting(item) {
  const busy = S.busy.has(item.id);
  return `<p class="lead">${esc(recoveryTitle(item))}.</p>${recoveryGuidance(item)}
    <p class="why">${keptSound(item)}</p>${recoveryDetails(item)}
    ${item.text ? `<div class="sect">Partial transcript</div><div class="txt">${esc(item.text)}</div><p class="why">This transcript may be incomplete.</p>` : ""}${inputsEnded(item)}${audioMissing(item)}
    ${item.audio_path ? `<div class="acts"><button type="button" class="btn pri" data-action="retry"${busy ? " disabled" : ""}>${busy ? "Transcribing…" : "Try again"}</button></div>` : ""}`;
}

/* ---------- Transcript ---------- */

function channelNote(item) {
  const meta = item.metadata;
  if (item.mode !== "meeting" || meta?.channels !== "adaptive") return "";
  const count = meta.adaptive_chunks;
  const split = Number.isSafeInteger(count) && count > 0;
  const echo = meta.adaptive_echo === true;
  const what = split
    ? `Talkies transcribed the mic and call separately for ${fmt(count)} ${plural(count, "passage")}.`
    : "Talkies used mixed audio throughout.";
  return `<p class="why">${what}${echo ? " It detected echo and kept the rest of the call mixed." : ""}</p>`;
}

function wordsTab(item) {
  const segments = item.text_only ? [] : item.metadata?.segments || [];
  if (S.editing) {
    const busy = S.busy.has(item.id) ? " disabled" : "";
    paint("mt-names", "");
    paint("mt-lanes", "");
    paint("mt-foot", "");
    paint("mt-lines", `<textarea class="field mt-edit" data-input="draft" aria-label="Transcript text">${esc(draftOf(item) ?? item.text)}</textarea>
      <div class="acts"><button type="button" class="btn pri" data-action="edit-save"${busy}>Save</button><button type="button" class="btn" data-action="edit-cancel">Cancel</button><span class="note" style="margin:0">${mac() ? "⌘↩ saves, esc cancels" : "Ctrl+Enter saves, Esc cancels"}</span></div>`);
    drawn = null; // the transcript is drawn afresh after it
    region("mt-lines").shownHtml = null;
    return;
  }
  const telling = ["working", "failed"].includes(item.metadata?.voices_status) ? voicesNote(item) : "";
  paint("mt-names", `${draftNote(item)}${telling}${compareCard(item)}${learnedCard(item)}${whoAreThese(item)}`);
  paint("mt-lanes", `${chaptersCard(item)}${segments.length ? lanesHtml(item) : ""}`);
  drawLines(item, segments);
  const model = item.metadata?.model;
  const facts = [`${fmt(item.words)} ${plural(item.words, "word")}`, model ? esc(modelName(model)) : ""].filter(Boolean).join(" · ");
  const notice = item.metadata?.model_notice ? `<p class="why">${esc(item.metadata.model_notice)}.</p>` : "";
  paint("mt-foot", `${telling ? "" : segments.length ? voicesNote(item) : pausesNote(item)}${inputsEnded(item)}${audioMissing(item)}${projectNote(item)}${notice}${channelNote(item)}<p class="why">${facts}${item.audio_path && item.metadata?.segments?.length ? ". Click a word to play from it." : ""}</p>`);
}

/* One person speaking is one turn: their name, then what they said in paragraphs, each with its
   time. Uncertain passages stand alone for review, but for a word or two inside a sentence, which
   are marked in it. A long silence begins a paragraph; a pause
   in the recording begins a turn. */
function turnsOf(segments, voices) {
  const turns = [];
  const within = asidesOf(segments);
  segments.forEach((seg, index) => {
    const who = speakerLabel(seg, voices);
    const attribution = speakerAttribution(seg);
    let turn = turns[turns.length - 1];
    if (within.has(index)) {
      const para = turn.paras[turn.paras.length - 1];
      para.lines.push(index);
      para.asides = [...(para.asides || []), index];
      para.length += seg.text.length + 1;
      para.end = seg.end;
      return;
    }
    if (!turn || turn.who !== who || turn.source !== seg.speaker || attribution || turn.attribution || seg.after_pause) {
      turn = { who, source: seg.speaker, attribution, key: segmentVoice(seg), tint: seg.voice ? voiceTint(seg.voice) : seg.speaker || "", gap: seg.after_pause ? pauseGap(seg) : "", paras: [] };
      turns.push(turn);
    }
    const para = turn.paras[turn.paras.length - 1];
    if (para && seg.start - para.end <= 8 && para.length < 500) {
      para.lines.push(index);
      para.length += seg.text.length + 1;
      para.end = seg.end;
    } else turn.paras.push({ start: seg.start, end: seg.end, lines: [index], length: seg.text.length });
  });
  return turns;
}

// The transcript as drawn: kept, so that it is made again only when something in it changed.
let drawn = null;

function drawLines(item, segments) {
  const at = S.at?.id === item.id ? S.at : null;
  const { voices } = item.metadata || {};
  const same = drawn && drawn.box === region("mt-lines") && drawn.segments === segments && drawn.voices === voices && drawn.at === at && drawn.text === item.text && drawn.audio === item.audio_path && drawn.todo === S.lineTodo;
  if (!same) {
    const box = region("mt-lines");
    drawn = { box, segments, voices, at, text: item.text, audio: item.audio_path, todo: S.lineTodo, paras: [] };
    if (segments.length) {
      const turns = turnsOf(segments, voices);
      const cited = at?.kind === "said" ? (seg) => speakerLabel(seg, voices) === at.speaker && seg.start >= at.start && seg.end <= at.end : () => false;
      const html = turns.map((turn) => {
        const paras = turn.paras.map((para, i) => {
          const entry = { index: drawn.paras.length, lines: para.lines.map((n) => ({ n, text: segments[n].text, cited: cited(segments[n]), aside: para.asides?.includes(n) ? segments[n] : null })) };
          drawn.paras.push(entry);
          const time = clock(para.start);
          const description = turn.attribution === "overlap" ? "overlapping voices" : "unclear speaker";
          const when = item.audio_path ? `<button type="button" class="when" data-action="play-at" data-start="${para.start}" tabindex="${turn.attribution ? 0 : -1}" aria-label="Play ${turn.attribution ? `${description} ` : ""}from ${time}">${time}</button>` : `<span class="when">${time}</span>`;
          const check = turn.attribution ? `<span class="attribution-note">${turn.attribution === "overlap" ? "More than one voice was heard here." : "This voice could not be assigned clearly."}${canReviewPassage(item) ? ` <button type="button" class="link" data-action="meeting-review-open" data-lines="${para.lines.join(",")}" aria-label="Review ${description} at ${time}">Review passage</button>` : ""}</span>` : para.asides ? asidesNote(item, para.asides, segments, time) : "";
          return `${when}${i ? "" : `<b class="who">${esc(turn.who) || "Somebody"}</b>`}<p data-para="${entry.index}">${paraHtml(entry)}</p>${lineMore(entry.index, turn.who || "Somebody", time)}${check}${lineForm(entry.index)}`;
        });
        return `${turn.gap}<div class="turn ${turn.tint}" data-voice="${esc(turn.key)}">${paras.join("")}</div>`;
      });
      setHtml(box, html.join(""));
    } else setHtml(box, `<div class="txt" data-said="${item.id}">${at?.kind === "text" ? markQuote(item.text, at.quote) : esc(item.text) || '<span class="dim">No speech</span>'}</div>`);
    if (find.query) lookInMeeting(find.query, { stay: true });
  }
  if (drawn.only !== listening.only) {
    drawn.only = listening.only;
    for (const turn of region("mt-lines").querySelectorAll(".turn")) turn.classList.toggle("pale", Boolean(listening.only) && turn.dataset.voice !== listening.only);
  }
}

// Under a paragraph with words in it that nobody could be given: which, and to check them.
function asidesNote(item, asides, segments, time) {
  const words = asides.map((n) => `“${esc(segments[n].text)}”`).join(", ");
  return `<span class="attribution-note">Somebody else may have said ${words}.${canReviewPassage(item) ? ` <button type="button" class="link" data-action="meeting-review-open" data-lines="${asides.join(",")}" aria-label="Review the unclear words at ${time}">Review passage</button>` : ""}</span>`;
}

// A paragraph's lines, each in an element of its own; ``hits``: [from, to, index] in its text.
function paraHtml(para, hits = []) {
  let base = 0;
  return para.lines.map((line, i) => {
    let html = "";
    let from = 0;
    for (const [start, end, index] of hits) {
      const a = Math.max(0, start - base);
      const b = Math.min(line.text.length, end - base);
      if (a >= b) continue;
      html += `${esc(line.text.slice(from, a))}<mark class="hit" data-hit="${index}">${esc(line.text.slice(a, b))}</mark>`;
      from = b;
    }
    html += esc(line.text.slice(from));
    if (line.aside) html = asideHtml(line.aside, html);
    base += line.text.length + 1;
    // Two lines cited are one mark, the space between them in it.
    const next = para.lines[i + 1];
    const joined = line.cited && next?.cited;
    return `<span data-line="${line.n}">${line.cited ? `<mark class="at">${html}${joined ? " " : ""}</mark>` : html}</span>${next && !joined ? " " : ""}`;
  }).join("");
}

// Brings a line of the transcript into view.
function showLine(index) {
  const line = nodes.page.querySelector(`[data-line="${index}"]`);
  const view = scrollerOf(line);
  if (!view) return;
  glideTo(view, view.scrollTop + line.getBoundingClientRect().top - view.getBoundingClientRect().top - view.clientHeight * 0.3);
  listening.follow = true;
}

/* ---------- finding words in it ---------- */

function forgetFind() {
  window.clearTimeout(findTimer);
  findTimer = null;
  Object.assign(find, { query: "", hits: [], at: -1 });
}

function lookInMeeting(query, { stay = false } = {}) {
  const before = new Set(find.hits.map((hit) => hit.para));
  const words = query.trim();
  Object.assign(find, { query, hits: [], at: stay ? find.at : -1 });
  if (drawn) {
    const pattern = words && new RegExp(words.replace(/[.*+?^${}()|[\]\\]/g, "\\$&").replace(/['’]/g, "['’]").replace(/\s+/g, "\\s+"), "giu");
    if (pattern) {
      for (const para of drawn.paras) {
        const text = para.lines.map((line) => line.text).join(" ");
        for (const found of text.matchAll(pattern)) find.hits.push({ para: para.index, from: found.index, to: found.index + found[0].length });
      }
    }
    if (!drawn.paras.length) findInText(pattern);
  }
  const inPara = new Map();
  find.hits.forEach((hit, i) => {
    if (hit.para === undefined) return;
    if (!inPara.has(hit.para)) inPara.set(hit.para, []);
    inPara.get(hit.para).push([hit.from, hit.to, i]);
  });
  for (const index of new Set([...before, ...inPara.keys()])) {
    const para = drawn?.paras[index];
    const el = para && nodes.page.querySelector(`[data-para="${index}"]`);
    if (el) el.innerHTML = paraHtml(para, inPara.get(index));
  }
  if (find.hits.length) {
    if (find.at < 0) {
      // The first one from where the reader is, not from the top.
      const top = region("mt-words")?.getBoundingClientRect?.() ? scrollerOf(region("mt-lines"))?.getBoundingClientRect().top || 0 : 0;
      const next = [...nodes.page.querySelectorAll("mark.hit")].find((mark) => mark.getBoundingClientRect().bottom > top);
      find.at = next ? Number(next.dataset.hit) : 0;
      showHit();
    } else find.at = Math.min(find.at, find.hits.length - 1);
  } else find.at = -1;
  paintHits();
}

// A meeting corrected by hand is one text.
function findInText(pattern) {
  const box = nodes.page.querySelector("[data-said]");
  const item = shownItem();
  if (!box || !item) return;
  if (!pattern) {
    const at = S.at?.id === item.id ? S.at : null;
    box.innerHTML = at?.kind === "text" ? markQuote(item.text, at.quote) : esc(item.text);
    return;
  }
  let html = "";
  let from = 0;
  for (const found of String(item.text).matchAll(pattern)) {
    html += `${esc(item.text.slice(from, found.index))}<mark class="hit" data-hit="${find.hits.length}">${esc(found[0])}</mark>`;
    from = found.index + found[0].length;
    find.hits.push({});
  }
  box.innerHTML = html + esc(item.text.slice(from));
}

function showHit() {
  for (const mark of nodes.page.querySelectorAll("mark.hit.now")) mark.classList.remove("now");
  const marks = nodes.page.querySelectorAll(`mark.hit[data-hit="${find.at}"]`);
  for (const mark of marks) mark.classList.add("now");
  const view = scrollerOf(marks[0]);
  if (!view) return;
  const around = view.getBoundingClientRect();
  const rect = marks[0].getBoundingClientRect();
  Object.assign(listening, { follow: false, scrolled: performance.now() });
  if (rect.top < around.top + 40 || rect.bottom > around.bottom - 60) glideTo(view, view.scrollTop + rect.top - around.top - around.height * 0.35);
}

// A pending search belongs to the meeting where it was typed. Escape and moving on cancel it.
function findSoon(query) {
  window.clearTimeout(findTimer);
  const meeting = S.meeting;
  findTimer = window.setTimeout(() => {
    findTimer = null;
    if (S.page === "meeting" && S.meeting === meeting) lookInMeeting(query);
  }, 80); // not at every letter, in hours of words
}

function stepHit(by) {
  if (!find.hits.length) return;
  find.at = (find.at + by + find.hits.length) % find.hits.length;
  showHit();
  paintHits();
}

function paintHits() {
  const count = find.hits.length;
  paint("mt-hits", find.query.trim()
    ? `<span class="n" role="status">${count ? `${fmt(find.at + 1)} of ${fmt(count)}` : "None"}</span><button type="button" class="icon-btn" data-action="mt-hit" data-by="-1" aria-label="Previous" title="Previous (${mac() ? "⇧↩" : "Shift+Enter"})"${count ? "" : " disabled"}>${svg("up")}</button><button type="button" class="icon-btn" data-action="mt-hit" data-by="1" aria-label="Next" title="Next (${mac() ? "↩" : "Enter"})"${count ? "" : " disabled"}>${svg("down")}</button>`
    : `<kbd aria-hidden="true">/</kbd>`);
}

let beforeFind = null; // what had the keyboard, and has it again after

function openFind() {
  const item = shownItem();
  if (!item || S.editing) return;
  if (!twoColumns(item) && meetingTab(item) !== "words") showTab("words");
  const field = nodes.page.querySelector('[data-input="mt-find"]');
  if (document.activeElement !== field) beforeFind = document.activeElement;
  field?.focus();
  field?.select?.();
}

function closeFind() {
  window.clearTimeout(findTimer);
  findTimer = null;
  const field = nodes.page.querySelector('[data-input="mt-find"]');
  if (field) {
    field.value = "";
    if (document.activeElement === field) giveBack(beforeFind);
  }
  lookInMeeting("");
}

/* ---------- what is pressed ---------- */

// True when the action was one of this page's.
async function meetingAction(action, target, event) {
  if (action === "redact-open") openRedact(shownItem());
  else if (action === "receipt-open") await openReceipt(shownItem());
  else if (action === "redact-retry-chat") await retryRedactedChat(shownItem(), target);
  else if (action.startsWith("line-")) lineAction(action);
  else if (action === "replace-keep") keepNotes();
  else if (action === "mine-anyway") await saveMine(shownItem().id, { anyway: true });
  else if (action === "edit" || action === "compare-open") {
    if (meetingTab(shownItem()) !== "words") S.meeting.tab = "words"; // both are about the transcript
    if (action === "compare-open") return false;
    startEditing(shownItem());
    updateMeeting();
    nodes.page.querySelector('[data-input="draft"]')?.focus();
  } else if (action === "mt-use-title") {
    const item = shownItem();
    if (!item || Number(target.dataset.id) !== item.id || S.titleEdit) return true;
    const title = suggestedMeetingTitle(item);
    if (!title || title !== target.dataset.value || target.disabled) return true;
    target.disabled = true;
    try {
      await saveTitle(item.id, title);
    } finally {
      target.disabled = false;
    }
  } else if (action === "title-edit") {
    S.titleEdit = { id: shownItem().id, text: String(shownItem().metadata?.title || "") };
    updateMeeting();
    const field = nodes.page.querySelector('[data-input="title-text"]');
    field?.focus();
    field?.select?.();
  } else if (action.startsWith("lane")) laneAction(action, target, event);
  else if (action === "mt-tab") showTab(target.dataset.value);
  else if (action === "mt-hit") stepHit(Number(target.dataset.by));
  else if (action === "mt-number") await copyNumber(shownItem().id);
  else if (action === "copy-mine") await copyItem(shownItem(), "mine");
  else if (action === "mt-names") {
    S.meeting.naming = "all";
    showTab("words");
    nodes.page.querySelector('[data-region="mt-names"] input')?.focus();
  } else if (action === "mt-names-done") {
    if (S.meeting.naming !== "all") keepChoice("unnamed", [...new Set([...keptChoice("unnamed", []), S.meeting.id])].slice(-200));
    S.meeting.naming = "none";
    updateMeeting();
  } else if (action === "mt-chat") {
    region("mt-chat").dataset.asked = "1"; // says how to get an answer, where nobody can give one yet
    showTab("notes");
    region("mt-chat").scrollIntoView({ block: "center" });
    region("mt-chat").querySelector("input, textarea, a, button")?.focus({ preventScroll: true });
  } else if (action === "voice-hear") await hearVoice(target.dataset.voice);
  else return false;
  return true;
}

async function copyNumber(id) {
  try {
    await navigator.clipboard.writeText(String(id));
    showToast(`Copied ${id}, this meeting’s number`);
  } catch {
    showToast(`This meeting’s number is ${id}`);
  }
}

const typing = (el) => Boolean(el?.matches?.('input:not([type="checkbox"]):not([type="radio"]), textarea, select'));

/* The page's keys: space, the arrows, 1 to 3, / and Escape, wherever the focus is but in a field.
   A button reached with Tab keeps the space bar; one pressed with the mouse doesn't. */
function meetingKey(event) {
  if (S.page !== "meeting" || event.defaultPrevented) return;
  const item = shownItem();
  if (!item) return;
  const on = document.activeElement;
  const key = event.key;
  const done = () => event.preventDefault();
  if ((event.metaKey || event.ctrlKey) && !event.altKey && key.toLowerCase() === "f") {
    done();
    openFind();
    return;
  }
  if (on?.dataset?.input === "mt-find") {
    if (key === "Enter") {
      done();
      stepHit(event.shiftKey ? -1 : 1);
    } else if (key === "Escape") {
      done();
      closeFind();
    }
    return;
  }
  if (key === "Escape") {
    done();
    escapeMeeting(on);
    return;
  }
  if (key === "Enter" && on?.dataset?.input === "title-text") {
    done();
    on.blur(); // leaving the field saves it
    return;
  }
  if (typing(on) || event.metaKey || event.ctrlKey || event.altKey) return;
  if (key === " " && !event.shiftKey) {
    if (on?.matches?.("button, summary, a") && on.matches(":focus-visible") && !on.closest("[data-listen]")) return;
    if (!item.audio_path) return; // it scrolls, as on any page
    done();
    togglePlay(item);
  } else if (key === "ArrowLeft" || key === "ArrowRight") {
    if (!item.audio_path) return;
    done();
    seekTo(item, SEEK_KEYS[key]);
  } else if (key === "/") {
    done();
    openFind();
  } else {
    const tab = MEETING_TABS.find(([, , press]) => press === key);
    if (tab && !(twoColumns(item) && tab[0] === "words")) {
      done();
      showTab(tab[0]);
    }
  }
}

// Escape closes what is open, the topmost first; with nothing open it goes back.
function escapeMeeting(on) {
  if (closeMenu()) return;
  if (S.editing) {
    stopEditing(shownItem());
    updateMeeting();
  } else if (S.titleEdit) {
    S.titleEdit = null;
    updateMeeting();
    nodes.page.querySelector('[data-action="title-edit"]')?.focus();
  } else if (typing(on)) on.blur();
  else if (find.query) closeFind();
  else if (S.crm) closeCrm();
  else if (S.send) {
    S.send = null;
    updateMeeting();
  } else leaveMeeting();
}
document.addEventListener("keydown", meetingKey);

// Speed, Save as… and More, on every page that has one: whether one was open to be closed.
function closeMenu() {
  const open = nodes.page.querySelector("details.more[open]");
  open?.removeAttribute("open");
  open?.querySelector("summary")?.focus();
  return Boolean(open);
}

// Before the page's own keys: with a menu open, Escape closes that and nothing else.
function menuEscape(event) {
  if (event.key !== "Escape" || !nodes.page.contains(event.target) || !closeMenu()) return;
  event.preventDefault();
  event.stopPropagation();
}
document.addEventListener("keydown", menuEscape, true);

// A menu closes when something else is pressed, or one of its own choices was.
document.addEventListener("click", (event) => {
  for (const menu of nodes.page.querySelectorAll("details.more[open]")) {
    if (!menu.contains(event.target) || event.target.closest('[role="menuitem"]')) menu.removeAttribute("open");
  }
});

// The title is saved when the field is left, as a file's name is in the Finder.
nodes.page.addEventListener("focusout", (event) => {
  if (S.page !== "meeting" || event.target.dataset?.input !== "title-text" || !S.titleEdit || S.titleEdit.saving) return;
  const { id, text } = S.titleEdit;
  if (text.trim() !== String(shownItem()?.metadata?.title || "").trim()) {
    S.titleEdit.saving = true;
    saveTitle(id, text).then(() => document.activeElement === document.body && nodes.page.querySelector('[data-action="title-edit"]')?.focus());
  } else {
    S.titleEdit = null;
    window.setTimeout(updateMeeting);
  }
});

// Once its title has scrolled out of view, the toolbar says which meeting this is.
nodes.page.addEventListener("scroll", () => {
  if (S.page !== "meeting") return;
  const title = region("mt-title");
  const sheet = region("mt-sheet");
  if (!title?.getBoundingClientRect || !sheet) return;
  const away = title.getBoundingClientRect().bottom < sheet.getBoundingClientRect().top;
  if (away === titleAway) return;
  titleAway = away;
  renderHeader();
}, { capture: true, passive: true });

window.addEventListener("resize", () => {
  if (S.page === "meeting") updateMeeting();
});


// Chapter labels quote the transcript. They are suggestions and use the same seek controls.
function chaptersCard(item) {
  if (!item.chapters?.length || item.text_only) return "";
  const outcome = (entry, kind) => {
    const words = entry.text || entry.quote || "";
    const note = entry.source === "transcript" ? " · unconfirmed" : "";
    const at = typeof entry.at === "string" ? entry.at.split(":").reduce((total, part) => total * 60 + Number(part), 0) : NaN;
    const time = item.audio_path && Number.isFinite(at)
      ? ` <button type="button" class="link" data-action="play-at" data-start="${at}" aria-label="${esc("Play source at " + entry.at)}">${esc(entry.at)}</button>` : "";
    return `<li>${esc(kind)}${note}${time}: ${esc(entry.owner ? entry.owner + " — " : "")}${esc(words)}${entry.due ? ` · ${esc(entry.due)}` : ""}</li>`;
  };
  return `<details class="why"><summary>Chapters · ${item.chapters.length}</summary><p class="note">Suggested topics, titled with words from the transcript. Use Find in this meeting to locate a phrase.</p><ol>${item.chapters.map(chapter => {
    const label = `${chapter.time} · ${chapter.title}`;
    const jump = item.audio_path
      ? `<button type="button" class="link" data-action="play-at" data-start="${Number(chapter.start)}" aria-label="${esc("Play chapter " + label)}">${esc(label)}</button>`
      : esc(label);
    const outcomes = [...(chapter.decisions || []).map(entry => outcome(entry, "Decision")), ...(chapter.actions || []).map(entry => outcome(entry, "Action"))];
    return `<li>${jump}${outcomes.length ? `<ul>${outcomes.join("")}</ul>` : ""}</li>`;
  }).join("")}</ol></details>`;
}
