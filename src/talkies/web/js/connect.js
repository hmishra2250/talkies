"use strict";

/* Settings, Connections: the talkies command in a terminal, and the AI assistants on this computer
   that can read Talkies. Setup shows the assistants too, in a step near its end. Each row says what
   is written where, and nothing is written until its button is pressed. */

S.connect = { terminal: null, assistants: null, coding: null, busy: "", said: {}, failed: "", unseen: "" };

const WHAT_THEY_READ = "A connected assistant can read your dictations, voice notes and meetings, with your notes and their write-ups, but never private ones. What it reads goes to the company that runs its model.";

async function loadConnections() {
  try {
    takeConnections(await getJson("/api/connections"));
  } catch (error) {
    S.connect.unseen = error.message; // what was known before stays as it is
  }
  await loadCoding();
}

async function loadCoding() {
  try {
    const now = await getJson("/api/coding-agents");
    S.connect.coding = Array.isArray(now.lines) ? now : null;
  } catch {
    S.connect.coding = null; // an older service doesn't have the choice
  }
}

function takeConnections({ terminal = null, assistants = null }) {
  Object.assign(S.connect, { terminal, assistants, unseen: "" });
  if (S.service && terminal) S.service.command = terminal.state === "ready";
}

// Whether `talkies` can be typed. On Linux every install comes with it.
const hasCommand = () => (mac() ? S.service?.command === true : S.service?.command !== false);

// Said after something to type, where the command isn't there yet.
const commandFirst = () => (hasCommand() ? "" : `, once <button type="button" class="link" data-page-link="settings" data-setting="terminal">the talkies command is in place</button>`);

/* ---------- the command ---------- */

function terminalGroup() {
  const now = S.connect.terminal;
  if (!now) return null;
  const button = (on, label, name) => `<button type="button" class="btn" data-action="connect-terminal" data-on="${on}" aria-label="${name}"${S.connect.busy ? " disabled" : ""}>${label}</button>`;
  const remove = now.ours ? button(false, "Remove", "Remove the talkies command") : "";
  const said = {
    ready: [`You can type talkies in a terminal. It is ${now.path}`, `<span class="acts"><span class="v ok">In place</span>${remove}</span>`],
    unseen: [`It is ${now.path}, where your terminal doesn’t look yet. ${now.file ? `Add this line to ${now.file}` : "Run this once"}, then open a new terminal window`, remove || "<span></span>"],
    off: [`Clips, captions, shared words and more are typed in a terminal. This puts the talkies command they need at ${now.path}`, button(true, "Put in place", "Put in place the talkies command")],
    taken: [`${now.path} is another program’s, so Talkies leaves it alone`, '<span class="v">Not in place</span>'],
  }[now.state];
  if (!said) return null;
  const line = now.state === "unseen" ? `<div class="to-run"><code>${esc(now.line)}</code><button type="button" class="btn" data-action="setup-copy" data-text="${esc(now.line)}" aria-label="Copy the line">Copy</button></div>` : "";
  return ["Terminal", [settingRow("terminal", "Terminal command", said[0], said[1], { html: connectSaid("terminal") }) + line]];
}

/* ---------- the assistants ---------- */

const isConnected = (one) => ["on", "plugin"].includes(one.state);
const assistantsHere = () => (S.connect.assistants || []).filter((one) => one.state !== "absent");

// What the last press did, in the service's words: what was written, where, and what to do next.
function connectSaid(id) {
  const text = S.connect.said[id];
  const failed = S.connect.failed === id;
  return text ? `<span class="s said${failed ? " err" : ""}" role="${failed ? "alert" : "status"}">${esc(text)}</span>` : "";
}

function assistantRow(one) {
  const { busy } = S.connect;
  // One name for the row's button whichever it is, so that the keyboard stays on it.
  const button = (on, label, name = `${label} ${one.name}`, place = "") =>
    `<button type="button" class="btn" data-action="connect-assistant" data-id="${esc(one.id)}" data-on="${on}" data-focus="${esc(one.id)}${place}" aria-label="${esc(name)}"${busy ? " disabled" : ""}>${busy === one.id ? "Working…" : label}</button>`;
  const [detail, control, tone = ""] = {
    absent: ["Not on this computer", "<span></span>"],
    off: [`Not connected. Connect adds Talkies to ${one.path}`, button(true, "Connect")],
    on: [`Connected, in ${one.path}`, button(false, "Disconnect")],
    plugin: ["Connected by its Talkies plugin, which you turn off in Claude Code with /plugin", '<span class="v ok">Connected</span>'],
    older: [`Connected to a Talkies in another place: ${one.starts}`, `<span class="acts">${button(true, "Connect again", `Connect again: ${one.name}`)}${button(false, "Disconnect", `Disconnect ${one.name}`, "-off")}</span>`],
    unreadable: [String(one.why).replace(/:$/, "."), `<button type="button" class="btn" data-action="setup-copy" data-text="${esc(one.change)}" aria-label="Copy the lines for ${esc(one.name)}">Copy the lines</button>`, " err"],
  }[one.state] || ["", "<span></span>"];
  // Word for word: what Connect would write, or what to add by hand.
  return settingRow(`assistant-${one.id}`, one.name, detail, control, { tone, more: one.change || "", html: connectSaid(one.id) });
}

