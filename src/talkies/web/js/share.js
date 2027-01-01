"use strict";

/* Notes to give to a person: a sheet that shows them on paper, just as the other will read them
   (share.py), before anything happens. What stands on the paper is given; what stands beside it is
   said to the user alone. A line can be left out, or said another way for this once, and a few words
   of the user's own go on top; the notes stay as they are. Then they are copied, put in a new message
   in the user's own mail program, or saved as a PDF. Slack, Notion and the like, once set up, go on
   to send.js. */

const shareSheet = document.querySelector("#share");
const SHARE_PARTS = [["notes", "Write-up"], ["mine", "My notes"], ["transcript", "Transcript"]];
const SHARE_KEYS = { c: "copy", e: "mail", p: "pdf" };
const MANY_PEOPLE = 10; // more than this many are not addressed unless asked
// top: what the user says above it; words: lines said another way, by id; saying: the one in a field.
let sharing = null; // { id, parts, out, name, to, view, busy, error, asked, top, words, saying }
const TWICE_MS = 220; // a second press within it is a double click
let pressedLine = 0;

const canShare = (item) => isLong(item) && Boolean(item.text) && !["failed", "cancelled"].includes(item.status);

function openShare(item) {
  if (!canShare(item) || shareSheet.open) return;
  sharing = { id: item.id, stale: Boolean(item.summary_stale), parts: item.metadata?.summary ? ["notes"] : [], out: new Set(), name: null, to: null, view: null, busy: "", error: "", asked: 0, line: "", top: "", words: {}, saying: "" };
  drawShare();
  shareSheet.showModal();
  shareSheet.focus(); // not Close: Return, pressed before the notes are there, would shut it
  return loadShare().then(() => (shareSheet.querySelector('[data-share="copy"]:not(:disabled)') || shareSheet.querySelector("[data-share-name]") || shareSheet.querySelector(".chip"))?.focus());
}

function closeShare() {
  sharing = null;
  shareSheet.close();
}

// The time of day is written as the user's own clock has it.
const HALF_DAYS = Boolean(new Intl.DateTimeFormat([], { hour: "numeric" }).resolvedOptions().hour12);
const shareAsks = () => ({ id: sharing.id, ...(HALF_DAYS ? { half_days: true } : {}), parts: sharing.parts, out: [...sharing.out], ...(sharing.name === null ? {} : { name: sharing.name }), ...(sharing.top.trim() ? { top: sharing.top } : {}), ...(Object.keys(sharing.words).length ? { words: sharing.words } : {}) });

async function loadShare() {
  const mine = sharing;
  const asked = ++mine.asked;
  let answer = null;
  let error = "";
  try {
    answer = await sendJson("/api/share", "POST", shareAsks());
  } catch (failed) {
    error = failed.message;
  }
  if (sharing !== mine || asked !== mine.asked) return; // closed, or changed again since
  mine.error = error;
  if (answer) {
    // What was left out are lines of what was shown: another write-up has other lines.
    if (mine.view && mine.view.basis !== answer.basis && (mine.out.size || Object.keys(mine.words).length)) {
      mine.out.clear();
      Object.assign(mine, { words: {}, saying: "" });
      mine.view = answer;
      return loadShare();
    }
    mine.view = answer;
    if (mine.name === null) mine.name = answer.name.value;
    if (mine.to === null) mine.to = answer.mail.to.length > 0 && answer.mail.to.length <= MANY_PEOPLE;
  }
  drawShare();
}

/* ---------- the paper ---------- */

function shareLine(part) {
  if (sharing.saying === part.id) return `<textarea class="we-t" rows="1" data-share-words data-focus="share-words" data-id="${esc(part.id)}" aria-label="This line, this time. Return keeps it, Escape leaves it as it was" maxlength="4000">${esc(part.words)}</textarea>`;
  const marked = part.marks.length && !part.out ? " marked" : "";
  return `<span class="sh-l${marked}${part.out ? " gone" : ""}" role="button" tabindex="${part.id === sharing.line ? 0 : -1}" data-share="line" data-id="${esc(part.id)}" aria-pressed="${part.out}" title="${part.out ? "Put back" : "Press to leave it out, press twice to reword it"}">${part.html}</span>`;
}

