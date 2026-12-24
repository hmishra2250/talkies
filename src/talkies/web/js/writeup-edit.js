"use strict";

/* Notes put right where they stand, on a meeting's page. A line of the write-up is opened with a
   double click, or with E, and is then a field with that line's words: Return saves it, Escape leaves
   it as it was, an emptied one is taken out, and up and down go on to the next line. Leaving the
   field saves too, as it does a title. The service changes the line, and all that is read out of it
   (corrections.py); ⌘Z takes it back.

   What is half typed is in S.lineDrafts, by meeting, until it is saved or left with Escape. */

// { line, was, first, text, add, busy }: the line's number and its text as they were; the words the
// field began with and those in it now; ``add``: a new line under that one.
S.lineDrafts = new Map();
let lineShut = null; // { id, line }: the last one closed, where the keys go on from
let replaceAsked = null; // { id, template }: notes corrected by hand, about to be written up again
const rewrote = new Set(); // the meetings this window has had written up again

/* ---------- a line and its words ---------- */

// What stands before the words of a line and after them, as corrections.py splits it.
const LINE_MARK = /^(\s*(?:[-*+•]|\d+[.)])\s+(?:\[[ xX]?\]\s*)?|\s*#{1,6}\s+)(.*)$/;
const LINE_WHOLE = /^(\s*(?:\*\*|__))((?:(?!\*\*|__).)+?)(:?(?:\*\*|__)\s*:?\s*)$/;

// Its words without the signs that make some of them bold: the service puts those back.
function lineWords(raw) {
  const line = String(raw || "").trimEnd();
  const words = line.match(LINE_MARK)?.[2] ?? line.match(LINE_WHOLE)?.[2] ?? line.match(/^_(.+)_$/)?.[1] ?? line;
  return words.replace(/\*\*(.+?)\*\*/g, "$1");
}

const isHeadingLine = (raw) => /^\s*#{1,6}\s/.test(raw) || LINE_WHOLE.test(raw.trimEnd());
const canCorrect = (raw) => Boolean(raw?.trim()) && !/^\s*\|?[\s:|-]+\|?\s*$/.test(raw);
const summaryLines = (item) => String(item?.metadata?.summary || "").split("\n");

const lineDraft = (item) => S.lineDrafts.get(item?.id) || null;
const lineChanged = (draft) => (draft.add ? Boolean(draft.text.trim()) : draft.text !== draft.first);

// The draft's line in the write-up as it is now: written again or changed since, it may be gone.
function draftLine(item, draft) {
  const lines = summaryLines(item);
  const same = (raw) => lineWords(raw) === lineWords(draft.was);
  if (lines[draft.line] !== undefined && same(lines[draft.line])) return draft.line;
  const found = lines.flatMap((raw, at) => (raw.trim() && same(raw) ? [at] : []));
  return found.length === 1 ? found[0] : -1;
}

/* ---------- drawn (markdown, writeups.js) ---------- */

function lineField(item, draft, raw) {
  const kind = !draft.add && isHeadingLine(raw) ? " head" : "";
  const label = draft.add ? "New line" : "This line of the notes";
  const key = (name) => `<kbd aria-hidden="true">${mac() ? { save: "↩", under: "⌘↩", leave: "esc" }[name] : { save: "Enter", under: "Ctrl+Enter", leave: "Esc" }[name]}</kbd>`;
  return `<span class="we" data-id="${item.id}"><textarea class="we-t${kind}" rows="1" data-input="line-words" data-focus="line-words" aria-label="${label}" aria-describedby="we-says" maxlength="40000">${esc(draft.first)}</textarea><span class="we-keys" id="we-says"><button type="button" data-action="line-save"><span>Save</span>${key("save")}</button><button type="button" data-action="line-under"><span>New line below</span>${key("under")}</button><button type="button" data-action="line-leave"><span>Cancel</span>${key("leave")}</button></span></span>`;
}

// For each line, by its number: the field in place of its words, or under it for a new one.
function lineEditing(item) {
  const draft = lineDraft(item);
  const at = draft ? draftLine(item, draft) : -1;
  return (number, raw) => (number !== at ? {} : { [draft.add ? "under" : "instead"]: lineField(item, draft, raw) });
}

// What was being typed for a line that isn't there any more.
function lostLine(item) {
  const draft = lineDraft(item);
  if (!draft || draftLine(item, draft) >= 0) return "";
  if (!lineChanged(draft)) {
    S.lineDrafts.delete(item.id);
    return "";
  }
  return `<p class="why we-lost">The notes have changed since you typed “${esc(draft.text.trim())}”, and its line is gone. <button type="button" class="link" data-action="line-leave">Let it go</button></p>`;
}

