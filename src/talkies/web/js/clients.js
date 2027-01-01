"use strict";

/* Calls by client: the Meetings page's list by folder, with what is open in a folder and what was
   decided last above it (clients.py). ⌘K goes to one by its name. The folder chosen stays chosen
   while the window is open. */

S.mtgIn = { id: 0, items: null, older: null, page: null, all: false, error: "" };

const FOLDER_TODOS = 5; // before "Show all"

const meetingFolders = () => S.folders.filter((folder) => folder.meetings);
const folderShown = () => meetingFolders().find((folder) => folder.id === S.mtgIn.id) || null;

// Its meetings, and what they come to. ``append``: the older ones, under those shown.
async function loadMeetingsIn({ append = false } = {}) {
  if (S.mtgIn.id && !folderShown()) chooseMeetingsIn(0); // deleted since, or its last meeting taken out: all of them
  const { id, older } = S.mtgIn;
  if (!id) return;
  const after = append ? older : null;
  let found, page;
  try {
    [found, page] = await Promise.all([
      getJson(`/api/history?${new URLSearchParams({ mode: "meeting", limit: "30", folder: String(id), ...(after || {}) })}`),
      append ? S.mtgIn.page : getJson(`/api/meetings/folder?id=${id}`),
    ]);
  } catch (error) {
    if (!append && S.mtgIn.id === id) S.mtgIn.error = error.message; // asked for again: poll
    throw error;
  }
  if (S.mtgIn.id !== id) return;
  const { next_before_id: before, next_before_at: at } = found;
  Object.assign(S.mtgIn, {
    items: [...(append ? S.mtgIn.items || [] : []), ...(found.items || [])],
    older: found.has_more && before ? { before_id: String(before), ...(at ? { before_at: at } : {}) } : null,
    page,
    error: "",
  });
  loadProofs([...page.todos, ...page.decisions].map((item) => item.meeting_id));
}

// The answer on the page was about the folder before, or about all of them.
function chooseMeetingsIn(id) {
  if (id !== S.mtgIn.id) askAnew();
  S.mtgIn = { id, items: null, older: null, page: null, all: false, error: "" };
}

async function showMeetingsIn(id) {
  chooseMeetingsIn(id);
  updateMeetings();
  await loadMeetingsIn().catch((error) => showToast(error.message, "error"));
  if (S.page === "meetings") updateMeetings();
}

/* ---------- drawing ---------- */

// One stop for Tab; the arrows go along the row.
function clientRow(folders, now) {
  if (!folders.length) return "";
  const choice = (id, name, count) => `<button type="button" class="chip" data-action="mtg-in" data-id="${id}" data-focus="mtg-in-${id}" aria-pressed="${id === now}" tabindex="${id === now ? 0 : -1}">${esc(name)}${count ? `<span>${fmt(count)}<span class="sr-only"> ${plural(count, "meeting")}</span></span>` : ""}</button>`;
  return `<div class="mtg-in" role="group" aria-label="Meetings by folder. The arrow keys go along">${choice(0, "All", 0)}${folders.map((folder) => choice(folder.id, folder.name, folder.meetings)).join("")}</div>`;
}

function folderSums() {
  const { page, all } = S.mtgIn;
  if (!page) return "";
  const open = page.todos.filter((item) => !item.done).length;
  const rows = page.todos.slice(0, all ? undefined : FOLDER_TODOS).map((item, i) => todoItem(item, i, "folder-tick", item.say)).join("");
  const more = page.todos.length > FOLDER_TODOS ? `<button type="button" class="link" data-action="mtg-in-all" data-focus="mtg-in-all" aria-expanded="${all}">${all ? "Show fewer" : `Show all ${fmt(page.todos.length)}`}</button>` : open ? `<span class="aside">${fmt(open)} open</span>` : "";
  const parts = [
    rows && `<section><div class="sh"><h3>Still to do</h3>${more}</div><ul class="grp">${rows}</ul></section>`,
    page.decisions.length && `<section><div class="sh"><h3>Decided last</h3></div><ul class="grp">${page.decisions.map((item) => `<li class="mem">${memLine(item, item.text)}</li>`).join("")}</ul></section>`,
  ].filter(Boolean);
  return parts.length ? `<div class="memory mtg-sums${parts.length > 1 ? " cols-2" : ""}">${parts.join("")}</div>` : "";
}

const notLoaded = (why) => (why ? `Couldn’t load your meetings: ${esc(why)}` : "Loading…");

// Everything under "Past meetings".
function pastMeetings() {
  const chosen = folderShown();
  const items = (chosen ? S.mtgIn.items : S.meetings) || [];
  const row = clientRow(meetingFolders(), chosen?.id || 0);
  if (chosen && !S.mtgIn.items) return `${row}<p class="note">${notLoaded(S.mtgIn.error || S.mtgError)}</p>`;
  if (!items.length) return "";
  const listed = dayGroups(items, (item) => {
    const said = esc(item.status === "failed" ? recoveryTitle(item) : compact(item.text.slice(0, 400)) || "No speech");
    return `<button type="button" class="row" data-action="open-item" data-id="${item.id}"><span>${meetingWords(item, said)}</span>${item.meeting_stamp ? "" : `<span class="tm">${esc(timeLabel(item.created_at))}</span>`}</button>`;
  });
  const older = chosen ? S.mtgIn.older : S.olderMeetings;
  const button = older ? `<button type="button" class="btn older" data-action="${chosen ? "mtg-in-older" : "mtg-older"}">Show older</button>` : "";
  return `${row}${chosen ? folderSums() : ""}${listed}${button}`;
}

/* ---------- pressing ---------- */

Object.assign(PROOF_ACTIONS, {
  "mtg-in": (button) => showMeetingsIn(Number(button.dataset.id)),
  "mtg-in-all": () => {
    S.mtgIn.all = !S.mtgIn.all;
    updateMeetings();
  },
  "mtg-in-older": async () => {
    await loadMeetingsIn({ append: true }).catch((error) => showToast(error.message, "error"));
    updateMeetings();
  },
});

nodes.page.addEventListener("keydown", (event) => {
  const on = event.target.closest?.(".mtg-in .chip");
  if (!on || event.metaKey || event.ctrlKey || event.altKey) return;
  const all = [...nodes.page.querySelectorAll(".mtg-in .chip")];
  const at = all.indexOf(on);
  const next = all.at({ ArrowRight: (at + 1) % all.length, ArrowLeft: at - 1, Home: 0, End: -1 }[event.key]);
  if (!["ArrowRight", "ArrowLeft", "Home", "End"].includes(event.key)) return;
  event.preventDefault();
  for (const one of all) one.tabIndex = one === next ? 0 : -1;
  next.focus();
});

/* ---------- by name, in ⌘K ---------- */

async function goFolder(folder) {
  if (folder.meetings) {
    chooseMeetingsIn(folder.id);
    if (S.page === "meetings") await showMeetingsIn(folder.id);
    else go("meetings"); // which loads it
    return;
  }
  go("history");
  await sleep(0); // the page is shown once its address has changed
  await setHistFilter(`folder:${folder.id}`);
}

function folderPlaces() {
  const holds = ({ count = 0, meetings = 0 }) => (meetings ? `${fmt(meetings)} ${plural(meetings, "meeting")}` : count ? `${fmt(count)} in History` : "Empty");
  return S.folders.map((folder) => ({ id: `folder-go ${folder.id}`, icon: "folder", name: folder.name, detail: `Folder, ${holds(folder)}`, run: () => goFolder(folder) }));
}