// Beside the paper: what the user should know of a line, and what to do about it.
function shareMarks(block) {
  const seen = new Set();
  return block.parts
    .filter((part) => (part.out || part.own || part.marks.length) && !seen.has(part.id) && seen.add(part.id))
    .map((part) => part.own && !part.out ? `<p>In your words <button type="button" class="link" data-share="as-it-was" data-id="${esc(part.id)}" data-focus="was-${esc(part.id)}">As it was</button></p>` : `<p>${part.out ? "Left out" : part.marks.map(esc).join("<br>")} <button type="button" class="link" data-share="line" data-id="${esc(part.id)}" data-focus="mark-${esc(part.id)}" aria-label="${part.out ? "Put back" : "Leave out"}: ${esc(plainText(part.html).slice(0, 80))}">${part.out ? "Put back" : "Leave out"}</button></p>`)
    .join("");
}

// Where the message begins: with a line of the user's own.
function topHtml(view) {
  const [to] = view.mail.to;
  const name = view.mail.to.length === 1 ? to.name.split(" ")[0] : "";
  return `<div class="sh-b sh-hi"><div><textarea data-share-top data-focus="share-top" rows="1" maxlength="2000" aria-label="Your own words on top" placeholder="${esc(name ? `Add a line on top: “Hi ${name}, here is what we said”` : "Add a line of your own on top")}" spellcheck="true">${esc(sharing.top)}</textarea></div><div class="sh-m"></div></div>`;
}

function sharePaper(view) {
  const lines = [];
  let number = 0;
  const all = view.blocks;
  if (!sharing.line || !all.some((block) => block.parts.some((part) => part.id === sharing.line))) sharing.line = all.find((block) => block.kind !== "head")?.parts[0]?.id || "";
  all.forEach((block, at) => {
    number = block.kind === "step" ? (all[at - 1]?.kind === "step" ? number + 1 : 1) : 0;
    const join = block.kind === "row" ? '<span class="sh-gap">·</span>' : " ";
    const words = block.parts.filter((part) => block.kind !== "row" || part.html).map(block.kind === "head" ? (part) => `<span class="${part.out ? "gone" : ""}">${part.html}</span>` : shareLine).join(join);
    const sign = block.kind === "item" ? "•" : block.kind === "step" ? `${number}.` : "";
    const who = block.who ? `<b>${esc(block.who)}:</b> ` : "";
    const tag = block.kind === "head" ? "h4" : "p";
    lines.push(`<div class="sh-b ${block.kind}${block.kind === "row" && !block.depth ? " first" : ""}"><${tag}${block.depth && sign ? ` style="margin-left:${block.depth * 18}px"` : ""}>${sign ? `<i aria-hidden="true">${sign}</i>` : ""}${who}<span>${words}</span></${tag}><div class="sh-m">${block.kind === "head" ? "" : shareMarks(block)}</div></div>`);
  });
  const marks = all.some((block) => block.kind !== "head" && block.parts.some((part) => part.marks.length || part.own || part.out));
  const none = all.length ? "" : `<div class="sh-b"><p class="dim">${view.has.notes ? "Nothing is chosen to go in it." : "It has no write-up yet. Write it up first, or choose above what goes in."}</p><div class="sh-m"></div></div>`;
  return `<div class="sh-paper${marks ? " marks" : ""}" role="group" aria-label="As others will read it. The arrow keys go from line to line, Space leaves one out, Return rewords it">${topHtml(view)}<div class="sh-b"><div><h3>${esc(view.title)}</h3><p class="sh-facts">${esc(view.facts)}</p></div><div class="sh-m"></div></div>${lines.join("")}${none}</div>`;
}

/* ---------- the sheet ---------- */

function shareNames(people) {
  const names = people.map((one) => one.name);
  return names.length > 3 ? `${names[0]} and ${names.length - 1} others` : names.length > 1 ? `${names.slice(0, -1).join(", ")} and ${names.at(-1)}` : names[0];
}

