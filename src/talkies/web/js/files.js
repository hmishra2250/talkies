"use strict";

/* Audio and video files: dropped anywhere on the window or chosen from History, sent to the
   service on this computer (files.py), and followed there until each is in History. And the
   other way: a transcript saved as a file. */

const FILE_POLL_MS = 1000;
const FILE_WORKING = ["receiving", "waiting", "reading", "transcribing", "saving", "voices"];
let filesTimer = null;
let dragDepth = 0; // dragenter and dragleave come for every element crossed

/* ---------- the list, at the top of History ---------- */

function fileProgress(job) {
  return ["receiving", "reading", "transcribing"].includes(job.state) && Number.isFinite(job.progress) ? Math.round(job.progress * 100) : null;
}

// "about 4 min left": measured by the service on this file (or the one before it).
function timeLeft(seconds) {
  if (seconds < 50) return "less than a minute left";
  const minutes = Math.max(1, Math.round(seconds / 60));
  return `about ${minutes < 60 ? `${minutes} min` : fmtMin(minutes)} left`;
}

function fileState(job) {
  const share = fileProgress(job);
  const done = share === null ? "" : ` · ${share}%`;
  const sound = job.seconds ? `${fmtSeconds(job.seconds)} of sound` : "";
  if (job.state === "receiving") return `Adding${done}`;
  if (job.state === "waiting") return "Waiting for the file before it";
  if (job.state === "reading") return `Reading its sound${done}`;
  if (job.state === "transcribing") {
    return `Transcribing ${sound}${job.eta === null ? done : ` · ${timeLeft(job.eta)}`}`;
  }
  if (job.state === "saving") return "Saving";
  if (job.state === "voices") return "In History. Telling the voices apart…";
  if (job.state === "done") return "In History";
  return job.error || "It couldn’t be transcribed";
}

function fileText(job) {
  const share = fileProgress(job);
  const bar = share === null ? "" : `<span class="meter" role="progressbar" aria-label="${esc(job.name)}" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${share}"><i style="width:${share}%"></i></span>`;
  return `<span class="say">${esc(job.name)}</span><span class="app-n">${esc(fileState(job))}${job.private && FILE_WORKING.includes(job.state) ? " · Private" : ""}</span>${bar}`;
}

function fileRow(job) {
  const buttons = [
    job.transcript_id ? `<button type="button" class="btn" data-action="file-open" data-file="${esc(job.id)}">Open</button>` : "",
    job.can_cancel ? `<button type="button" class="btn" data-action="file-cancel" data-file="${esc(job.id)}" aria-label="Cancel ${esc(job.name)}">Cancel</button>` : "",
    FILE_WORKING.includes(job.state) ? "" : `<button type="button" class="btn icon" data-action="file-cancel" data-file="${esc(job.id)}" aria-label="Dismiss ${esc(job.name)}" title="Dismiss">${svg("x")}</button>`,
  ].join("");
  return `<div class="row file${job.state === "failed" ? " failed" : ""}"><span data-region="file-${esc(job.id)}">${fileText(job)}</span><span class="acts">${buttons}</span></div>`;
}

function filesList() {
  return S.files.length ? `<div class="grp files" aria-label="Files being transcribed">${S.files.map(fileRow).join("")}</div><p class="note">Recordings on your phone? <button type="button" class="link" data-page-link="settings" data-setting="recording_folders">Bring them in by themselves</button></p>` : "";
}

// In the page only where its tools don't have it (toolSpec in frame.js).
function chooseFileButton() {
  if (toolSpec()?.button) return "";
  return '<button type="button" class="link" data-action="file-choose" title="Or drop audio or video on this window">Transcribe a file…</button>';
}

// Redrawn whole only when its rows or buttons change: progress moves every second, and the
// keyboard may be on Cancel.
const filesShown = new WeakMap();

function paintFiles() {
  if (S.page !== "history") return;
  const slot = region("files");
  if (!slot) return;
  const shape = JSON.stringify(S.files.map((job) => [job.id, job.state, job.transcript_id]));
  if (filesShown.get(slot) !== shape) {
    draw(slot, filesList());
    filesShown.set(slot, shape);
    return;
  }
  for (const job of S.files) {
    const text = region(`file-${job.id}`);
    if (text) text.innerHTML = fileText(job);
  }
}

/* ---------- following them ---------- */

async function loadFiles() {
  let response;
  try {
    response = await getJson("/api/files");
  } catch {
    return; // offline, or an answer missed: the next one tells
  }
  const before = new Map(S.files.map((job) => [job.id, job]));
  S.files = response.files || [];
  const arrived = S.files.filter((job) => job.transcript_id && before.has(job.id) && !before.get(job.id).transcript_id);
  paintFiles();
  for (const job of arrived) showToast(`${job.name} is in History`);
  if (arrived.length) await poll();
  watchFiles();
}

function watchFiles() {
  if (filesTimer || !S.files.some((job) => FILE_WORKING.includes(job.state))) return;
  filesTimer = window.setTimeout(async () => {
    filesTimer = null;
    if (document.hidden) watchFiles();
    else await loadFiles();
  }, FILE_POLL_MS);
}

