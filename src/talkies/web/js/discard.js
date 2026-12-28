"use strict";

/* Throwing away, as a mail program does it: what is discarded leaves History's list and lies under
   its filter "Discarded" until it is restored or deleted for good. One at a time (item.js), or as
   many as are chosen in the list. */

const DISCARDED = "status:cancelled";
S.wiping = null; // { ids, all }: those whose Delete permanently waits for its confirm

const isGone = (item) => item.status === "cancelled";

const belongsHere = (item) => isGone(item) === (S.hist.filter === DISCARDED);

// After an item's status changed: out of the list, with the next one chosen, or back into it. The
// list of Voice notes keeps it, folded under the rest (passOver()).
async function settleList(item) {
  for (const list of Object.values(S.lists)) if (list !== S.hist) list.stale = true;
  if (!S.hist.loaded) return;
  const at = S.hist.items.findIndex((one) => one.id === item.id);
  if (at < 0) {
    S.hist.stale = true;
    if (onList() && (notesOnly() ? item.mode === "note" : belongsHere(item))) await loadHistory();
    return;
  }
  if (belongsHere(item) || S.page !== "history") return;
  S.hist.items.splice(at, 1);
  if (S.sel !== item.id) return;
  S.reading = false; // narrow: back at the list, not at another one's page
  S.sel = (S.hist.items[at] || S.hist.items[at - 1])?.id ?? null;
}

/* ---------- several ---------- */

const chosenItems = () => S.hist.items.filter((item) => S.multi.has(item.id));

function bulkCommands(chosen) {
  const gone = chosen.filter(isGone).length;
  const all = gone === chosen.length;
  return [
    gone < chosen.length && { action: "bulk-discard", name: "Discard", key: "Backspace" },
    gone > 0 && { action: "bulk-restore", name: "Restore", key: all ? "r" : "" },
    { action: "bulk-wipe", name: all ? "Delete…" : "Delete permanently…", key: all ? "Backspace" : "" },
  ].filter(Boolean);
}

const bulkBar = (chosen) => `<div class="it-bar" role="group" aria-label="What to do with them">${bulkCommands(chosen).map(barButton).join("")}</div>`;

const bulkWipe = (ids) => (S.wiping && !S.wiping.all && S.wiping.ids.every((id) => ids.includes(id)) ? wipeCard() : "");

function wipeCard() {
  const many = S.wiping.ids.length;
  const what = many === 1 ? "it" : many === 2 ? "both" : `all ${fmt(many)}`;
  return `<div class="side-note" role="alertdialog" aria-label="Delete permanently"><p class="note"><b>Delete ${what} permanently?</b> Their words, recordings and notes are deleted from ${where()}. It can’t be undone.</p><div class="acts" style="margin:0"><button type="button" class="btn del" data-action="wipe-confirm" data-focus="wipe-confirm"${S.wiping.busy ? " disabled" : ""}>${S.wiping.busy ? "Deleting…" : `Delete ${many === 1 ? "it" : fmt(many)}`}</button><button type="button" class="btn" data-action="wipe-cancel"${S.wiping.busy ? " disabled" : ""}>Cancel</button></div></div>`;
}

// Above the list of what was discarded.
function discardedNote() {
  if (S.hist.filter !== DISCARDED || !S.hist.items.length) return "";
  if (S.wiping?.all) return wipeCard();
  return `<div class="gone-note"><p class="note">Out of your stats and of Ask. Kept until you delete them.</p><button type="button" class="btn" data-action="wipe-all" data-focus="wipe-all">Delete all…</button></div>`;
}

// At the end of the list: where the rest went.
function discardedEnd() {
  const count = S.hist.gone || 0;
  return count && S.hist.filter !== DISCARDED ? `<p class="gone-end"><button type="button" class="link" data-action="show-discarded">${S.hist.query ? `Also found among the discarded, ${fmt(count)}` : `Discarded, ${fmt(count)}`}</button></p>` : "";
}

const countOf = (items) => {
  const one = items.length === 1;
  const kinds = new Set(items.map((item) => item.mode));
  const name = kinds.size > 1 ? ["item", "items"] : { meeting: ["meeting", "meetings"], note: ["voice note", "voice notes"] }[[...kinds][0]] || ["dictation", "dictations"];
  return `${fmt(items.length)} ${one ? name[0] : name[1]}`;
};