// After the page is drawn: the words typed so far, and the field as high as they are.
function dressLine() {
  const draft = lineDraft(shownItem());
  const field = lineBox();
  if (!draft || !field) return;
  if (field.value === field.defaultValue && field.value !== draft.text) field.value = draft.text;
  sayLine(field, draft);
}

function sayLine(field, draft) {
  grow(field);
  const save = field.parentNode?.querySelector?.('[data-action="line-save"] span');
  if (save) save.textContent = draft.add || draft.text.trim() ? "Save" : "Take it out";
}

/* ---------- opening, saving and leaving it ---------- */

const lineBox = () => nodes.page.querySelector('[data-input="line-words"]');
const lineEl = (at) => region("mt-text")?.querySelector(`[data-at="${at}"]`);

// Whether the notes are what the page shows, or shows beside the transcript.
function notesShown(item) {
  if (S.page !== "meeting" || !item?.metadata?.summary || item.status === "failed" || S.editing) return false;
  const tab = meetingTab(item);
  return tab === "notes" || (tab === "words" && twoColumns(item));
}

function openLine(item, line, { add = false, caret = null } = {}) {
  const raw = summaryLines(item)[line];
  if (!canCorrect(raw)) return;
  if (S.writing.includes(item.id)) return void showToast("The notes are being written up. Correct them when that’s done");
  // Another line that couldn't be saved keeps its words: they are saved or let go first.
  const open = lineDraft(item);
  if (open && !open.busy && lineChanged(open)) {
    showToast("The line you typed before isn’t saved yet. Save it, or press Esc to let it go", "error");
    lineBox()?.focus();
    return;
  }
  const first = add ? "" : lineWords(raw);
  S.lineDrafts.set(item.id, { line, was: raw, first, text: first, add, busy: false });
  updateMeeting();
  const field = lineBox();
  if (!field) return;
  field.focus({ preventScroll: true });
  const at = caret ?? first.length;
  field.setSelectionRange?.(at, at);
  field.parentNode?.scrollIntoView?.({ block: "nearest" });
}

function shutLine(item, { focus = true } = {}) {
  const draft = lineDraft(item);
  if (!draft) return;
  S.lineDrafts.delete(item.id);
  lineShut = { id: item.id, line: draft.line };
  updateMeeting();
  if (focus) lineEl(draft.line)?.focus({ preventScroll: true });
}

// ``next``: what to do once it is saved, with the line's number and how many lines more there are.
async function saveLine(item, { next = null, focus = true } = {}) {
  const draft = lineDraft(item);
  if (!draft || draft.busy) return;
  if (!lineChanged(draft)) {
    shutLine(item, { focus: focus && !next });
    next?.(draft.line, 0);
    return;
  }
  draft.busy = true;
  const { line, was, text, add } = draft;
  let done;
  try {
    done = await sendJson("/api/notes/line", "POST", { id: item.id, line, was, text, ...(add ? { add } : {}) });
  } catch (error) {
    draft.busy = false; // the words stay in the field
    const other = lineDraft(item);
    if (other !== draft && !(other && lineChanged(other))) {
      S.lineDrafts.set(item.id, draft); // another line was opened meanwhile: back to this one
      updateMeeting();
    }
    showToast(error.message, "error");
    if (focus) lineBox()?.focus();
    return;
  }
  const more = lineDraft(item) === draft && draft.text !== text && done.line !== null; // typed on meanwhile
  const before = summaryLines(item).length;
  const at = done.line ?? line;
  if (more) Object.assign(draft, { line: at, was: `${was.match(LINE_MARK)?.[1] ?? ""}${text}`, first: text, add: false, busy: false });
  else if (lineDraft(item) === draft) S.lineDrafts.delete(item.id);
  lineShut = { id: item.id, line: at };
  const out = done.line === null;
  staleLists(); // and so are the lists with its to-dos and decisions
  // The step is there before the page is drawn: ⌘Z works at once.
  if (done.undo) {
    const [said, undone] = out ? [`Taken out: “${firstWords(lineWords(was), 48)}”`, "The line is back"] : add ? ["The line is added", "The line is out again"] : ["The line is corrected", "The line is as it was"];
    didText({ id: item.id, undo: done.undo }, said, undone, { quiet: !out });
  }
  await refreshWritten([item.id]);
  if (done.note_error) showToast(done.note_error, "error");
  const now = shownItem();
  if (more) {
    draft.was = summaryLines(now?.id === item.id ? now : knownItem(item.id))[draft.line] ?? draft.was;
    if (document.activeElement !== lineBox()) await saveLine(item, { focus: false });
    return;
  }
  if (now?.id !== item.id || lineDraft(now)) return;
  if (next) next(at, summaryLines(now).length - before);
  else if (focus) lineEl(at)?.focus({ preventScroll: true });
}

