"use strict";

/* The palette (⌘K): one field and one list of rows. It draws itself in the element it is given and
   asks ``source`` for its rows, and knows nothing of the rest of the page, so that it can also be
   the whole of a small window of its own.

   source.now(typed): rows known at once, best first. With nothing typed: what fitsName the place.
   source.later(typed): a promise of { rows, note }, for what has to be looked up. They go under
     the others, which never move for them.
   source.last(typed): the row that always stands at the foot, or null.
   source.opened(), source.closed(): it is there; it is gone, before a row's work begins.
   And where it is a window of its own (panel.js), all optional:
   source.hint: what the empty field says. source.above, source.below: HTML of its own over the
     list and under it.
   source.key(event, row): sees each key first, with the row that is lit; true: it was its own.
   source.lit(row): another row is lit, or the same one was drawn again.

   A row: { id, icon, name, detail, aside, keys, head, run, choices, ask, checked, tone, stays }.
   icon is a name from IC; name, detail and aside are text; each of them can be { html } instead.
   head: a heading above the first row that has it. stays: its work leaves the palette open.
   choices(): the rows of a second step. ask: { hint, run(text) }, a second step that takes a line
   of text. Otherwise run().

   Return means the row that is lit. While nothing is lit, because the only rows are still being
   looked up, Return waits for them and then takes the first: it never does something else than
   it would have a moment later. */

const PALETTE_WAIT_MS = 60; // typing goes on for this long before recordings are looked through

