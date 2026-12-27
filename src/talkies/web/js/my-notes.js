"use strict";

/* My notes, after the meeting: read as they were typed, each line with what was being said, until one
   is clicked (or E), and then a field with the cursor there. Where nothing was typed it is a field at
   once. Saved as it is typed, as during the meeting (meetings.js); one ⌘Z takes back all that was
   typed since the field was opened. */

// By meeting: { text, saved, key, problem, busy, timer, first }. ``saved``: what the service has;
// ``first``: what the field was drawn with; ``key``: what puts back the notes from before it.
S.mine = new Map();
const MINE_PAUSE = 600; // after the last letter
const MINE_AGAIN = 4000; // Talkies didn't answer: it may be starting again

const mineBox = () => nodes.page.querySelector('[data-input="my-notes"]');
const notesOf = (item) => String(item?.metadata?.notes || "");
const mineWaits = () => [...S.mine.values()].some((mine) => mine.text !== mine.saved);

function mineDraft(item) {
  if (!S.mine.has(item.id)) S.mine.set(item.id, { redacted: item.metadata?.redacted, text: notesOf(item), saved: notesOf(item), first: notesOf(item), key: "", problem: "", busy: false, timer: 0 });
  return S.mine.get(item.id);
}

function mineTab(item) {
  // Nothing was typed in it, and the notes are others by now (⇧⌘Z, an assistant's): those are shown.
  const open = S.mine.get(item.id);
  if (open && !open.busy && !open.key && open.text === open.saved && notesOf(item) !== open.saved) {
    if (mineBox() && document.activeElement === mineBox()) open.text = open.saved = open.first = notesOf(item);
    else S.mine.delete(item.id);
  }
  if (!S.mine.has(item.id) && hasMine(item)) return `<div class="summary read mine">${typedNotes(item, (text, unit) => readable(text, unit, null, null, () => ({})))}</div>`;
  const mine = mineDraft(item);
  return `<div class="mn"><textarea class="mn-t" data-input="my-notes" data-focus="my-notes" aria-label="My notes" aria-describedby="mn-says" maxlength="${NOTES_MAX_CHARS}" placeholder="Type your notes here" spellcheck="true">${esc(mine.first)}</textarea><p class="why" id="mn-says" data-part="mine-said" role="status">${mineSays(mine)}</p></div>`;
}

function mineSays(mine) {
  if (mine.problem) return `<span class="err">Not saved: ${esc(mine.problem)}.</span> <button type="button" class="link" data-action="mine-anyway">Save it anyway</button>`;
  if (mine.away) return "Not saved yet: Talkies doesn’t answer. It is tried again.";
  return "Saved as you type.";
}

function sayMine(mine) {
  const says = nodes.page.querySelector('[data-part="mine-said"]');
  if (says && says.innerHTML !== mineSays(mine)) says.innerHTML = mineSays(mine);
}

function dressMine() {
  const box = mineBox();
  const mine = box && S.mine.get(shownItem()?.id);
  if (!mine) return;
  if (box.value === box.defaultValue && box.value !== mine.text) box.value = mine.text;
  grow(box);
}

/* ---------- opening it ---------- */

// ``words``: the line pressed, ``caret`` how far in it; without them, at the end.
function openMine(item, { words = "", caret = null, line = -1 } = {}) {
  mineDraft(item);
  S.meeting.tab = "mine";
  updateMeeting();
  const box = mineBox();
  if (!box) return;
  const lines = box.value.split("\n");
  const at = line >= 0 ? line : words ? lines.findIndex((one) => one.includes(words)) : -1;
  let spot = box.value.length;
  if (at >= 0) {
    const from = Math.max(0, words ? lines[at].indexOf(words) : 0);
    spot = lines.slice(0, at).reduce((sum, one) => sum + one.length + 1, 0) + (caret === null ? lines[at].length : Math.min(lines[at].length, from + caret));
  }
  box.focus({ preventScroll: true });
  box.setSelectionRange?.(spot, spot);
}

// E on that tab, and the button that says so.
function editMine() {
  const item = shownItem();
  if (S.page !== "meeting" || !item || item.status === "failed" || meetingTab(item) !== "mine") return false;
  openMine(item);
  return true;
}

