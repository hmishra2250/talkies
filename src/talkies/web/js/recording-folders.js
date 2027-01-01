"use strict";

/* Settings, Recordings from your phone (recording_inbox.py): the folders they are brought in from.
   One is looked at first, which opens no file; then the user says once what its recordings are. */

S.inbox = { folders: null, typed: "", look: null, busy: false, error: "" };
const INBOX_RULES = [["private", "Conversations (keep private)"], ["mine", "My own thoughts (my assistants may read them)"]];
const INBOX_POLL_MS = 15000;
const INBOX_BUSY_MS = 2000;
let inboxTimer = null;

const recordingCount = (n) => `${fmt(n)} ${plural(n, "recording")}`;

function inboxWarning(folder) {
  return `Everything with sound that lands in ${esc(folder)} would come in, such as a podcast or a call somebody sent you. A folder for your recordings alone is safer`;
}

// What the last look at a folder came to, in a line.
function inboxState(one) {
  if (one.problem) return `${one.problem}. Talkies looks again every minute`;
  if (one.waits) return one.waits;
  const parts = [
    one.here ? `${recordingCount(one.here)} in it ${one.here === 1 ? "is" : "are"} in Talkies` : "",
    one.arriving ? `${recordingCount(one.arriving)} just arrived, and will come in shortly` : "",
    one.failed.length ? `${fmt(one.failed.length)} couldn’t be brought in` : "",
  ].filter(Boolean);
  if (one.running) return ["Bringing in what is new", ...parts].join(". ");
  if (!one.checked) return "Talkies is about to look in it";
  return `${parts.join(". ") || "No recordings in it yet"}. Last looked: ${whenLong(one.checked)}`;
}

function inboxFolderRows(one) {
  const choices = INBOX_RULES.map(([rule, label]) => `<option value="${rule}"${one.rule === rule ? " selected" : ""}>${esc(label)}</option>`).join("");
  const rows = [
    `<div class="fr calform" data-row="recordings-in ${esc(one.folder)}"><span><b>${esc(one.folder)}</b><span class="s${one.problem ? " warn" : ""}">${esc(inboxState(one))}</span>${one.holds_more ? `<span class="s">${inboxWarning(one.folder)}</span>` : ""}</span><span class="acts"><select class="pop" data-input="inbox-rule" data-folder="${esc(one.folder)}" aria-label="What the recordings in ${esc(one.folder)} are">${choices}</select><button type="button" class="btn" data-action="inbox-check" data-folder="${esc(one.folder)}" aria-label="Look in ${esc(one.folder)} now">Look now</button><button type="button" class="icon-btn" data-action="inbox-remove" data-folder="${esc(one.folder)}" aria-label="Stop bringing in from ${esc(one.folder)}" title="Stop">${svg("x")}</button></span></div>`,
  ];
  for (const item of one.came) {
    rows.push(`<div class="fr"><span><span class="s">Came in: ${esc(item.title)}</span></span><button type="button" class="link" data-action="inbox-open" data-id="${esc(item.id)}" aria-label="Open ${esc(item.title)}">Open</button></div>`);
  }
  for (const item of one.failed.slice(0, 5)) {
    rows.push(`<div class="fr"><span><span class="s err">${esc(item.name)}: ${esc(item.error)}</span></span></div>`);
  }
  if (one.failed.length > 5) rows.push(`<div class="fr"><span><span class="s">And ${fmt(one.failed.length - 5)} more</span></span></div>`);
  return rows;
}

// The question asked once of a folder, with what would come in if it is answered.
function inboxQuestion(look) {
  const more = look.count > look.names.length ? " and others" : "";
  const now = look.count ? `${recordingCount(look.count)} in it now: ${look.names.map(esc).join(", ")}${more}` : "No recordings in it yet";
  const buttons = INBOX_RULES.map(([rule, label], index) => `<button type="button" class="btn${index ? "" : " pri"}" data-action="inbox-choose" data-rule="${rule}">${esc(label)}</button>`).join("");
  return `<div class="fr calform" role="group" aria-label="What the recordings in ${esc(look.folder)} are"><span><b>What are the recordings in ${esc(look.folder)}?</b><span class="s">${now}. ${look.count ? "These come in, and later ones" : "Those that arrive come in"} within a few minutes of arriving. The files stay where they are</span>${look.holds_more ? `<span class="s warn">${inboxWarning(look.folder)}</span>` : ""}<span class="s">Conversations arrive as meetings that no assistant sees. Your own thoughts arrive as voice notes, which the assistants you’ve connected can read</span></span><span class="acts">${buttons}<button type="button" class="btn" data-action="inbox-cancel">Cancel</button></span></div>`;
}

