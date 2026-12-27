"use strict";

/* Runs the window's scripts (web/js) in node with a tiny stand-in for the browser, for tests/test_web_app.py.

   Usage: node web_harness.js index.html scenario.js. The scenario is the body of an async function
   that gets H (this harness) and sees the scripts' top-level names (S, go, load, ...); whatever it
   returns is printed as JSON. Only what they touch is modelled: elements keep their HTML as
   a string, and querySelector finds an element by its data attributes (and name) by looking for
   its tag in it, with the value a field is drawn with. As in a browser, an element whose HTML is
   replaced takes the focus with it when the focused one was inside. Timers are fake: H.advance(ms) moves the clock. fetch answers from H.routes.

   HARNESS_HASH is the address's fragment at load (the windows pass the dashboard key there:
   "#t=<key>&page=<page>"); H.storage is the tab's sessionStorage, H.kept the window's
   localStorage (HARNESS_KEPT has what it starts with, as JSON), and each request records its
   headers. H.status(path) answers a route with that HTTP status instead of 200 or 400.

   HARNESS_SEARCH (the environment) is the page's query string, e.g. "?shell=native" for the
   SwiftUI window, whose message handler records what the page posts in H.posted. H.narrow makes
   the window phone-width (the page's matchMedia); H.resize(narrow) crosses that width as a
   window being resized does, telling the page's listeners. */

const fs = require("fs");
const path = require("path");
const vm = require("vm");

const [pagePath, scenarioPath] = process.argv.slice(2);