function shareHtml() {
  const { view, busy, error, stale } = sharing;
  const top = `<div class="sh-top"><h2 id="share-t">Share</h2><button type="button" class="icon-btn" data-share="close" aria-label="Close" title="Close (${mac() ? "esc" : "Esc"})">${svg("x")}</button></div>`;
  if (!view) return `${top}<p class="note"${error ? ' role="alert"' : ""}>${error ? esc(error) : "Putting it together…"}</p>`;
  const chips = `<span class="note">Include</span>` + SHARE_PARTS.filter(([key]) => view.has[key])
    .map(([key, label]) => `<button type="button" class="chip" data-share="part" data-id="${key}" data-focus="share-${key}" aria-pressed="${sharing.parts.includes(key)}">${label}</button>`)
    .join("");
  const name = view.name.matters
    ? `<label class="sh-name"><span>“You” reads as</span><input class="field" data-share-name maxlength="60" value="${esc(sharing.name)}" autocomplete="off" spellcheck="false" placeholder="Your name"></label>`
    : "";
  const nameless = view.name.matters && !String(sharing.name).trim();
  const empty = !view.blocks.some((block) => block.kind !== "head" && block.parts.some((part) => !part.out));
  const off = busy || empty || nameless ? " disabled" : "";
  const button = (what, label, icon, main = false, no = "") => `<button type="button" class="btn${main ? " pri" : ""}" data-share="${what}"${off || (no ? " disabled" : "")}>${svg(icon)}<span>${label}</span><kbd aria-hidden="true">${{ copy: "C", mail: "E", pdf: "P" }[what]}</kbd></button>`;
  const more = view.private
    ? ""
    : S.destinations.length
      ? `<button type="button" class="btn" data-share="send">${S.destinations.length === 1 ? `Send to ${esc(S.destinations[0].name)}…` : "Send to…"}</button>`
      : '<button type="button" class="link" data-share="set-up">Set up Slack, Notion or a webhook</button>';
  const cut = canClip(knownItem(sharing.id)) ? '<button type="button" class="btn" data-share="clip">Cut a clip…</button>' : "";
  const { mail } = view;
  const says = [
    empty ? "" : `Press a line to leave it out. Press it twice, or ${mac() ? "↩" : "Enter"} on it, to reword it for this time only.`,
    stale ? `${OUT_OF_DATE}.` : "",
    nameless ? "Say what others call you, so that “You” isn’t read as them." : "",
    view.name.matters && !nameless && !view.name.kept ? "Your name is kept for the next time." : "",
    view.private ? `${mail.no}. Copy stays on ${where()}.` : mail.no ? `${mail.no}. You can still copy it and paste it into a message yourself.` : mail.fits ? "Email opens a new message in your mail program, for you to send." : "Too long for a new message: Email copies it and opens an empty one, to paste it into.",
  ].filter(Boolean);
  const to = !mail.no && mail.to.length
    ? `<label class="sh-to"><input type="checkbox" class="check" data-share-to data-focus="share-to"${sharing.to ? " checked" : ""}><span>Address the email to ${esc(shareNames(mail.to))}, from your calendar</span></label>`
    : "";
  return `${top}<div class="sh-opts"><div class="acts" role="group" aria-label="What goes in">${chips}</div>${name}</div>
    <div class="sh-desk" data-part="desk">${sharePaper(view)}</div>
    <div class="sh-foot">${error ? `<p class="note err" role="alert">${esc(error)}</p>` : ""}${to}<p class="note">${says.map((one) => `<span>${esc(one)}</span>`).join(" ")}</p>
    <div class="acts">${button("copy", "Copy", "copy", true)}${button("mail", "Email", "mail", false, mail.no)}${view.pdf ? button("pdf", "Save as PDF", "save") : ""}<span class="sh-more">${cut}${more}</span></div></div>`;
}

// Drawn whole, without taking the cursor, the place in the paper or a half-typed name away.
function drawShare() {
  if (!sharing) return;
  const html = shareHtml();
  if (sharing.html === html) return;
  sharing.html = html;
  const focus = shareSheet.contains(document.activeElement) ? document.activeElement : null;
  const what = ["[data-share-name]", "[data-share-top]", "[data-share-words]"].find((one) => focus?.matches?.(one));
  const typed = what ? [focus.selectionStart, focus.selectionEnd] : null;
  const half = what === "[data-share-words]" ? focus.value : null; // half reworded: another part was drawn
  const top = shareSheet.querySelector('[data-part="desk"]')?.scrollTop || 0;
  shareSheet.innerHTML = html;
  const desk = shareSheet.querySelector('[data-part="desk"]');
  if (desk) desk.scrollTop = top;
  if (half !== null && shareSheet.querySelector(what)) shareSheet.querySelector(what).value = half;
  for (const field of shareSheet.querySelectorAll("textarea")) grow(field);
  if (typed && shareSheet.querySelector(what)) {
    const field = shareSheet.querySelector(what);
    field.focus({ preventScroll: true });
    field.setSelectionRange?.(...typed);
  } else if (focus) {
    const { share, id } = focus.dataset || {};
    const line = share === "line" ? shareSheet.querySelector(`.sh-l[data-id="${id}"]`) : null;
    const same = line && !focus.matches("button") ? line : sameControl(shareSheet, focus);
    // The button pressed is disabled while it works, and can't have the keys: the sheet has them.
    ((same?.disabled ? null : same) || line || shareSheet).focus({ preventScroll: true });
  }
}