// They couldn't be looked for, which is not to say that there are none.
const lookAgain = () => settingRow("assistants-unseen", "Assistants and the terminal command", `Talkies couldn’t look for them: ${S.connect.unseen}`, '<button type="button" class="btn" data-action="connect-look" data-focus="connect-look">Look again</button>', { tone: " err" });

function assistantGroup(switches) {
  const rows = S.connect.assistants ? S.connect.assistants.map(assistantRow) : S.connect.unseen ? [lookAgain()] : [];
  return ["AI assistants", [...rows, ...switches], rows.length ? `${WHAT_THEY_READ} Your two switches above decide whether it may do more. A file that is changed is first copied beside itself, with the date.` : ""];
}

/* ---------- "I dictate to coding agents" ---------- */

// Before the press it says what would change; after it, what did, and Undo puts that back.
function codingRows() {
  const now = S.connect.coding;
  if (!now) return [];
  const list = now.lines.length ? `<ul class="s said">${now.lines.map((line) => `<li>${esc(line)}</li>`).join("")}</ul>` : "";
  const button = (on, label, name) => `<button type="button" class="btn" data-action="connect-coding" data-on="${on}" data-focus="coding" aria-label="${name}"${S.connect.busy ? " disabled" : ""}>${label}</button>`;
  const [detail, control] = now.on
    ? [now.whole ? "On. This is what it changed. Mail and chat are as they were" : "You have changed some of this since. This is what it changed", button(false, "Undo", "Undo: I dictate to coding agents")]
    : now.whole
      ? ["Already set up: code, @ mentions and long pastes are all on there", '<span class="v ok">On</span>']
      : ["This is what it would change. Mail and chat stay as they are, and so does any app you gave a mode by name", button(true, "Turn on", "Turn on: I dictate to coding agents")];
  return [settingRow("coding-agents", "I dictate to coding agents", detail, control, { html: list + connectSaid("coding") })];
}

// Undo, here or with ⌘Z, and putting it on again change modes and a switch: all of them anew.
const putCoding = (on) => async () => {
  S.connect.coding = await sendJson("/api/coding-agents", "POST", { on });
  S.modes = null;
  await Promise.all([loadSettings(), loadModes()]);
};

/* ---------- setup's step ---------- */

const noAssistants = () => Boolean(S.connect.assistants) && !assistantsHere().length;

function assistantsStatus() {
  if (!S.connect.assistants) return "Optional";
  const on = assistantsHere().filter(isConnected);
  if (on.length) return `Connected to ${on.length === 1 ? on[0].name : `${on.length} of them`}`;
  return noAssistants() ? `None on ${where()}` : `${assistantsHere().length} found, optional`;
}

const codingHere = () => assistantsHere().some((one) => ["claude-code", "codex"].includes(one.id));

function viewAssistants() {
  const settings = (label, id) => `<button type="button" class="link" data-page-link="settings" data-setting="${id}">${label}</button>`;
  let html;
  if (!S.connect.assistants) html = S.connect.unseen ? `<div class="plain">${lookAgain()}</div>` : '<p class="p">Looking for them…</p>';
  else if (noAssistants()) html = `<p class="p">Claude Code, Claude Desktop, Codex and Cursor can answer from your meetings. None of them is on ${where()}. When one is, connect it in ${settings(`${pageLabel("settings")}, Connections`, "AI assistants")}.</p>`;
  else html = `<p class="p">Ask them “what did we decide about the launch?” and they look it up in Talkies. ${WHAT_THEY_READ} ${settings("What else they may do", "mcp_allow_changes")}</p><div class="plain">${assistantsHere().map(assistantRow).join("")}</div>${codingHere() ? `<div class="plain">${codingRows().join("")}</div>` : ""}`;
  // The disk image comes without the command, and here is where to say so.
  const terminal = S.connect.terminal?.state === "ready" ? null : terminalGroup();
  paint("step-main", `${html}${terminal ? `<div class="plain">${terminal[1].join("")}</div>` : ""}`);
}

/* ---------- its buttons ---------- */

async function connectAction(action, target) {
  const c = S.connect;
  if (c.busy) return;
  if (action === "connect-look") {
    await loadConnections();
    updatePage();
    return;
  }
  const on = target.dataset.on === "true";
  const id = { "connect-terminal": "terminal", "connect-coding": "coding" }[action] || target.dataset.id;
  Object.assign(c, { busy: id, said: {}, failed: "" });
  updatePage();
  try {
    if (id === "terminal") {
      const send = (to) => async () => takeConnections(await sendJson("/api/connections/terminal", "POST", { on: to }));
      await send(on)();
      const [there, gone] = ["Put talkies in ~/.local/bin", "Took talkies out of ~/.local/bin"];
      did({ said: on ? there : gone, undone: on ? gone : there, back: send(!on), again: send(on) });
    } else if (id === "coding") {
      await putCoding(on)();
      const [there, gone] = ["Set up for coding agents", "Put back as it was before"];
      did({ said: on ? there : gone, undone: on ? gone : there, back: putCoding(!on), again: putCoding(on) });
    } else {
      const response = await sendJson("/api/connections/assistant", "POST", { id, on });
      takeConnections(response);
      c.said[id] = response.said || "";
      cannot(SENDING); // who gets your words is never changed by ⌘Z
    }
  } catch (error) {
    Object.assign(c, { said: { [id]: error.message }, failed: id });
  }
  c.busy = "";
  updatePage();
}
