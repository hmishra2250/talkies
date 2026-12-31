"use strict";

/* ---------- boot (last, so every table above is initialised) ---------- */

/* A sheet that lies over the page has all the keys, also while nothing in it has the focus: none of
   the page's own may do something to what is behind it. Asked here, before any of them is told. */
const SHEETS = [shareSheet, clipSheet, checkSheet, meetingReviewSheet, redactSheet, answererSheet, callSheet, recordSheet, accessSheet];
function keyForSheet(event) {
  const over = SHEETS.find((sheet) => sheet.open);
  if (over && !over.contains(event.target)) event.stopPropagation(); // Escape still closes it: the browser does that
}

let beforeToast = null; // what had the keyboard before a message's button did
function closeToast() {
  const had = nodes.toast.contains(document.activeElement);
  nodes.toast.hidden = true;
  if (had) giveBack(beforeToast);
}

function boot() {
  window.addEventListener("keydown", keyForSheet, true);
  nodes.menuButton.innerHTML = svg("menu");
  nodes.menuButton.addEventListener("click", () => go("settings"));
  nodes.nav.addEventListener("click", (event) => {
    if (event.target.closest('[data-action="palette"]')) return void talkiesCommand("palette");
    const button = event.target.closest("[data-page]");
    if (button) go(button.dataset.page);
  });
  for (const bar of [nodes.tools, nodes.toolbarLeft]) {
    bar.addEventListener("click", onClick);
    bar.addEventListener("input", onInput);
    bar.addEventListener("change", onChange);
  }
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && root.dataset.side) showSide(false);
  });
  // A click beside the open menu only closes it.
  document.addEventListener("pointerdown", (event) => {
    if (root.dataset.side && !event.target.closest(".sidebar, [data-action='side']")) showSide(false, { back: false });
  });
  // Crossing the phone width changes History between the split and the list with its pages.
  phone?.addEventListener?.("change", () => {
    if (!onList()) return;
    if (!narrow()) S.reading = false;
    updateHistory();
    renderHeader();
  });
  nodes.page.addEventListener("click", onClick);
  nodes.page.addEventListener("input", onInput);
  nodes.page.addEventListener("keydown", onKey);
  nodes.page.addEventListener("change", onChange);
  nodes.page.addEventListener("paste", pasteWords);
  nodes.page.addEventListener("focusout", (event) => event.target === nodes.page && nodes.page.removeAttribute("tabindex"));
  nodes.banner.addEventListener("click", onClick);
  // These two lie over the page, and have links to a setting and to earlier meetings.
  for (const sheet of [answererSheet, callSheet]) sheet.addEventListener("click", onClick);
  nodes.toast.addEventListener("click", (event) => {
    const button = event.target.closest("button");
    if (!button) return;
    if (button.dataset?.action) {
      nodes.toast.hidden = true;
      takeBack(button.dataset.action).then(() => document.activeElement === document.body && focusPage());
    } else closeToast();
  });
  nodes.toast.addEventListener("focusin", (event) => {
    if (!nodes.toast.contains(event.relatedTarget)) beforeToast = event.relatedTarget;
  });
  // Escape, once nothing on the page had a use for it, is for the error that stays until it is read.
  window.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && !event.defaultPrevented && !nodes.toast.hidden && nodes.toast.dataset.tone === "error") closeToast();
  });
  listenForFiles();
  listenForItems();
  listenForKeys();
  listenForPassages();
  watchTyping();
  window.addEventListener("hashchange", () => {
    if (takeKey()) {
      // A new key: everything the old one was refused is asked for again. A refusal still
      // marks History loaded (showing it), so that is forgotten.
      forgetLoaded();
      route();
      refreshAll();
      return;
    }
    route();
  });
  nodes.player.addEventListener("timeupdate", paintProgress);
  nodes.player.addEventListener("ended", () => {
    S.playing = null;
    paintPlayer();
  });
  // System Settings can cover the window without hiding its web view.
  window.addEventListener("focus", () => {
    if (!document.hidden) refreshAccess();
  });
  document.addEventListener("visibilitychange", () => {
    if (!document.hidden) poll();
    else stopSoundCheck();
  });

  renderNav();
  route();
  refreshAll();
  window.setInterval(() => {
    if (!document.hidden) poll();
  }, POLL_MS);
  window.setInterval(() => {
    if (!document.hidden && S.page === "notes") paintNoteClock();
  }, 1000);
  // The speech model's progress bar moves every second, not every four.
  window.setInterval(() => {
    const state = S.service?.model_download?.state;
    if (!document.hidden && (state === "downloading" || state === "loading")) loadHealth();
  }, DOWNLOAD_POLL_MS);
  // As an update's does, and the answer to a check comes as soon as it is there.
  window.setInterval(() => {
    if (!document.hidden && S.page === "settings" && updateBusy()) loadHealth();
  }, DOWNLOAD_POLL_MS);
  // The Meeting page (and the live panel) follows the live transcript more closely than the
  // rest of the window.
  window.setInterval(async () => {
    if (document.hidden || (S.page !== "meetings" && S.page !== "live") || S.offline) return;
    await loadLive();
    if (S.page === "meetings" || S.page === "live") updatePage();
  }, LIVE_POLL_MS);
}

if (panelView) bootPanel();
else if (lookView) bootLook();
else boot();