/* ---------- what is pressed ---------- */

const SHARE_DOES = {
  close: () => closeShare(),
  part: (id) => {
    sharing.parts = SHARE_PARTS.map(([key]) => key).filter((key) => (key === id) !== sharing.parts.includes(key));
    return loadShare();
  },
  line: (id) => {
    if (!sharing.out.delete(id)) sharing.out.add(id);
    sharing.line = id;
    return loadShare();
  },
  // A line in a field, to be said another way.
  say: (id) => {
    const part = sharing.view.blocks.filter((block) => !["head", "row"].includes(block.kind)).flatMap((block) => block.parts).find((one) => one.id === id);
    if (!part || part.out) return;
    Object.assign(sharing, { saying: id, line: id });
    drawShare();
    const field = shareSheet.querySelector("[data-share-words]");
    field?.focus({ preventScroll: true });
    field?.setSelectionRange?.(part.words.length, part.words.length);
  },
  "as-it-was": (id) => {
    delete sharing.words[id];
    sharing.line = id;
    return loadShare();
  },
  copy: () => giveShare("copy", () => showToast("Copied. Paste it into an email, Slack or a document.")),
  mail: () => giveShare("mail", (answer) => showToast(answer.fits ? "Opened in your mail program" : `Copied. Paste it into the new message with ${mac() ? "⌘V" : "Ctrl+V"}.`)),
  pdf: () => giveShare("pdf", (answer) => saveBytes(answer.name, answer.pdf, "application/pdf")),
  send: () => {
    const item = knownItem(sharing.id);
    const { id: _id, ...paper } = shareAsks();
    closeShare();
    if (item) openSend(item, "", ["notes"], paper);
    region("mt-sheet")?.scrollTo?.({ top: 0 });
  },
  // Two minutes of it with their sound, for somebody who doesn't need the rest (clip.js).
  clip: () => {
    const item = knownItem(sharing.id);
    closeShare();
    return openClip(item);
  },
  "set-up": () => {
    closeShare();
    showSetting("destination-new");
  },
};

async function giveShare(what, done) {
  const mine = sharing;
  if (!mine?.view || mine.busy) return;
  mine.busy = what;
  mine.error = "";
  drawShare();
  try {
    const answer = await sendJson(`/api/share/${what}`, "POST", { ...shareAsks(), basis: mine.view.basis, ...(what === "mail" ? { to: Boolean(mine.to) } : {}) });
    if (sharing === mine) closeShare();
    done(answer);
  } catch (error) {
    if (sharing !== mine) return showToast(error.message, "error");
    mine.busy = "";
    await loadShare(); // it may be another write-up by now
    if (sharing !== mine) return;
    mine.error = error.message;
    drawShare();
    if (document.activeElement === shareSheet) shareSheet.querySelector(`[data-share="${what}"]`)?.focus();
  }
}

// A file the service made, saved as a picture is (files.js).
function saveBytes(name, base64, type) {
  const shell = window.webkit?.messageHandlers?.talkiesSave;
  if (shell) {
    shell.postMessage({ name, text: "", png: base64 });
    return;
  }
  download(name, new Blob([Uint8Array.from(atob(base64), (letter) => letter.charCodeAt(0))], { type }));
}

// The field is left: what is in it is said this time, and an emptied line is left out.
function saidSo(field, { keep = true } = {}) {
  if (!sharing?.saying) return undefined;
  const { id } = field.dataset;
  const text = field.value.trim();
  sharing.saying = "";
  if (keep && !text) sharing.out.add(id);
  else if (keep && text !== field.defaultValue.trim()) sharing.words[id] = text;
  else {
    drawShare();
    shareSheet.querySelector(`.sh-l[data-id="${id}"]`)?.focus({ preventScroll: true });
    return undefined;
  }
  return loadShare().then(() => document.activeElement === document.body || document.activeElement === shareSheet ? shareSheet.querySelector(`.sh-l[data-id="${id}"]`)?.focus({ preventScroll: true }) : undefined);
}

const nameTyped = debounce(() => sharing && loadShare(), 200);