async function putMany(places) {
  const { error } = await changeMany(places);
  // Several writes may have reached the service. Keep the step available to finish taking it
  // back, even if a later item was refused; repeating a status that reached it is harmless.
  if (error) throw new Error(error.message);
}

// Read only the saved status and published-copy warning, even if the item was removed. A
// missing response cannot establish whether the service finished writing.
async function historyState(id) {
  const state = await getJson(`/api/transcripts/${id}/state`, { within: 8000 });
  if (typeof state.exists !== "boolean" || (state.exists && typeof state.status !== "string")) throw new Error("History’s saved state is unavailable");
  return state;
}

async function checkedStatus(id, status) {
  try {
    const { item } = await sendJson(`/api/transcripts/${id}/status`, "POST", { status }, { within: 8000 });
    if (item?.id !== id || item.status !== status) throw new Error("The status response was incomplete");
    return { item };
  } catch (error) {
    try {
      const state = await historyState(id);
      if (state.exists && state.status === status) return {
        item: { ...knownItem(id), id, status, pages: state.pages },
        warning: error.body ? error : null,
      };
    } catch { /* Leave an uncertain result visible rather than repeat the write. */ }
    if (!error.body) throw new Error(`${error.message}. Talkies couldn’t confirm the change. Check History before trying again.`);
    throw error;
  }
}

// Keep track of each confirmed change. A later failure must still refresh what changed,
// offer its Undo and say which published pages continue to show the discarded words.
async function changeMany(places) {
  const pages = new Set();
  const changed = new Set();
  let error = null;
  try {
    for (const [id, status] of places) {
      const { item, warning } = await checkedStatus(id, status);
      changed.add(id);
      replaceEverywhere(item);
      if (item.pages) pages.add(item.pages.said);
      if (warning) { error = warning; break; }
    }
  } catch (problem) {
    error = problem;
  }
  if (error) for (const id of changed) S.multi.delete(id);
  else S.multi.clear();
  S.insights.clear();
  staleLists();
  loadStats();
  if (onList()) await loadHistory({ reset: true });
  return { changed, pages: [...pages], error };
}

// Those as they were, for the way back. If a later write failed, the step contains just the
// confirmed changes, so Undo never changes an item the bulk action did not reach.
async function statusOfMany(items, status) {
  if (!items.length) return;
  const was = new Map(items.map((item) => [item.id, item.status]));
  const now = new Map(items.map((item) => [item.id, status || revivedAs(item)]));
  const { changed, pages, error } = await changeMany(now);
  let said = "";
  if (changed.size) {
    const what = countOf(items.filter((item) => changed.has(item.id)));
    for (const id of now.keys()) if (!changed.has(id)) {
      was.delete(id);
      now.delete(id);
    }
    said = status ? [`Discarded ${what}. They are under Discarded until you delete them.`, ...pages].join(" ") : `Restored ${what}`;
    did({
      items: [...now.keys()],
      said,
      undone: status ? `Restored ${what}` : `Discarded ${what} again`,
      back: () => putMany(was),
      again: () => putMany(now),
    }, { quiet: Boolean(error) });
  }
  if (error) showToast([said, error.message].filter(Boolean).join(" "), "error", changed.size ? "undo" : "");
  if (onList()) updateHistory();
}

// One without words comes back as what it was: a recording to try again.
const revivedAs = (item) => (item.text?.trim() || !item.audio_path ? "saved" : "failed");

// Every one there is of a kind, not only those the list has loaded so far.
async function listAll(query, keep = () => true) {
  const all = [];
  let from = {};
  for (;;) {
    const page = await getJson(`/api/history?${new URLSearchParams({ limit: "200", ...query, ...from })}`);
    const items = page.items || [];
    all.push(...items.filter(keep));
    if (!page.has_more || !items.length || !keep(items.at(-1))) return all;
    from = { before_id: String(page.next_before_id), ...(page.next_before_at ? { before_at: page.next_before_at } : {}) };
  }
}

