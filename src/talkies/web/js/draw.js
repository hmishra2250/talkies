"use strict";

/* Drawing a part of the page again without taking anything from under the user. Every part that
   a poll, a recording or an answer can redraw goes through draw() (paint() names a region):
   - it is left alone when what it shows hasn't changed;
   - while somebody types or dictates in one of its fields it waits, and is drawn once they leave;
   - otherwise the focus, the selection in a field and the scroll position go back to where they
     were, or to the nearest control when theirs is gone. */

function region(name) {
  return nodes.page.querySelector(`[data-region="${name}"]`);
}

const painted = new WeakMap(); // the HTML each part was last drawn with, and what the browser made of it
let drawWaits = false; // something changed while a field was being typed in
let submitted = null; // the field a form is being sent from: the answer may redraw it
let parked = null; // the control that had the focus and is disabled for a moment, while it works
let pressedAt = 0; // when the mouse button went down, 0 once it is up: a click needs its button to stay

const CONTROLS = 'button, a[href], select, input, textarea, summary, [tabindex="0"]';
const PRESS_MS = 1500; // a menu that opens on the press takes the release: not for ever
const pressing = () => pressedAt > 0 && Date.now() - pressedAt < PRESS_MS;

function typesText(el) {
  if (!el?.matches?.("input, textarea")) return false;
  return !["checkbox", "radio", "range", "button", "submit", "file"].includes(el.type);
}

// Whether ⌘Z is for the typing in it. A field just emptied by what it did ("Kowalczyk" added) has
// none of its own, and gives the key to the window; nor has the next voice's, still without a name.
const undoesTyping = (el) => typesText(el) && !((el.dataset?.fresh || el.dataset?.input === "voice-name") && !el.value);

// The same control in another drawing of the page: by what its data attributes and name say.
function sameControl(root, el) {
  const quoted = (value) => `"${String(value).replace(/["\\]/g, "\\$&")}"`;
  const kebab = (key) => key.replace(/[A-Z]/g, (letter) => `-${letter.toLowerCase()}`);
  const named = Object.entries(el.dataset || {}).map(([key, value]) => `[data-${kebab(key)}=${quoted(value)}]`);
  if (el.name) named.push(`[name=${quoted(el.name)}]`);
  // A form's button needs no name of its own: greyed while the form is sent, it would otherwise
  // leave the cursor in a field, and the answer would wait for that field to be left.
  if (!named.length && el.type === "submit" && el.closest?.("form[data-form]")) named.push('[type="submit"]');
  if (!named.length) return null;
  const own = el.dataset.focus ? `[data-focus=${quoted(el.dataset.focus)}]` : named.join("");
  const form = el.closest?.("form[data-form]"); // the same field may be in several forms
  const offered = form?.dataset.offered;
  const within = form ? `[data-form=${quoted(form.dataset.form)}]${offered ? `[data-offered=${quoted(offered)}]` : ""} ` : "";
  return (within && root.querySelector(within + own)) || root.querySelector(own);
}

// Whether a field in ``el`` has the focus and the new drawing has nothing else to say about it.
function typingIn(el, html) {
  const field = heldFocus?.at || document.activeElement; // the palette borrows the cursor for a moment
  if (field === submitted || !typesText(field) || !el.contains?.(field)) return false;
  const next = document.createElement("template");
  next.innerHTML = html;
  const same = sameControl(next.content, field);
  if (same) return same.value === field.value || same.value === field.defaultValue;
  // In a region filled by itself (a chat): as long as the region is still there.
  const own = field.closest("[data-region]");
  return Boolean(own && own !== el && next.content.querySelector(`[data-region="${own.dataset.region}"]`));
}

// A field that no longer shows what it was drawn with: a choice the service refused, a form that
// was sent. The same HTML puts it right.
function altered(el) {
  return [...el.querySelectorAll("input, textarea, select")].some((field) => {
    if (field.options?.length) return field.selectedIndex !== Math.max(0, [...field.options].findIndex((option) => option.defaultSelected));
    return field.value !== field.defaultValue || Boolean(field.checked) !== Boolean(field.defaultChecked);
  });
}

function draw(el, html, { now = false } = {}) {
  if (!el) return el;
  const before = painted.get(el);
  // A whole page (and Settings' pane) has switches and groups that are also changed by
  // themselves, another region hasn't.
  const parts = el === nodes.page || el.dataset?.region === "set-body";
  const standing = before?.html === html && (!parts || before.shown === el.innerHTML);
  if (standing && !altered(el)) return el;
  if (!now && (typingIn(el, html) || pressing())) {
    drawWaits = true;
    if (pressing()) drawWaiting(PRESS_MS);
    return el;
  }
  const putBack = keepPlace(el);
  el.innerHTML = html;
  painted.set(el, { html, shown: el.innerHTML });
  putBack();
  return el;
}

// Regions whose fields hold what the page doesn't (Home's question): the same HTML leaves them be.
function paint(name, html) {
  const el = region(name);
  return !el || painted.get(el)?.html === html ? el : draw(el, html);
}

function keepPlace(el) {
  const back = parked && document.activeElement === document.body && el.contains?.(parked);
  const at = back ? parked : document.activeElement;
  const sent = at === submitted;
  const had = Boolean(el.contains?.(at)) && at !== el;
  const tops = [nodes.scroller, el].map((one) => [one, one.scrollTop]);
  const index = had ? [...el.querySelectorAll(CONTROLS)].indexOf(at) : -1;
  const range = had && typesText(at) ? [at.selectionStart, at.selectionEnd] : null;
  return () => {
    for (const [one, top] of tops) if (one.scrollTop !== top) one.scrollTop = top;
    if (had) {
      const stops = index < 0 ? [] : [...el.querySelectorAll(CONTROLS)];
      const usable = (stop) => !stop.disabled;
      const near = [stops.slice(index).find(usable), stops.slice(0, index + 1).findLast(usable)];
      const same = sameControl(el, at);
      if (same?.disabled) {
        parked = same;
        return;
      }
      for (const next of [same, ...near, region("step-title")]) {
        next?.focus({ preventScroll: true });
        if (next && document.activeElement === next) break;
      }
      if (same && sent) submitted = same;
      if (range && same && typeof range[0] === "number") same.setSelectionRange(...range);
    }
  };
}

// The user left the field, or let go of the mouse: what waited is drawn, but only after the click
// that took them there has reached its button.
function drawWaiting(ms = 0) {
  if (!drawWaits) return;
  window.setTimeout(() => {
    if (!drawWaits) return;
    if (pressing()) {
      drawWaiting(PRESS_MS);
      return;
    }
    drawWaits = false;
    updatePage();
  }, ms);
}

function watchTyping() {
  const up = () => {
    pressedAt = 0;
    drawWaiting();
  };
  document.addEventListener("pointerdown", () => {
    pressedAt = Date.now();
    parked = null;
  }, true);
  for (const type of ["pointerup", "pointercancel", "click", "change"]) document.addEventListener(type, up, true);
  nodes.page.addEventListener("focusout", () => drawWaiting());
  nodes.page.addEventListener("submit", async (event) => {
    submitted = document.activeElement;
    try {
      await onSubmit(event);
    } finally {
      submitted = null;
    }
  });
}