/* ---------- adding ---------- */

async function addFiles(list) {
  const files = [...(list || [])];
  if (!files.length) return;
  if (S.page !== "history") go("history");
  for (const file of files) await addFile(file); // each is announced just before it is sent
}

async function addFile(file) {
  let job = null;
  S.addingFiles += 1;
  try {
    job = (await sendJson("/api/files", "POST", { name: file.name, bytes: file.size })).file;
    S.files = [...S.files.filter((other) => other.id !== job.id), job];
    paintFiles();
    watchFiles();
    await sendFile(`/api/files/${job.id}`, file);
  } catch (error) {
    // Once announced, its row says what happened (or it was cancelled, and there is none).
    if (!job) showToast(`${file.name}: ${error.message}`, "error");
  } finally {
    S.addingFiles -= 1;
  }
  await loadFiles();
}

async function cancelFile(id) {
  try {
    await sendJson("/api/files/cancel", "POST", { id });
    S.files = S.files.filter((job) => job.id !== id);
    paintFiles();
  } catch (error) {
    showToast(error.message, "error");
    await loadFiles();
  }
}

async function openFile(id) {
  const job = S.files.find((candidate) => candidate.id === id);
  if (!job?.transcript_id) return;
  await openItem(job.transcript_id);
  if (job.state === "done") await cancelFile(id);
}

/* A file dropped anywhere on the window. Without this the web view would open it as a page. */
function holdsFiles(event) {
  return Array.from(event.dataTransfer?.types || []).includes("Files");
}

function showDrop(on) {
  if (!on) dragDepth = 0;
  nodes.drop.hidden = !on;
}

function onDrag(event) {
  if (!holdsFiles(event)) return;
  event.preventDefault();
  const taken = S.page !== "live"; // the live panel is a small window over the call
  if (event.dataTransfer) event.dataTransfer.dropEffect = taken ? "copy" : "none";
  if (event.type === "dragenter") dragDepth += 1;
  if (event.type === "dragleave") dragDepth -= 1;
  if (event.type === "drop") {
    showDrop(false);
    if (taken) addFiles(event.dataTransfer.files);
  } else if (taken) {
    nodes.drop.hidden = dragDepth <= 0;
  }
}

function listenForFiles() {
  for (const type of ["dragenter", "dragover", "dragleave", "drop"]) document.addEventListener(type, onDrag);
  nodes.filePick.addEventListener("change", () => {
    const files = [...(nodes.filePick.files || [])];
    nodes.filePick.value = ""; // the same file can be chosen again
    addFiles(files);
  });
}

/* ---------- a transcript as a file ---------- */

// The words of a file added, and when: its row's date is that, not when it was recorded.
function fileNote(item) {
  const name = item.metadata?.file?.name;
  const dated = item.metadata?.inbox_sha256 || item.metadata?.file?.phone; // by when it was recorded
  return name ? `<p class="why">From the file ${esc(name)}.${dated ? "" : " The date is when it was added."}</p>` : "";
}

function saveFormats(item) {
  const timed = !shapeShown(item) && !item.text_only && item.metadata?.segments?.length;
  return [["txt", "Text"], ["md", "Markdown"], ...(timed ? [["srt", "Subtitles, SRT"], ["vtt", "Subtitles, WebVTT"]] : [])];
}

function saveAsMenu(item) {
  if (!["meeting", "note"].includes(item.mode) || !item.text) return "";
  return `<details class="more save"><summary class="btn">Save as…</summary><div class="menu-pop" role="menu">${saveFormats(item)
    .map(([format, label]) => `<button type="button" role="menuitem" data-action="save-as" data-format="${format}">${label}</button>`)
    .join("")}</div></details>`;
}

async function saveAs(item, format) {
  try {
    const file = await getJson(`/api/transcripts/${item.id}/export?format=${format}${shapeShown(item) ? `&shape=${shapeShown(item)}` : ""}`);
    saveText(file.name, file.text);
  } catch (error) {
    showToast(error.message, "error");
  }
}

// A picture drawn on the page, where the user says: nothing of it passes through the service.
function savePicture(name, canvas) {
  const shell = window.webkit?.messageHandlers?.talkiesSave;
  if (shell) {
    shell.postMessage({ name, text: "", png: canvas.toDataURL("image/png").split(",", 2)[1] });
    return;
  }
  canvas.toBlob((blob) => download(name, blob), "image/png");
}

// Talkies' own windows ask where with the system's dialog; a browser downloads it.
function saveText(name, text) {
  const shell = window.webkit?.messageHandlers?.talkiesSave;
  if (shell) {
    shell.postMessage({ name, text });
    return;
  }
  download(name, new Blob([text], { type: "text/plain;charset=utf-8" }));
}

function download(name, blob) {
  const link = document.createElement("a");
  link.href = URL.createObjectURL(blob);
  link.download = name;
  link.click();
  window.setTimeout(() => URL.revokeObjectURL(link.href), 60000);
}