function makePalette(host, source) {
  const p = { open: false, typed: "", step: null, now: [], guesses: [], found: [], note: "", last: null, chosen: "", settled: true, held: false, turn: 0, timer: 0 };
  const part = (name) => host.querySelector(`[data-part="${name}"]`);
  const text = (value) => (value && typeof value === "object" ? value.html : esc(value || ""));
  const rows = () => [...p.now, ...p.found, ...(p.last ? [p.last] : [])];

  // The row Return takes: the one chosen by hand, else the first there is once that is certain.
  function lit() {
    const all = rows();
    const chosen = p.chosen && all.find((row) => row.id === p.chosen);
    return chosen || p.now[0] || (p.settled ? all[0] : null) || null;
  }

  // ``step``: a command that needs to know which, opened by its own key.
  function open(step = null) {
    if (!p.open) source.opened();
    Object.assign(p, { open: true, typed: "", step, chosen: "", held: false });
    host.innerHTML = `<div class="pal-out" data-part="out"></div>
      <div class="pal-box" role="dialog" aria-modal="true" aria-label="Commands and search">
        <div class="pal-field">${svg("search")}<span class="pal-step" data-part="step" hidden></span><input type="text" data-part="field" role="combobox" aria-expanded="true" aria-controls="pal-list" aria-autocomplete="list" autocomplete="off" autocapitalize="off" spellcheck="false" maxlength="300"></div>${source.above || ""}
        <div class="pal-list" id="pal-list" role="listbox" aria-label="Results" data-part="list">
          <div class="pal-rows" role="none" data-part="rows"><div role="none" data-part="now"></div><div role="none" data-part="found"></div></div>
          <div class="pal-last" role="none" data-part="last"></div>
        </div>
        <p class="pal-note" data-part="note" hidden></p>${source.below || ""}
        <p class="sr-only" role="status" data-part="said"></p>
      </div>`;
    host.hidden = false;
    showStep();
    look();
    part("field").focus();
  }

  // ``taken``: for a row whose work begins now, so nobody is given the cursor back.
  function close(taken = false) {
    if (!p.open) return;
    window.clearTimeout(p.timer);
    p.open = false;
    p.turn += 1; // an answer on its way finds nobody waiting
    host.hidden = true;
    host.innerHTML = "";
    source.closed(taken);
  }

  function showStep() {
    const field = part("field");
    const label = part("step");
    label.hidden = !p.step;
    label.textContent = p.step ? p.step.name : "";
    const hint = !p.step ? source.hint || "Find a command, a setting or anything you’ve said" : p.step.ask ? p.step.ask.hint : "Which one?";
    field.placeholder = hint;
    field.setAttribute("aria-label", p.step ? `${p.step.name}. ${hint}` : hint);
    field.value = p.typed;
  }

  // The rows for what is typed. Those looked up before stay until the new ones are here, so the
  // list doesn't blink with every letter; none of them is lit meanwhile.
  function look() {
    const typed = p.typed.trim();
    p.turn += 1;
    p.held = false;
    p.chosen = "";
    window.clearTimeout(p.timer);
    if (p.step) {
      p.now = p.step.ask ? (typed ? [{ id: "ask-line", icon: p.step.icon, name: p.step.ask.does(typed), run: () => p.step.ask.run(typed) }] : []) : among(p.step.choices(), typed);
      Object.assign(p, { found: [], last: null, note: p.now.length || p.step.ask ? "" : "Nothing matches.", settled: true });
      draw();
      return;
    }
    const now = source.now(typed);
    // "price" is nearly "process": such a guess goes under the recordings that do say it.
    p.guesses = now.filter((row) => row.guess);
    p.now = now.filter((row) => !row.guess);
    p.last = typed ? source.last(typed) : null;
    p.settled = !typed;
    p.note = "";
    if (!typed) p.found = [];
    draw();
    if (!typed) return;
    const turn = p.turn;
    p.timer = window.setTimeout(async () => {
      let answer;
      try {
        answer = await source.later(typed);
      } catch {
        answer = { rows: [], note: "Your recordings can’t be searched right now." };
      }
      if (turn !== p.turn) return; // typed on since: a stale answer
      // One of the earlier rows, chosen by hand meanwhile, is still what Return takes.
      const kept = p.found.find((row) => row.id === p.chosen && !answer.rows.some((one) => one.id === row.id));
      const found = kept ? [{ ...kept, head: answer.rows[0]?.head || kept.head }, ...answer.rows] : answer.rows;
      p.found = [...found, ...p.guesses.filter((row) => row.id !== kept?.id).map((row) => (found.length ? { ...row, head: "Perhaps you mean" } : row))];
      p.settled = true;
      p.note = answer.note || (rows().length ? "" : "Nothing matches.");
      draw();
      if (p.held) take(lit());
    }, PALETTE_WAIT_MS);
  }

  function rowHtml(row, at, head) {
    const has = row.choices || row.ask;
    const name = `<span class="pal-n">${text(row.name)}</span>`;
    const detail = row.detail ? `<span class="pal-d">${text(row.detail)}</span>` : "";
    const aside = row.aside ? `<span class="pal-a">${text(row.aside)}</span>` : "";
    const keys = row.keys ? `<span class="keys">${row.keys}</span>` : "";
    const hint = row.hint ? `<span class="pal-k">${text(row.hint)}</span>` : "";
    const mark = row.checked ? svg("check", "", "pal-c") : has ? svg("next", "", "pal-c") : "";
    return `${head ? `<div class="pal-h" role="presentation">${esc(head)}</div>` : ""}<div class="pal-row${row.tone ? ` ${row.tone}` : ""}" role="option" id="pal-${at}" data-row="${esc(row.id)}" aria-selected="false">${row.icon?.html || svg(row.icon || "search")}<span class="pal-t">${name}${detail}</span>${hint}${aside}${keys}${mark}</div>`;
  }

  // Each part is only drawn again when it changes: a row stays under the mouse that presses it.
  function draw() {
    let at = 0;
    let head = "";
    const put = (name, list) => {
      const html = list
        .map((row) => {
          const next = row.head && row.head !== head ? row.head : "";
          head = row.head || "";
          at += 1;
          return rowHtml(row, at, next);
        })
        .join("");
      const el = part(name);
      if (el.shown !== html) el.innerHTML = el.shown = html;
      return html;
    };
    const some = put("now", p.now) + put("found", p.found);
    part("rows").hidden = !some;
    part("last").hidden = !put("last", p.last ? [p.last] : []);
    const note = part("note");
    note.hidden = !p.note;
    note.textContent = p.note;
    light();
    if (p.settled) part("said").textContent = p.note || `${rows().length} ${plural(rows().length, "result")}`;
  }

  function light(scroll = false) {
    const row = lit();
    const field = part("field");
    let on = null;
    for (const el of host.querySelectorAll(".pal-row")) {
      const is = el.dataset.row === row?.id;
      if (is) on = el;
      el.setAttribute("aria-selected", String(is));
    }
    if (on) field.setAttribute("aria-activedescendant", on.id);
    else field.removeAttribute?.("aria-activedescendant");
    if (!scroll) {
      if (!p.chosen) part("rows").scrollTop = 0;
    } else if (row === rows()[0]) part("rows").scrollTop = 0; // its heading too
    else on?.scrollIntoView?.({ block: "nearest" });
    source.lit?.(row);
  }

  function move(by) {
    const all = rows();
    if (!all.length) return;
    const at = all.indexOf(lit());
    const next = at < 0 ? (by > 0 ? 0 : all.length - 1) : (at + by + all.length) % all.length;
    p.chosen = all[next].id;
    p.held = false;
    light(true);
  }

  function take(row) {
    if (!row) {
      p.held = !p.settled; // the answer isn't here: it takes the first of it
      return;
    }
    if (row.choices || row.ask) {
      Object.assign(p, { step: row, typed: "" });
      showStep();
      look();
      p.chosen = p.now.find((choice) => choice.checked)?.id || "";
      light(true);
      return;
    }
    if (!row.stays) close(true);
    row.run();
  }

  function back() {
    p.typed = "";
    p.step = null;
    showStep();
    look();
  }

  function onKey(event) {
    if (event.isComposing) return;
    if (source.key?.(event, lit())) {
      event.preventDefault();
      event.stopPropagation();
      return;
    }
    const plain = !event.metaKey && !event.altKey;
    const control = mac() && event.ctrlKey; // as in every field of a Mac; elsewhere Ctrl+N is a command
    const down = event.key === "ArrowDown" || (control && event.key === "n");
    const up = event.key === "ArrowUp" || (control && event.key === "p");
    if (plain && (down || up)) move(down ? 1 : -1);
    else if (event.key === "Enter") take(lit());
    else if (event.key === "Escape") p.step ? back() : close();
    else if (event.key === "Backspace" && p.step && !part("field").value) back();
    else if (event.key !== "Tab") return; // Tab has nowhere to go: the field keeps the keys
    event.preventDefault();
    event.stopPropagation();
  }

  host.addEventListener("keydown", onKey);
  host.addEventListener("input", () => {
    p.typed = part("field").value;
    look();
  });
  // Moving the mouse lights a row; a row that comes to lie under a mouse at rest doesn't.
  host.addEventListener("mousemove", (event) => {
    const id = event.target.closest(".pal-row")?.dataset.row;
    if (!id || (!event.movementX && !event.movementY) || lit()?.id === id) return;
    p.chosen = id;
    p.held = false;
    light(false);
  });
  host.addEventListener("mousedown", (event) => {
    if (event.target.dataset.part !== "field") event.preventDefault(); // the field keeps the cursor
  });
  host.addEventListener("click", (event) => {
    if (event.target.dataset.part === "out") close();
    const id = event.target.closest(".pal-row")?.dataset.row;
    if (id) take(rows().find((row) => row.id === id));
  });

  // What the rows say has changed, and nothing the user did: the one chosen stays so.
  function redraw() {
    if (p.open && !p.step && !p.typed.trim()) p.now = source.now("");
    if (p.open) draw();
  }

  return { open, close, isOpen: () => p.open, rows, lit, take, again: look, redraw };
}