function shareKey(event) {
  event.stopPropagation(); // the page's own keys are for the page under the sheet
  const own = event.target.matches?.("[data-share-top], [data-share-words]") && event.target;
  if (own) {
    const words = own.matches("[data-share-words]");
    if (event.isComposing || !(event.key === "Escape" || (words && event.key === "Enter"))) return;
    event.preventDefault();
    if (words) saidSo(own, { keep: event.key === "Enter" });
    else (shareSheet.querySelector('[data-share="copy"]:not(:disabled)') || shareSheet).focus();
    return;
  }
  if (event.key === "Escape" && !event.isComposing) {
    event.preventDefault();
    closeShare();
    return;
  }
  if (event.metaKey || event.ctrlKey || event.altKey || event.isComposing) return;
  const on = event.target;
  const field = on.matches?.("[data-share-name]");
  if (field && event.key === "Enter") {
    event.preventDefault();
    shareSheet.querySelector('[data-share="copy"]')?.focus();
    return;
  }
  if (field) return;
  const what = SHARE_KEYS[event.key.toLowerCase()];
  if (what) {
    event.preventDefault();
    const button = shareSheet.querySelector(`[data-share="${what}"]`);
    if (!event.repeat && button && !button.disabled) SHARE_DOES[what]();
    return;
  }
  // Somebody who just starts to type means a line of their own. The letter goes in there, and so
  // does the next one, which may be a key of the sheet's.
  const top = /^[\p{L}\p{N}]$/u.test(event.key) && shareSheet.querySelector('[data-focus="share-top"]');
  if (top) {
    top.focus();
    top.setSelectionRange?.(top.value.length, top.value.length);
    return;
  }
  if (!on.matches?.(".sh-l")) return;
  if (event.key === " " || event.key === "Enter") {
    event.preventDefault();
    const gone = on.getAttribute("aria-pressed") === "true"; // there is nothing to reword: it is put back
    if (!event.repeat) SHARE_DOES[event.key === " " || gone ? "line" : "say"](on.dataset.id);
    return;
  }
  const all = [...shareSheet.querySelectorAll(".sh-l")];
  const at = all.indexOf(on);
  const next = { ArrowDown: all[at + 1], ArrowUp: all[at - 1], Home: all[0], End: all.at(-1) }[event.key];
  if (!["ArrowDown", "ArrowUp", "Home", "End"].includes(event.key)) return;
  event.preventDefault();
  if (!next) return;
  sharing.line = next.dataset.id;
  for (const one of all) one.tabIndex = one === next ? 0 : -1;
  next.focus();
}

shareSheet.addEventListener("click", (event) => {
  if (event.target === shareSheet) return closeShare(); // beside the sheet
  if (String(window.getSelection?.() || "")) return; // words being chosen, not a line pressed
  const on = event.target.closest?.("[data-share]");
  if (!on || on.disabled) return;
  on.focus?.({ preventScroll: true }); // the Mac's window doesn't by itself, and the next key is for this
  if (on.matches?.(".sh-l") && event.detail) {
    // Pressed twice it is reworded, and not left out for a moment before.
    window.clearTimeout(pressedLine);
    if (event.detail === 1) pressedLine = window.setTimeout(() => sharing && SHARE_DOES.line(on.dataset.id), TWICE_MS);
    return;
  }
  SHARE_DOES[on.dataset.share](on.dataset.id);
});
shareSheet.addEventListener("dblclick", (event) => {
  const line = event.target.closest?.(".sh-l");
  if (!line) return;
  window.clearTimeout(pressedLine);
  window.getSelection?.()?.removeAllRanges?.();
  SHARE_DOES.say(line.dataset.id);
});
shareSheet.addEventListener("focusout", (event) => {
  const field = event.target;
  if (field.matches?.("[data-share-words]") && document.hasFocus()) window.setTimeout(() => sharing && field.isConnected && document.activeElement !== field && saidSo(field));
});
shareSheet.addEventListener("input", (event) => {
  const field = event.target;
  if (field.matches?.("textarea")) grow(field);
  if (field.matches?.("[data-share-name]")) sharing.name = field.value;
  else if (field.matches?.("[data-share-top]")) sharing.top = field.value;
  else return;
  nameTyped();
});
shareSheet.addEventListener("change", (event) => {
  if (event.target.matches?.("[data-share-to]")) sharing.to = event.target.checked;
});
shareSheet.addEventListener("keydown", shareKey);
shareSheet.addEventListener("close", () => (sharing = null)); // Escape
