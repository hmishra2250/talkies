"use strict";

/* Settings, Updates: this build, a check when it is clicked, and what a newer release brings.
   Nothing here reaches GitHub by itself: the service does, for "check" and "download". */

// A package was upgraded while something was being recorded, transcribed or written up.
const UPDATE_WAITS = "It starts when you next open Talkies and nothing is being recorded, transcribed or written up";

const updateBusy = () => ["checking", "downloading", "installing"].includes(S.update?.state || S.service?.update?.state);

// From each health answer: fetch the rest when something changed, and only while it is shown.
function noteUpdate(update) {
  if (!update) return;
  if (update.shown_at && update.shown_at !== S.updateAsked) {
    S.updateAsked = update.shown_at;
    // Asked from the menu a moment ago (not in a window opened later): scroll to the answer.
    if (Math.abs(Date.now() / 1000 - update.shown_at) < 20) {
      S.updateScroll = Date.now() + 4000;
      openPane("general"); // where it is
    }
  }
  const sig = JSON.stringify(update);
  if (sig === S.updateSig) return;
  S.updateSig = sig;
  if (S.page === "settings" && S.update) loadUpdate();
}

async function loadUpdate() {
  try {
    S.update = (await getJson("/api/update")).update || null;
  } catch {
    S.update = null; /* an older service: no Updates group */
  }
  paintUpdates();
}

// Its group alone: a download's progress leaves the rest of Settings (and typing there) be.
function paintUpdates() {
  const shown = S.page === "settings" && region("updates");
  if (!shown) return;
  const scrolled = region("update-notes")?.scrollTop || 0;
  draw(shown, updateRows());
  if (scrolled && region("update-notes")) region("update-notes").scrollTop = scrolled;
  showUpdates();
}

function showUpdates() {
  if (Date.now() < S.updateScroll) region("updates")?.scrollIntoView?.({ block: "center" });
}

async function updateStep(step) {
  try {
    const response = await sendJson(`/api/update/${step}`, "POST", {});
    S.update = response.update || S.update;
    // A second check can end as the first did before the next health answer: read it anyway.
    S.updateSig = "";
    if (step === "copy") showToast(`Copied. Paste it in a terminal with ${mac() ? "⌘V" : "Ctrl+Shift+V"}.`);
  } catch (error) {
    showToast(error.message, "error");
  }
  paintUpdates();
}

function updatesGroup(switches) {
  return ["Updates", [`<div data-row="updates" data-region="updates">${updateRows()}</div>`, ...switchRows(switches, "updates")]];
}

function updateButton(step, label, tone = "", disabled = false) {
  return `<button type="button" class="btn${tone}" data-action="update" data-step="${step}"${disabled ? " disabled" : ""}>${label}</button>`;
}

function updateRows() {
  const update = S.update;
  if (!update) return "";
  const { state, release, waiting } = update;
  const row = (title, detail, action = "<span></span>", more = "", tone = "") =>
    `<div class="fr${more ? " tall" : ""}"><span><b>${title}</b>${detail ? `<span class="s${tone}" aria-live="polite">${detail}</span>` : ""}${more}</span>${action}</div>`;
  // What was found or downloaded before the upgrade no longer matters: it is in.
  if (waiting) return row(`Talkies ${esc(update.build)}`, `Talkies ${esc(waiting)} is installed. ${UPDATE_WAITS}`);
  const newer = ["available", "downloading", "ready", "installing"].includes(state) && release;
  const name = esc(release?.name || "");
  const answer = {
    idle: "Talkies asks GitHub which releases there are when you click, and never by itself unless you turn that on below",
    checking: "Asking GitHub…",
    current: `Up to date. The newest release is ${name}`,
    none: "There is no release yet",
    unknown: `The newest release is ${name}, the same version as this one, which doesn’t say which commit it was built from`,
    failed: esc(update.error),
  }[state] || `${name} is out`;
  const rows = [
    row(`Talkies ${esc(update.build)}`, answer, updateButton("check", state === "failed" ? "Try again" : newer ? "Check again" : "Check for updates", "", updateBusy()), "", state === "failed" ? " err" : ""),
  ];
  if (newer || state === "unknown") rows.push(...newerRows(update, row));
  return rows.join("");
}

function newerRows(update, row) {
  const { state, release, command, by_hand: byHand } = update;
  const size = sizeLabel(release.size);
  const page = updateButton("page", "Release page");
  const error = update.error ? `<span class="s err" role="alert">${esc(update.error)}.</span>` : "";
  const copyRow = (title, detail) =>
    row(title, detail, updateButton("copy", "Copy"), `<code class="cmd">${esc(command)}</code>${error}`);
  const packaged = update.kind === "app" || update.kind === "deb";
  let step;
  if (byHand) step = row("Download it from GitHub", esc(byHand), page);
  else if (state === "downloading") {
    const percent = Math.max(0, Math.min(100, Number(update.percent) || 0));
    step = row(
      `Downloading ${esc(release.name)}`,
      `${percent}%${size ? ` of ${size}` : ""}`,
      updateButton("cancel", "Cancel"),
      `<span class="meter" role="progressbar" aria-label="Update download" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${percent}"><i style="width:${percent}%"></i></span>`,
    );
  } else if (state === "installing") step = row("Installing", "Talkies quits, and opens again on the new version");
  else if (state === "ready" && update.kind === "app") {
    step = row("Downloaded and checked", "It matches the release’s checksum and is signed by the same developer as this Talkies. Installing quits Talkies and opens it again", updateButton("install", "Install and reopen", " pri"), error);
  } else if (state === "ready") step = copyRow("Downloaded and checked", "It matches the release’s checksum. Installing a package needs your password, so run this in a terminal, then open Talkies");
  else if (packaged && state === "available") {
    step = row("Download it", `${size ? `${size}, from` : "From"} GitHub. Talkies checks it before offering to install it`, updateButton("download", "Download", " pri"), error);
  } else if (command) step = copyRow("Update this install", "Run this in a terminal");
  else step = row("Update this install", "Follow the instructions on the release’s page", page);
  const link = step.includes(page) ? "" : page;
  const when = release.published ? dayLabel(release.published) : "";
  const notes = release.notes
    ? row(`What’s new in ${esc(release.name)}`, esc(when), link || "<span></span>", `<div class="summary update-notes" data-region="update-notes" tabindex="0" role="region" aria-label="Release notes">${markdown(release.notes)}</div>`)
    : link ? row(esc(release.name), esc(when), link) : "";
  return [step, notes];
}