class El {
  constructor(tag = "div") {
    this.tag = tag;
    this._html = "";
    this.children = new Map();
    this.dataset = {};
    this.value = "";
    this.defaultValue = "";
    this.textContent = "";
    this.hidden = false;
    this.scrollTop = 0;
    this.scrollHeight = 0;
    this.clientHeight = 0;
    this.selectionStart = 0;
    this.selectionEnd = 0;
    this.style = {};
    this.listeners = {};
    this.fields = []; // what querySelectorAll hands back, set by a scenario
  }
  get innerHTML() {
    return this._html;
  }
  set innerHTML(html) {
    if (this.contains(document.activeElement) && document.activeElement !== this) document.activeElement = document.body;
    this._html = String(html);
    this.children.clear();
  }
  contains(node) {
    return node === this || [...this.children.values()].some((child) => child.contains(node));
  }
  querySelector(selector) {
    // One element by its attributes, or by those of the form it is in and its own.
    const own = selector.split("] ").at(-1);
    if (!/^(\[(data-[a-z-]+|name)="[^"]*"\])+$/.test(own)) return null;
    const attributes = [...own.matchAll(/\[([^\]]+)\]/g)].map((match) => match[1]);
    const open = [...this._html.matchAll(/<([a-z0-9]+)\b(?:[^>"]|"[^"]*")*>/g)].find((tag) => attributes.every((one) => tag[0].includes(` ${one}`)));
    if (open) {
      const key = open.index;
      if (!this.children.has(key)) this.children.set(key, this.element(open));
      return this.children.get(key);
    }
    for (const child of this.children.values()) {
      const found = child.querySelector(selector);
      if (found) return found;
    }
    return null;
  }
  element(open) {
    const child = new El(open[1]);
    const plain = (text) => text.replace(/&lt;/g, "<").replace(/&gt;/g, ">").replace(/&quot;/g, '"').replace(/&#39;/g, "'").replace(/&amp;/g, "&");
    for (const [, name, value] of open[0].matchAll(/ data-([a-z-]+)="([^"]*)"/g)) {
      child.dataset[name.replace(/-([a-z])/g, (_, letter) => letter.toUpperCase())] = plain(value);
    }
    child.disabled = / disabled[ >]/.test(open[0]);
    child.name = open[0].match(/ name="([^"]*)"/)?.[1] || "";
    const drawn = open[1] === "textarea"
      ? this._html.slice(open.index + open[0].length).split("</textarea>")[0]
      : open[0].match(/ value="([^"]*)"/)?.[1] || "";
    if (["textarea", "input"].includes(open[1])) child.value = child.defaultValue = plain(drawn);
    return child;
  }
  querySelectorAll() {
    return this.fields;
  }
  matches(selector) {
    return selector.split(",").map((part) => part.trim()).includes(this.tag);
  }
  closest() {
    return null;
  }
  addEventListener(type, callback) {
    (this.listeners[type] ||= []).push(callback);
  }
  setAttribute() {}
  getAttribute() {
    return null;
  }
  showModal() {
    this.open = true;
    this.focus();
  }
  close() {
    this.open = false;
    for (const callback of this.listeners.close || []) callback();
  }
  focus() {
    document.activeElement = this;
  }
  blur() {
    document.activeElement = document.body;
  }
  setSelectionRange(start, end) {
    this.selectionStart = start;
    this.selectionEnd = end;
  }
}

const H = {
  now: 0,
  timers: [],
  nextTimer: 1,
  requests: [],
  routes: {},
  reloads: 0,
  posted: [],
  storage: new Map(),
  kept: new Map(Object.entries(JSON.parse(process.env.HARNESS_KEPT || "{}"))),
  statuses: {},
  narrow: false,
  mediaListeners: [],
  resize(narrow) {
    H.narrow = narrow;
    H.mediaListeners.forEach((callback) => callback({ matches: narrow }));
  },
  El,
  async settle() {
    for (let i = 0; i < 20; i += 1) await new Promise((resolve) => setImmediate(resolve));
  },
  async advance(ms = 0) {
    const until = H.now + ms;
    for (;;) {
      await H.settle();
      H.timers.sort((a, b) => a.at - b.at);
      const due = H.timers[0];
      if (!due || due.at > until) break;
      H.timers.shift();
      H.now = due.at;
      due.callback();
    }
    H.now = until;
    await H.settle();
  },
  sent(path) {
    return H.requests.filter((request) => request.path === path && request.method !== "GET");
  },
};

const pageHtml = fs.readFileSync(process.argv[2], "utf8");
const startsHidden = (selector) => new RegExp(`<[^>]*\\bid="${selector.slice(1)}"[^>]*\\shidden[\\s>]`).test(pageHtml);

const documentBody = new El("body");
const byId = new Map();
const document = {
  body: documentBody,
  activeElement: documentBody,
  hidden: false,
  title: "",
  documentElement: { dataset: {} },
  querySelector(selector) {
    if (!byId.has(selector)) {
      byId.set(selector, new El());
      byId.get(selector).hidden = startsHidden(selector); // as index.html has it
    }
    return byId.get(selector);
  },
  addEventListener() {},
  createElement(tag) {
    const made = new El(tag);
    made.content = made; // a template's
    return made;
  },
};

const windowListeners = {};
let hash = process.env.HARNESS_HASH || "";
const location = {
  pathname: "/",
  search: process.env.HARNESS_SEARCH || "",
  get hash() {
    return hash;
  },
  set hash(value) {
    const next = String(value).startsWith("#") ? String(value) : `#${value}`;
    if (next === hash) return;
    hash = next;
    sandbox.window.setTimeout(() => (windowListeners.hashchange || []).forEach((callback) => callback()), 0);
  },
  reload() {
    H.reloads += 1;
  },
};

const DEFAULTS = {
  "/api/health": () => ({ ok: true, service: { state: "idle" }, build: "b1" }),
  "/api/stats": () => ({ ok: true, stats: { count: 0, by_status: {} } }),
  "/api/settings": () => ({ ok: true, settings: { replacements: [], snippets: [] } }),
  "/api/hotkey": () => ({ ok: true, hotkey: {} }),
  "/api/people": () => ({ ok: true, people: [] }),
  "/api/history": () => ({ ok: true, items: [] }),
  "/api/live": () => ({ ok: true, active: false }),
  "/api/notes-model": () => ({ ok: true, model: null, templates: [] }),
};

async function fetch(url, options = {}) {
  const [path, query = ""] = String(url).split("?");
  const method = options.method || "GET";
  const body = typeof options.body === "string" ? JSON.parse(options.body) : options.body || null; // or a file
  H.requests.push({ path, query, method, body, headers: options.headers || {} });
  const handler = H.routes[path] || DEFAULTS[path] || (() => ({ ok: true }));
  const answer = handler({ path, query: new URLSearchParams(query), method, body });
  const given = (_, reject) => options.signal.addEventListener("abort", () => reject(new Error("aborted")));
  const payload = await (options.signal ? Promise.race([answer, new Promise(given)]) : answer);
  const status = H.statuses[path] || (payload.ok === false ? 400 : 200);
  return { ok: status < 300, status, json: async () => payload };
}

const sandbox = {
  console,
  URL,
  URLSearchParams,
  AbortController,
  JSON,
  Promise,
  Date,
  Math,
  Intl,
  document,
  navigator: { userAgent: "", platform: "MacIntel" },
  fetch,
  H,
  window: {
    location,
    sessionStorage: {
      getItem: (key) => (H.storage.has(key) ? H.storage.get(key) : null),
      setItem: (key, value) => H.storage.set(key, String(value)),
    },
    localStorage: {
      getItem: (key) => (H.kept.has(key) ? H.kept.get(key) : null),
      setItem: (key, value) => H.kept.set(key, String(value)),
    },
    history: {
      replaceState(_state, _title, url) {
        const fragment = String(url).split("#")[1];
        hash = fragment ? `#${fragment}` : "";
        H.replaced = String(url);
      },
    },
    webkit: { messageHandlers: { talkies: { postMessage: (message) => H.posted.push(message) } } },
    matchMedia: () => ({
      get matches() {
        return H.narrow;
      },
      addEventListener(type, callback) {
        if (type === "change") H.mediaListeners.push(callback);
      },
    }),
    addEventListener(type, callback) {
      (windowListeners[type] ||= []).push(callback);
    },
    setTimeout(callback, ms = 0) {
      const id = H.nextTimer++;
      H.timers.push({ id, at: H.now + Number(ms || 0), callback });
      return id;
    },
    clearTimeout(id) {
      H.timers = H.timers.filter((timer) => timer.id !== id);
    },
    setInterval() {
      return 0; // the polls are driven by the scenario
    },
  },
};
sandbox.setTimeout = sandbox.window.setTimeout;
sandbox.clearTimeout = sandbox.window.clearTimeout;
const context = vm.createContext(sandbox);
// The page's scripts, in index.html's order; they share one top-level scope, as in a browser.
for (const [, name] of fs.readFileSync(pagePath, "utf8").matchAll(/<script src="([^"]+)"/g)) {
  const file = path.join(path.dirname(pagePath), name);
  vm.runInContext(fs.readFileSync(file, "utf8"), context, { filename: name });
}
// Settings shows one pane at a time. Most scenarios are about a setting, not where it is: they
// see every pane at once, unless they say "panesShown = onePane".
vm.runInContext('var onePane = panesShown; panesShown = () => PANES.map((pane) => pane[0]);', context);
const scenario = vm.runInContext(
  `(async (H) => {\n${fs.readFileSync(scenarioPath, "utf8")}\n})`,
  context,
  { filename: "scenario.js" },
);

(async () => {
  await H.advance(0); // boot's first loads
  const result = await scenario(H);
  process.stdout.write(`${JSON.stringify(result === undefined ? null : result)}\n`);
})().catch((error) => {
  process.stderr.write(`${error.stack || error}\n`);
  process.exit(1);
});
