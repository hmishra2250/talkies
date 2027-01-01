"use strict";

/* A meeting's receipt (receipt.py): what Talkies has written down of where that call went, to hand to
   somebody who asks. It is shown whole first, then copied, saved as Markdown, and made a PDF on a Mac
   or printed elsewhere. */

const receiptSheet = document.querySelector("#receipt");
let receipt = null; // { id, view, busy, error, before }

const canReceipt = (item) => item?.mode === "meeting" && !["failed", "cancelled"].includes(item.status);

async function openReceipt(item) {
  if (!canReceipt(item) || receiptSheet.open) return;
  receipt = { id: item.id, view: null, busy: "", error: "", before: document.activeElement };
  drawReceipt();
  receiptSheet.showModal();
  receiptSheet.focus();
  await loadReceipt();
  receiptSheet.querySelector('[data-receipt="copy"]')?.focus();
}

function closeReceipt() {
  const before = receipt?.before;
  receipt = null;
  receiptSheet.close();
  receiptSheet.innerHTML = "";
  giveBack(before);
}

async function loadReceipt() {
  const mine = receipt;
  try {
    const view = await sendJson("/api/receipt", "POST", { id: mine.id });
    if (receipt === mine) mine.view = view;
  } catch (error) {
    mine.error = error.message;
  }
  if (receipt === mine) drawReceipt();
}

function drawReceipt() {
  const { view, busy, error } = receipt;
  const wrong = error ? `<p class="note err" role="alert">${esc(error)}</p>` : "";
  const button = (what, label, icon, main = "") => `<button type="button" class="btn${main}" data-receipt="${what}"${busy ? " disabled" : ""}>${svg(icon)}<span>${label}</span></button>`;
  // The service wrote the page out of plain words, each of them escaped (share.as_html).
  const body = view
    ? `<div class="sh-desk"><div class="sh-paper rc">${view.html}</div></div><div class="sh-foot">${wrong}<p class="note">It names no other meeting. Read it before you hand it on: the title is in it.</p><div class="acts">${button("copy", "Copy", "copy", " pri")}${button("save", "Save as Markdown", "save")}${view.pdf ? button("pdf", "Save as PDF", "save") : button("print", "Print…", "save")}</div></div>`
    : `<div class="sh-foot">${wrong || '<p class="note">Reading the record…</p>'}</div>`;
  receiptSheet.innerHTML = `<div class="sh-top"><h2 id="receipt-t">Receipt</h2><button type="button" class="icon-btn" data-receipt="close" aria-label="Close" title="Close (${mac() ? "esc" : "Esc"})">${svg("x")}</button></div>${body}`;
}

const RECEIPT_DOES = {
  close: closeReceipt,
  copy: () => giveReceipt("copy", () => showToast("Copied. Paste it into an email or a document.")),
  save: () => saveText(receipt.view.name, receipt.view.markdown),
  pdf: () => giveReceipt("pdf", (answer) => saveBytes(answer.name, answer.pdf, "application/pdf")),
  print: () => window.print(), // the sheet alone: @media print in app.css
};

async function giveReceipt(what, done) {
  const mine = receipt;
  if (!mine?.view || mine.busy) return;
  Object.assign(mine, { busy: what, error: "" });
  drawReceipt();
  try {
    done(await sendJson(`/api/receipt/${what}`, "POST", { id: mine.id, basis: mine.view.basis }));
    mine.busy = "";
  } catch (error) {
    Object.assign(mine, { busy: "", error: error.message });
    if (receipt === mine) await loadReceipt(); // the record may have another line by now
    mine.error = error.message;
  }
  if (receipt !== mine) return;
  drawReceipt();
  receiptSheet.querySelector(`[data-receipt="${what}"]`)?.focus();
}

receiptSheet.addEventListener("click", (event) => {
  if (event.target === receiptSheet) return closeReceipt(); // beside the sheet
  const on = event.target.closest?.("[data-receipt]");
  return on && !on.disabled ? RECEIPT_DOES[on.dataset.receipt]() : undefined;
});
receiptSheet.addEventListener("keydown", (event) => {
  event.stopPropagation(); // the page's own keys are for the page under the sheet
  if (event.key !== "Escape") return;
  event.preventDefault();
  closeReceipt();
});