// The next line that can be opened, up or down.
function besideLine(item, line, step) {
  const lines = summaryLines(item);
  for (let at = line + step; at >= 0 && at < lines.length; at += step) if (canCorrect(lines[at])) return at;
  return -1;
}

// E: the line the keys are on, else the first one in sight.
function editLine() {
  const item = shownItem();
  if (!notesShown(item)) return false;
  const on = document.activeElement?.closest?.('[data-region="mt-text"] [data-at]');
  const heard = S.lineAt?.id === item.id ? S.proofs.get(item.id)?.lines[S.lineAt.n]?.line : undefined;
  const last = lineShut?.id === item.id ? lineShut.line : heard;
  let line = on ? Number(on.dataset.at) : last;
  if (line === undefined || !canCorrect(summaryLines(item)[line])) {
    const top = scrollerOf(region("mt-text"))?.getBoundingClientRect?.().top || 0;
    const all = [...(region("mt-text")?.querySelectorAll("[data-at]") || [])];
    const seen = all.find((one) => one.tagName !== "H4" && one.getBoundingClientRect().top >= top);
    line = seen ? Number(seen.dataset.at) : summaryLines(item).findIndex((raw) => canCorrect(raw) && !isHeadingLine(raw));
  }
  if (line >= 0) openLine(item, line);
  return true;
}

function lineAction(action) {
  const item = shownItem();
  if (action === "line-edit") {
    if (!editLine()) editMine();
  } else if (action === "line-save") saveLine(item);
  else if (action === "line-under") addUnder(item);
  else if (action === "line-leave") shutLine(item);
  else return false;
  return true;
}

function addUnder(item) {
  const draft = lineDraft(item);
  // Nothing typed in a new line yet: there is nothing to go below.
  if (!draft || (draft.add && !draft.text.trim())) return;
  saveLine(item, { next: (at) => openLine(shownItem(), at, { add: true }) });
}

function lineKey(event) {
  if (S.page !== "meeting" || event.defaultPrevented || event.isComposing) return;
  const item = shownItem();
  const on = event.target;
  const take = () => event.preventDefault();
  if (on.dataset?.input === "line-words") {
    const draft = lineDraft(item);
    if (!draft) return;
    if (event.key === "Enter" && !event.altKey && !event.shiftKey) {
      take();
      if (event.repeat) return;
      if (event.metaKey || event.ctrlKey) addUnder(item);
      else saveLine(item);
    } else if (event.key === "Escape") {
      take();
      shutLine(item);
    } else if ((event.key === "ArrowUp" || event.key === "ArrowDown") && !event.shiftKey && !event.metaKey && !event.altKey && !event.ctrlKey) {
      const step = event.key === "ArrowUp" ? -1 : 1;
      const oneRow = on.scrollHeight < 40;
      const edge = on.selectionStart === on.selectionEnd && on.selectionStart === (step < 0 ? 0 : on.value.length);
      if ((!oneRow && !edge) || draft.add) return;
      const caret = on.selectionStart;
      const beside = besideLine(item, draft.line, step);
      take();
      if (beside < 0) return;
      saveLine(item, { next: (_at, more) => {
        const now = shownItem();
        const line = step > 0 ? beside + more : beside;
        const words = lineWords(summaryLines(now)[line]);
        openLine(now, line, { caret: Math.min(words.length, oneRow ? caret : step < 0 ? words.length : 0) });
      } });
    }
    return;
  }
  if (typing(on) || event.metaKey || event.ctrlKey || event.altKey || event.shiftKey) return;
  if (event.key.toLowerCase() === "e" && !shareSheet.open) {
    if (editLine() || editMine()) take();
    return;
  }
  // On a line itself, as after it was saved: the arrows go from line to line, Return opens it.
  if (!on.matches?.('[data-region="mt-text"] [data-at]') || !notesShown(item)) return;
  if (event.key === "Enter") {
    take();
    openLine(item, Number(on.dataset.at));
  } else if (event.key === "ArrowUp" || event.key === "ArrowDown") {
    const next = besideLine(item, Number(on.dataset.at), event.key === "ArrowUp" ? -1 : 1);
    take();
    if (next < 0) return;
    lineShut = { id: item.id, line: next };
    lineEl(next)?.focus();
  }
}