function recordingFoldersGroup() {
  const box = S.inbox;
  if (!box.folders) return null; // an older service
  const by = mac() ? "iCloud Drive, AirDrop, Syncthing or a cable" : "Syncthing, a shared folder or a cable";
  const copy = mac() ? "In Finder, choose the folder and press ⌥⌘C to copy where it is" : "In Files, open the folder and press Ctrl+L to see where it is";
  const rows = [
    `<form class="fr calform" data-row="recording_folders" data-form="inbox-folder"><span><b>Bring in recordings from this folder</b><span class="s">${box.folders.length ? "Add another folder" : "Off until you choose one"}. Your phone’s recordings get there by ${by}. ${copy}</span>${box.error ? `<span class="s err" role="alert">${esc(box.error)}</span>` : ""}</span><span class="acts"><input class="field" name="folder" data-input="inbox-folder" maxlength="1000" value="${esc(box.typed)}" placeholder="~/Phone-recordings" aria-label="Folder your recordings arrive in" autocomplete="off" spellcheck="false"><button type="submit" class="btn"${box.busy ? " disabled" : ""}>${box.busy ? "Looking…" : "Look in it"}</button></span></form>`,
    ...(box.look ? [inboxQuestion(box.look)] : []),
    ...box.folders.flatMap(inboxFolderRows),
  ];
  return ["Recordings from your phone", rows, `Transcribed on ${where()}, when you aren’t dictating or recording. ${guideLink("recording-inbox.md", "Read how it works")}`, true];
}

function inboxTook(response) {
  S.inbox.folders = response.folders || null;
  if (S.page === "settings") updatePage();
  followInbox();
}

async function loadRecordingFolders() {
  try {
    inboxTook(await getJson("/api/recording-folders"));
  } catch {
    /* an older service, or an answer missed: what is shown stays */
  }
}

// While Settings shows them, what came in appears by itself.
function followInbox() {
  window.clearTimeout(inboxTimer);
  const folders = S.inbox.folders || [];
  if (S.page !== "settings" || !folders.length) return;
  const soon = folders.some((one) => one.running || (!one.checked && !one.waits));
  inboxTimer = window.setTimeout(() => (document.hidden ? followInbox() : loadRecordingFolders()), soon ? INBOX_BUSY_MS : INBOX_POLL_MS);
}

async function inboxAsk(body, then) {
  const box = S.inbox;
  if (box.busy) return;
  Object.assign(box, { busy: true, error: "" });
  updatePage();
  try {
    then(await sendJson("/api/recording-folders", "POST", body));
  } catch (error) {
    box.error = error.message;
  }
  box.busy = false;
  if (S.page === "settings") updatePage();
}

/* ``rule``: what its recordings are, or null to leave the folder alone from now on. What has come in
   stays either way. Undo never makes recordings readable by assistants, as with every setting of
   who gets your words. */
async function chooseInbox(folder, rule) {
  const was = S.inbox.folders.find((one) => one.folder === folder)?.rule || null;
  if (was === rule) return;
  await inboxAsk({ action: "choose", folder, rule }, (response) => {
    Object.assign(S.inbox, { look: null, typed: "" });
    const said = !rule ? `Nothing more comes in from ${folder}. What did stays` : was ? `What comes in from ${folder} next is ${rule === "mine" ? "a voice note your assistants may read" : "private"}` : `Recordings in ${folder} come in by themselves now`;
    if (rule === "mine" || was === "mine") {
      cannot(SENDING);
      showToast(said);
    } else {
      // ``back``: a folder on a disk unplugged since can be put back too.
      const sets = (to) => ({ action: "choose", folder, rule: to, ...(to ? { back: true } : {}) });
      didSend(said, rule ? `Nothing more comes in from ${folder}` : `Recordings in ${folder} come in again`, "/api/recording-folders", sets(was), sets(rule), inboxTook);
    }
    inboxTook(response);
  });
}

async function inboxAction(action, target) {
  const { folder } = target.dataset;
  if (action === "inbox-choose") await chooseInbox(S.inbox.look.folder, target.dataset.rule);
  else if (action === "inbox-remove") await chooseInbox(folder, null);
  else if (action === "inbox-open") await openItem(Number(target.dataset.id));
  else if (action === "inbox-check") {
    await inboxAsk({ action: "check", folder }, () => showToast(`Looking in ${folder}`));
    window.setTimeout(loadRecordingFolders, 1000);
  } else if (action === "inbox-cancel") {
    S.inbox.look = null;
    updatePage();
  }
}

async function lookInFolder(folder) {
  S.inbox.look = null;
  await inboxAsk({ action: "look", folder }, (response) => {
    if (response.rule) S.inbox.error = `Recordings in ${response.folder} come in already`;
    else S.inbox.look = response;
  });
}