async function discardToday() {
  const today = isoDay(new Date());
  try {
    const items = await listAll({ mode: "dictation", discarded: "no" }, (item) => isoDay(new Date(item.created_at)) === today);
    if (items.length) await statusOfMany(items, "cancelled");
    else showToast("There’s no dictation from today in History");
  } catch (error) {
    showToast(error.message, "error");
  }
}

async function askWipeAll() {
  try {
    S.wiping = { ids: (await listAll({ status: "cancelled" })).map((item) => item.id), all: true };
  } catch (error) {
    showToast(error.message, "error");
  }
  updateHistory();
  nodes.page.querySelector('[data-action="wipe-confirm"]')?.focus();
}

async function wipe() {
  if (!S.wiping || S.wiping.busy) return;
  const { ids } = S.wiping;
  S.wiping.busy = true;
  updateHistory();
  let gone = 0;
  let removed = 0; // absent from History, but the lost reply cannot prove file cleanup
  const troubles = new Set();
  const finished = new Set();
  const pages = new Set(); // published, which still show some of them
  for (const id of ids) {
    let deleting = false;
    try {
      // Only what is discarded is deleted, by the service's own rule.
      if (S.hist.items.some((item) => item.id === id && !isGone(item))) {
        const { warning } = await checkedStatus(id, "cancelled");
        if (warning) throw warning;
      }
      deleting = true;
      const { left, message, pages: on } = await sendJson(`/api/transcripts/${id}/delete`, "POST", {}, { within: 8000 });
      gone += 1;
      finished.add(id);
      S.drafts.delete(id);
      if (left?.length) troubles.add(message);
      if (on) pages.add(on.said);
    } catch (error) {
      if (!deleting) {
        troubles.add(error.message);
        if (!error.body) break;
        continue;
      }
      try {
        const state = await historyState(id);
        if (state.pages) pages.add(state.pages.said);
        if (!state.exists) {
          removed += 1;
          finished.add(id);
          S.drafts.delete(id);
          if (error.body) troubles.add(error.message);
          continue;
        }
      } catch { /* An unavailable read does not imply the item was deleted. */ }
      if (!error.body) {
        troubles.add(`${error.message}. Talkies couldn’t confirm whether the item was deleted. Check History before trying again. The remaining items were left alone.`);
        break;
      }
      troubles.add(error.message);
    }
  }
  if (gone || removed) cannot(removed ? "They were removed from History, which can’t be undone" : "They were deleted permanently, which can’t be undone");
  Object.assign(S, { wiping: null, meetings: null, recent: null });
  staleLists();
  for (const id of finished) {
    forgetListeningPlace(id);
    forgetPin(id);
    S.multi.delete(id);
  }
  S.insights.clear();
  loadStats();
  await loadHistory({ reset: true });
  updateHistory();
  focusRow();
  const trouble = [...troubles].filter(Boolean).join(" ");
  const cleanup = removed ? "Talkies couldn’t confirm cleanup of the recording, notes or chat files because a delete response was lost. Check retained files and published copies." : "";
  const said = [gone ? `Deleted ${fmt(gone)} permanently${pages.size || trouble || removed ? "." : ""}` : "", removed ? `Removed ${fmt(removed)} from History.` : "", ...pages, cleanup, trouble].filter(Boolean).join(" ");
  showToast(said, trouble || removed ? "error" : "ok");
}

const DISCARDS = {
  "bulk-discard": () => statusOfMany(chosenItems().filter((item) => !isGone(item)), "cancelled"),
  "bulk-restore": () => statusOfMany(chosenItems().filter(isGone), ""),
  "bulk-wipe": () => {
    S.wiping = { ids: chosenItems().map((item) => item.id) };
    updateHistory();
    nodes.page.querySelector('[data-action="wipe-confirm"]')?.focus();
  },
  "show-discarded": () => setHistFilter(DISCARDED),
  "wipe-all": askWipeAll,
  "wipe-confirm": wipe,
  "wipe-cancel": () => {
    const back = S.wiping?.all ? "wipe-all" : "bulk-wipe";
    S.wiping = null;
    updateHistory();
    nodes.page.querySelector(`[data-action="${back}"]`)?.focus();
  },
};

async function discardAction(action) {
  if (!Object.hasOwn(DISCARDS, action)) return false;
  if (S.wiping?.busy) return true;
  await DISCARDS[action]();
  return true;
}