function onMinePressed(event) {
  const line = event.target.closest?.(".mine [data-at]") || event.target.closest?.(".mine");
  if (S.page !== "meeting" || !line || event.target.closest("button, a") || String(window.getSelection?.() || "")) return;
  const at = line.dataset.at === undefined ? -1 : Number(line.dataset.at);
  // The words as they are drawn: without the list's own mark.
  const words = at < 0 ? "" : lineWords(notesOf(shownItem()).split("\n")[at]);
  openMine(shownItem(), { line: at, words, caret: at < 0 ? null : caretIn(words, event) });
}

/* ---------- saving it ---------- */

function typeMine(box) {
  const item = shownItem();
  if (!item) return;
  const mine = mineDraft(item);
  mine.text = box.value;
  grow(box);
  window.clearTimeout(mine.timer);
  mine.timer = window.setTimeout(() => saveMine(item.id), MINE_PAUSE);
}

async function saveMine(id, { anyway = false } = {}) {
  const mine = S.mine.get(id);
  if (!mine || (mine.problem && !anyway)) return;
  window.clearTimeout(mine.timer);
  if (mine.busy) return mine.busy;
  if (mine.text === mine.saved && !anyway) return;
  const { text } = mine;
  mine.busy = (async () => {
    try {
      const done = await sendJson("/api/notes/mine", "POST", { id, text, ...(anyway ? {} : { was: mine.saved }), since: mine.key, redacted: mine.redacted });
      Object.assign(mine, { key: done.undo, saved: text, problem: "", away: false });
      const item = knownItem(id);
      if (item) item.metadata = { ...item.metadata, notes: text };
      if (done.note_error) showToast(done.note_error, "error");
    } catch (error) {
      // Refused, it waits for the user. Unheard, as while Talkies starts again, it is tried again.
      if (error.body) mine.problem = error.message.replace(/\.$/, "");
      mine.away = !error.body;
    }
  })();
  await mine.busy;
  mine.busy = false;
  if (S.page === "meeting" && shownItem()?.id === id) {
    sayMine(mine);
    paint("mt-acts", actsHtml(shownItem(), "mine", region("mt")?.dataset.wide === "1"));
  }
  if (mine.away) mine.timer = window.setTimeout(() => closeMine(id), MINE_AGAIN);
  else if (mine.text !== mine.saved && !mine.problem) await saveMine(id); // typed meanwhile
}

// The field is left: all of it is saved, and it is read again. What couldn't be saved stays open.
async function closeMine(id) {
  await saveMine(id);
  const mine = S.mine.get(id);
  if (!mine || mine.text !== mine.saved || (mineBox() && document.activeElement === mineBox() && shownItem()?.id === id)) return;
  if (S.mine.get(id) !== mine) return; // closed meanwhile
  S.mine.delete(id);
  if (mine.key) didText({ id, undo: mine.key }, "Your notes are saved", "Your notes are as they were", { quiet: true });
  await refreshWritten([id]); // what each line stands beside in the write-up, and its time
}

nodes.page.addEventListener("click", onMinePressed);
nodes.page.addEventListener("input", (event) => event.target.dataset?.input === "my-notes" && typeMine(event.target));
nodes.page.addEventListener("focusout", (event) => {
  if (event.target?.dataset?.input !== "my-notes" || event.relatedTarget?.dataset?.action === "mine-anyway") return;
  const id = shownItem()?.id;
  window.setTimeout(() => {
    if (id === undefined || heldFocus || (document.activeElement === mineBox() && mineBox())) return;
    if (document.hasFocus()) closeMine(id);
    else saveMine(id); // another app: the cursor is still in it when the user comes back
  });
});
// Gone to another page by its key: the field went with the page, and nobody heard it being left.
window.addEventListener("hashchange", () => window.setTimeout(() => {
  const shown = S.page === "meeting" ? shownItem()?.id : undefined;
  for (const id of [...S.mine.keys()]) if (id !== shown) closeMine(id);
})); // once the new page is there: boot.js listens after this