/* ---------- which of the names fitsName what was typed ---------- */

function foldName(text) {
  return String(text || "").normalize("NFD").replace(/\p{M}/gu, "").toLowerCase().replace(/[’']/g, "").replace(/[^\p{L}\p{N}]+/gu, " ").trim();
}

// One letter wrong, missing, too many, or two swapped. Of five letters or more: "pric" is on its
// way to "price", not a slip for "priv".
function nearly(typed, word) {
  if (typed.length < 5 || typed[0] !== word[0]) return false;
  const near = (a, b) => {
    let i = 0;
    while (i < a.length && a[i] === b[i]) i += 1;
    const [x, y] = [a.slice(i), b.slice(i)];
    return x.slice(1) === y.slice(1) || x === y.slice(1) || x.slice(1) === y || (x[0] === y[1] && x[1] === y[0] && x.slice(2) === y.slice(2));
  };
  // The word may go on after what is typed.
  return [0, -1, 1].some((more) => near(typed, word.slice(0, typed.length + more)));
}

// "trag" is TRanscribe AGain, "rvn" Record a Voice Note: the starts of its words, in order.
const SMALL_WORDS = new Set(["a", "an", "the", "to", "of", "in", "and", "what", "your", "this"]);
function startsOf(typed, words) {
  const rest = (left, at) => {
    if (!left) return true;
    if (at >= words.length) return false;
    for (let n = Math.min(left.length, words[at].length); n > 0; n -= 1) {
      if (words[at].startsWith(left.slice(0, n)) && rest(left.slice(n), at + 1)) return true;
    }
    return SMALL_WORDS.has(words[at]) && rest(left, at + 1);
  };
  return typed.length > 1 && !typed.includes(" ") && words.length > 1 && rest(typed, 0);
}

const EXACT = 0, STARTS = 1, OTHER_NAME = 2, NEARLY = 3, ABOUT_IT = 4;

/* How well ``typed`` names a row, best first: its exact name, the start of a word in it, another
   name for it (also: ["trash", "bin"]), nearly its name, or a word of what is said about it. null:
   it doesn't. ``own``: a word of its own name has to be there (a choice, found by its command's
   other names, would bring all the others with it). */
function fitsName(typed, { name, also = [], about = "", own = false }) {
  const q = foldName(typed);
  const n = foldName(name);
  if (!q) return null;
  if (n === q) return { tier: EXACT, at: 0 };
  const asked = q.split(" ");
  const named = n.split(" ");
  const has = (list, word) => list.some((one) => one.startsWith(word));
  if (asked.every((word) => has(named, word))) return { tier: STARTS, at: n.startsWith(q) ? 0 : 1 };
  if (own && !asked.some((word) => has(named, word))) return null;
  for (const other of also) {
    const words = foldName(other).split(" ");
    if (asked.every((word) => has(words, word) || has(named, word))) return { tier: OTHER_NAME, at: words.join(" ") === q ? 0 : 1, by: other };
  }
  if (startsOf(q, named)) return { tier: NEARLY, at: 0 };
  const known = [...named, ...also.flatMap((other) => foldName(other).split(" "))];
  if (asked.every((word) => has(known, word) || known.some((one) => nearly(word, one)))) return { tier: NEARLY, at: 1 };
  const said = [...named, ...foldName(about).split(" ")];
  if (asked.every((word) => word.length > 3 && has(said, word))) return { tier: ABOUT_IT, at: 0 };
  return null;
}

// Of a step's choices, those that fit, best first; all of them while nothing is typed.
function among(choices, typed) {
  if (!typed) return choices;
  return choices
    .map((row) => [row, fitsName(typed, row)])
    .filter(([, fit]) => fit)
    .sort(([, a], [, b]) => a.tier - b.tier || a.at - b.at)
    .map(([row]) => row);
}