// Where in the words the pointer was.
function caretIn(words, event) {
  const spot = document.caretPositionFromPoint?.(event.clientX, event.clientY);
  const range = spot ? null : document.caretRangeFromPoint?.(event.clientX, event.clientY);
  const node = spot?.offsetNode || range?.startContainer;
  const from = node?.nodeType === 3 ? words.indexOf(node.data.trimEnd()) : -1;
  return from < 0 ? null : Math.min(words.length, from + (spot ? spot.offset : range.startOffset));
}

function onLinePressed(event) {
  if (S.page !== "meeting" || event.target.closest?.("button, a, input, textarea, .proof")) return;
  const item = shownItem();
  if (!notesShown(item)) return;
  const own = event.target.closest?.(".ty-w"); // a line of theirs, in the write-up
  const line = event.target.closest?.('[data-region="mt-text"] [data-at]');
  if (!own && !line) return;
  event.preventDefault();
  const words = own ? own.querySelector(".ty-t")?.lastChild?.data || "" : lineWords(summaryLines(item)[Number(line.dataset.at)]);
  const caret = caretIn(words, event);
  window.getSelection?.()?.removeAllRanges?.();
  if (own) openMine(item, { words, caret });
  else openLine(item, Number(line.dataset.at), { caret });
}

// Left for another place on the page, what was typed is saved. For another app, it waits.
function onLineLeft(event) {
  if (event.target?.dataset?.input !== "line-words" || event.target.closest(".we")?.contains(event.relatedTarget)) return;
  window.setTimeout(() => {
    const item = shownItem();
    const draft = lineDraft(item);
    if (S.page !== "meeting" || !draft || draft.busy || heldFocus || !document.hasFocus() || document.activeElement === lineBox() || document.activeElement?.closest?.(".we")) return;
    if (draft.text.trim()) saveLine(item, { focus: false });
    else shutLine(item, { focus: false });
  });
}

function listenForLines() {
  document.addEventListener("keydown", lineKey, true); // before the page: Escape in a line is the line’s
  nodes.page.addEventListener("dblclick", onLinePressed);
  nodes.page.addEventListener("focusout", onLineLeft);
  // On another page a line nothing was typed in is closed. A half-typed one is there on coming back.
  window.addEventListener("hashchange", () => window.setTimeout(() => {
    const shown = S.page === "meeting" ? shownItem()?.id : undefined;
    for (const [id, draft] of [...S.lineDrafts]) if (id !== shown && !draft.busy && !lineChanged(draft)) S.lineDrafts.delete(id);
  }));
  nodes.page.addEventListener("input", (event) => {
    if (event.target.dataset?.input !== "line-words") return;
    const draft = lineDraft(shownItem());
    if (!draft) return;
    draft.text = event.target.value;
    sayLine(event.target, draft);
  });
}

/* ---------- written up again ---------- */

// Notes corrected by hand are replaced once that is agreed to. True while it is being asked.
function asksToReplace(item, target) {
  if (!item?.metadata?.corrected || target.dataset.with !== "local" || target.dataset.sure) return false;
  replaceAsked = { id: item.id, template: S.template };
  if (S.page === "meeting") showTab("notes");
  else updatePage();
  const card = nodes.page.querySelector('[data-focus="replace-notes"]');
  card?.scrollIntoView?.({ block: "center" });
  card?.focus();
  return true;
}

function replaceNotesCard(item) {
  if (replaceAsked?.id !== item.id || !item.metadata?.corrected) return "";
  return `<div class="we-ask" role="group" aria-label="Write up again?"><p><b>Write up again?</b> You have corrected these notes, and new ones replace them. ${mac() ? "⌘Z" : "Ctrl+Z"} brings yours back.</p><div class="acts"><button type="button" class="btn pri" data-action="write-up" data-with="local" data-sure="1" data-id="${item.id}" data-focus="replace-notes">Write up again</button><button type="button" class="btn" data-action="replace-keep">Keep mine</button></div></div>`;
}

function keepNotes() {
  replaceAsked = null;
  updatePage();
}

// They are there: what they replaced is one step back.
async function rewrittenNotes(ids) {
  for (const id of ids) {
    if (!rewrote.delete(id)) continue;
    const { undo } = await sendJson("/api/notes/rewritten", "POST", { id }).catch(() => ({}));
    if (undo) didText({ id, undo }, "Written up again", "The earlier notes are back");
  }
}

listenForLines();
