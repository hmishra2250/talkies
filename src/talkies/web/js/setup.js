"use strict";

/* Setting up: Home's first page. A list of steps beside the one that is open; any can be opened
   at any time, and Continue goes to the next one not done. What each step shows is looked up
   (/api/setup, /api/health), so a permission given in System Settings ticks itself here.

   While the microphone, talk key or rehearsal step is on screen the page asks /api/setup/live
   several times a second: that is what keeps the microphone's level coming, and what makes the
   talk key light its keycap instead of recording. Leaving the step ends both. */

const LIVE_MS = { microphone: 90, key: 90, try: 200 };
const SETUP_STATUS_MS = 2000;
const NOTHING_HEARD_MS = 2000;
const PASTE_WAIT_MS = 700;
const WAVE_BARS = 44;

// Read aloud in the rehearsal. Each shows one thing Talkies does with what it hears.
const LINES = [
  "Um, let’s move lunch to Friday at one.",
  "Let’s meet on Tuesday, no, Wednesday at four.",
  "Are we still on for tonight, question mark",
];

const NO_TRIAL = { phase: "", latest: null, here: true, item: null, text: "", line: 0, elsewhere: null, byHand: false, idleAt: 0 };

// true: setup is on Home. false: the usual Home. null: not known yet.
function settingUp() {
  if (S.setupOpen) return true;
  if (S.setup === undefined || S.count === null) return null;
  const state = S.setup?.state;
  if (state) return state === "started";
  const data = S.insights.get(7);
  return data ? !data.first_day && !S.count : null;
}

async function loadSetup() {
  try {
    S.setup = await getJson("/api/setup");
    S.setup.steps ||= [];
    S.setup.access ||= [];
  } catch {
    S.setup ||= null;
  }
  S.setupAt = Date.now();
}

/* ---------- the steps ---------- */

function setupSteps() {
  const access = S.setup?.access || [];
  const steps = [["model", "Speech model"]];
  if (access.length) steps.push(["access", mac() ? "Permissions" : "Keyboard and pasting"]);
  steps.push(["microphone", "Microphone"], ["key", "Talk key"], ["keep", "What to keep"], ["try", "Try it"]);
  return steps;
}

function stepDone(key) {
  const service = S.service || {};
  if (key === "model") return service.model_ready !== false && Boolean(S.service);
  if (key === "access") return !S.setup?.talk_key?.needs_restart && (S.setup?.access || []).every((item) => item.state !== "needed");
  return Boolean(S.setup?.steps.includes(key));
}

function nextStep(after = "") {
  const keys = setupSteps().map(([key]) => key);
  const from = keys.indexOf(after) + 1;
  return [...keys.slice(from), ...keys.slice(0, from)].find((key) => key !== after && !stepDone(key)) || "try";
}

// The few words under a step's name: where it has got to, seen without opening it.
function stepStatus(key) {
  const service = S.service || {};
  if (key === "model") {
    const model = modelState(service);
    if (model.state === "ready") return [`${model.name} is on ${where()}`];
    if (model.state === "downloading") return [`Downloading, ${model.percent}%`];
    if (model.state === "loading") return ["Getting it ready"];
    if (model.state === "failed") return ["The download stopped", "err"];
    return [model.size ? `${model.size} to download` : "To download"];
  }
  if (key === "access") {
    const access = S.setup?.access || [];
    const left = access.filter((item) => item.state === "needed").length;
    if (!left) return [S.setup.talk_key?.needs_restart ? "Talkies needs a restart" : "Allowed"];
    return [`${left} of ${access.length} still needed`];
  }
  if (key === "microphone") {
    const speech = S.speech;
    if (!speech) return ["Choose and test it"];
    if (speech.microphone === "auto" && speech.automatic) return [speech.automatic.label];
    const chosen = (speech.microphones || []).find((choice) => choice.value === speech.microphone);
    return [chosen?.label || "System default"];
  }
  if (key === "key") return [talkKey().replace(/^the /, "")];
  if (key === "keep") {
    const now = S.settings?.retention;
    if (!now || now.preset === "custom") return [stepDone("keep") ? "Your own choice" : "Not chosen yet"];
    return [now.preset === "everything" ? "Everything" : now.preset === "text_only" ? "Only the text" : `Text, and audio for ${keepSpan(now.days)}`];
  }
  return [stepDone("elsewhere") ? "Working in your apps" : stepDone("try") ? "Now try another app" : "Your first dictation"];
}

/* ---------- drawing ---------- */

function mountSetup() {
  if (!S.setupOpen && S.setup && !S.setup.state) {
    S.setup.state = "started"; // from now on it is setup's page until it is finished or skipped
    sendJson("/api/setup", "POST", { state: "started" }).catch(() => {});
  }
  if (!S.step || !setupSteps().some(([key]) => key === S.step)) S.step = nextStep();
  S.trial ||= { ...NO_TRIAL };
  drawSetup();
  updateSetup();
  watchSetup();
  if (!S.speech) loadSpeech().then(() => region("setup") && updateSetup());
}

const setupShape = () => JSON.stringify([setupSteps(), S.step, Boolean(S.setupOpen)]);

function drawSetup() {
  S.setupShape = setupShape();
  nodes.page.innerHTML = `<div class="head"><div><h2 class="big">Welcome to Talkies</h2>
      <p class="lead">Hold a key, talk, and your words are typed wherever your cursor is. Speech becomes text on ${where()}: no account, and nothing is uploaded.</p></div>
      <button type="button" class="link leave" data-action="setup-leave">${S.setupOpen ? "Close setup" : "Skip setup"}</button></div>
    <ol class="setup" data-region="setup">${setupSteps()
      .map(([key, label]) => {
        const open = key === S.step;
        return `<li><button type="button" class="step-b" data-action="setup-step" data-step="${key}" data-focus="step-${key}" aria-expanded="${open}"${open ? ' aria-controls="setup-pane"' : ""}><span data-region="tick-${key}"></span><span class="step-n"><b>${label}</b><span class="s" data-region="status-${key}"></span></span></button>${open ? `<section class="det pane" id="setup-pane" aria-labelledby="step-title">${stepFrame(key)}</section>` : ""}</li>`;
      })
      .join("")}</ol>
    <p class="note setup-move">${MOVE_LINE}</p>
    <p class="sr-only" role="status" data-region="setup-say"></p>`;
}

const STEP_TITLES = {
  model: "Get the speech model",
  access: "Let Talkies hear your key and paste",
  microphone: "Say something",
  key: "Press your talk key",
  keep: "What should Talkies keep?",
  try: "Read this out loud",
};

// The open step: a title, the parts that change as regions of their own, and its way on.
function stepFrame(key) {
  const parts = {
    model: '<div data-region="step-main"></div>',
    access: '<div data-region="step-main"></div>',
    microphone: `<div data-region="step-lead"></div><div class="wave" data-region="wave" aria-hidden="true">${"<i></i>".repeat(WAVE_BARS)}</div><div data-region="step-state"></div><div data-region="step-main"></div>`,
    key: '<div data-region="step-lead"></div><div class="press"><span class="press-k" data-region="press"></span><div data-region="step-state"></div></div><div data-region="step-main"></div>',
    keep: '<div data-region="step-main"></div>',
    try: `<div data-region="step-lead"></div><textarea class="rehearse" data-input="setup-try" rows="2" aria-label="Your first dictation lands here" aria-describedby="try-line" spellcheck="false"></textarea><div data-region="step-state"></div><div data-region="step-main"></div>`,
  };
  return `<h3 id="step-title" data-region="step-title" tabindex="-1">${STEP_TITLES[key]}</h3>${parts[key]}<div class="acts on" data-region="step-on"></div>`;
}

function updateSetup() {
  if (S.setupShape !== setupShape() || !region("setup")) {
    // A step appeared (what the desktop asks for is known now): keep the place.
    const focus = document.activeElement?.dataset?.focus;
    drawSetup();
    if (focus) nodes.page.querySelector(`[data-focus="${focus}"]`)?.focus();
  }
  for (const [key] of setupSteps()) {
    const done = stepDone(key);
    paint(`tick-${key}`, `<span class="tick${done ? " done" : ""}">${done ? svg("check") : ""}</span><span class="sr-only">${done ? "Done:" : ""}</span>`);
    const [text, tone = ""] = stepStatus(key);
    paint(`status-${key}`, `<span class="${tone}">${esc(text)}</span>`);
  }
  STEP_VIEWS[S.step]();
  paint("step-on", stepOn());
}

function stepOn() {
  // Aqua once the step has what it needs; until then going on is there, but quieter. A model
  // being downloaded needs nothing more from anyone.
  const done = stepDone(S.step) || (S.step === "model" && ["downloading", "loading"].includes(modelState(S.service || {}).state));
  const [action, label] = S.step === "try" ? ["setup-done", "Go to Home"] : ["setup-next", done ? "Continue" : "Do this later"];
  return `<button type="button" class="btn${done ? " pri" : ""}" data-action="${action}" data-focus="on">${label}</button>`;
}

function say(text) {
  const el = region("setup-say");
  if (el && el.textContent !== text) el.textContent = text;
}

const STEP_VIEWS = {
  model: viewModel,
  access: viewAccess,
  microphone: viewMicrophone,
  key: viewKey,
  keep: viewKeep,
  try: viewTry,
};

/* ---------- speech model ---------- */

function modelState(service) {
  const download = service.model_download_for === "meetings" ? {} : service.model_download || {};
  const fetching = ["downloading", "loading"].includes(download.state);
  const percent = Math.max(0, Math.min(100, Number(download.percent) || 0));
  const ready = service.model_ready !== false && !fetching;
  return {
    state: ready ? "ready" : fetching || download.state === "failed" ? download.state : "missing",
    name: modelName(ready ? service.model || service.model_needed : download.model || service.model_needed) || "The speech model",
    size: sizeLabel(download.total || service.model_size),
    percent,
    done: Number(download.done) || 0,
    total: Number(download.total) || 0,
    error: String(download.error || "Something went wrong").replace(/\.$/, ""),
  };
}

// How long is left, from how fast it has come since this page began to watch: said in minutes,
// and only once there is enough to go on.
function timeLeft(model) {
  const now = Date.now();
  if (!S.fetched || S.fetched.done > model.done) S.fetched = { at: now, done: model.done };
  const seconds = (now - S.fetched.at) / 1000;
  const bytes = model.done - S.fetched.done;
  if (seconds < 6 || bytes < 1e6 || !model.total) return "";
  const left = (model.total - model.done) / (bytes / seconds) / 60;
  if (left < 1) return "less than a minute left";
  return `about ${left > 90 ? `${Math.round(left / 60)} hours` : `${Math.round(left)} ${plural(Math.round(left), "minute")}`} left`;
}

function viewModel() {
  const model = modelState(S.service || {});
  const why = `<p class="p">This is the part that turns speech into text. It’s downloaded once, then it runs on ${where()} without the internet.</p>`;
  let html = "";
  if (model.state === "ready") {
    html = `${why}<p class="state ok">${svg("check")}${esc(model.name)} is on ${where()}.</p>`;
    say("The speech model is ready");
  } else if (model.state === "downloading" || model.state === "loading") {
    const whole = model.state === "loading";
    const percent = whole ? 100 : model.percent;
    const left = whole ? "" : timeLeft(model);
    const detail = whole ? "Downloaded. Getting it ready." : `${sizeLabel(model.done) || "Starting"}${model.total ? ` of ${sizeLabel(model.total)}` : ""}${left ? `, ${left}` : ""}`;
    html = `${why}<div class="fetch"><span class="fetch-n">${percent}%</span><span class="meter" role="progressbar" aria-label="Speech model download" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${percent}"><i style="width:${percent}%"></i></span><span class="s">${esc(detail)}</span></div>
      <p class="p dim">The other steps don’t need it. Carry on, and it keeps downloading.</p>`;
    say(whole ? "Downloaded. Getting the speech model ready" : "Downloading the speech model");
  } else {
    const failed = model.state === "failed";
    html = `${why}${failed ? `<p class="state err">Couldn’t download it. ${esc(model.error)}.</p>` : ""}
      <div class="acts"><button type="button" class="btn pri" data-action="model-download" data-focus="download"${S.modelAsked ? " disabled" : ""}>${failed ? "Try again" : `Download ${esc(model.name)}`}</button>${model.size ? `<span class="dim">${esc(model.size)}</span>` : ""}</div>`;
    if (failed) say(`Couldn’t download the speech model. ${model.error}`);
  }
  paint("step-main", html);
}

/* ---------- permissions ---------- */

const ACCESS = {
  input_monitoring: ["Input Monitoring", "To hear the talk key while you’re in another app", "Privacy_ListenEvent"],
  accessibility: ["Accessibility", "To paste your words at your cursor", "Privacy_Accessibility"],
  microphone: ["Microphone", "To hear you while you hold the key", "Privacy_Microphone"],
};
const PRIVACY = "x-apple.systempreferences:com.apple.preference.security?";

function viewAccess() {
  const access = S.setup?.access || [];
  const row = (label, detail, control) => `<div class="fr"><span><b>${esc(label)}</b><span class="s">${detail}</span></span>${control}</div>`;
  const allowed = '<span class="v ok">Allowed</span>';
  if (mac()) {
    const rows = access.map((item) => {
      const [label, detail, pane] = ACCESS[item.key] || [item.key, "", ""];
      if (item.state === "allowed") return row(label, esc(detail), allowed);
      if (item.state === "unasked") return row(label, "macOS asks the first time Talkies listens", '<button type="button" class="btn" data-action="setup-step" data-step="microphone">Test it</button>');
      return row(label, esc(detail), `<a class="btn" href="${PRIVACY}${pane}" data-focus="access-${item.key}" aria-label="Open ${esc(label)} settings">Open Settings</a>`);
    });
    const listening = access.find((item) => item.key === "input_monitoring");
    let restart = "";
    if (S.setup?.talk_key?.needs_restart) {
      restart = `<div class="aside-row"><p>Everything is allowed, but macOS won’t let Talkies hear keys until it starts again.</p>${restartButton(true)}</div>`;
    } else if (listening?.state === "needed") {
      restart = `<div class="aside-row"><p>Turned Input Monitoring on and it still isn’t ticked? macOS sometimes only tells an app when it starts.</p>${restartButton(false)}</div>`;
    }
    paint("step-main", `<p class="p">macOS keeps these for you to turn on. Each button opens the right list: switch on Talkies there, and it’s ticked here a moment later.</p><div class="plain">${rows.join("")}</div>${restart}`);
  } else {
    const rows = access.map((item) => {
      if (item.key === "keyboards") {
        if (item.state === "allowed") return row("Hearing the talk key", "Talkies reads your keyboards through the input group", allowed);
        if (item.log_in_again) return row("Hearing the talk key", "You’re in the input group now. Log out and back in, and Talkies can hear the key.", '<span class="v">Log in again</span>');
        return `${row("Hearing the talk key", "On Wayland, only members of the input group can. Run this in a terminal, then log out and back in:", "<span></span>")}<div class="cmd"><code>${esc(item.command)}</code><button type="button" class="btn" data-action="setup-copy" data-text="${esc(item.command)}" data-focus="copy">Copy</button></div>`;
      }
      if (item.state === "allowed") return row("Pasting into other apps", "Allowed once, for as long as you keep it", allowed);
      const why = item.error ? `<span class="err">${esc(item.error)}</span>` : "Your desktop asks once. Choose Allow in its dialog";
      return row("Pasting into other apps", why, item.asking ? '<span class="v">Waiting for your answer</span>' : '<button type="button" class="btn" data-action="setup-paste" data-focus="paste">Ask now</button>');
    });
    paint("step-main", `<p class="p">Wayland keeps apps from hearing keys and typing into each other. Talkies needs you to allow both.</p><div class="plain">${rows.join("")}</div>
      <p class="p dim">Without them, press Ctrl + Super + Space to start and stop, and paste with Ctrl + V.</p>`);
  }
  if (stepDone("access")) say("Everything Talkies needs is allowed");
}

function restartButton(primary) {
  return `<button type="button" class="btn${primary ? " pri" : ""}" data-action="setup-restart" data-focus="restart"${S.restarting ? " disabled" : ""}>${S.restarting ? "Restarting…" : "Restart Talkies"}</button>`;
}

async function restartTalkies() {
  S.restarting = true;
  updateSetup();
  try {
    await sendJson("/api/setup/restart", "POST", {});
    // The service ends and the app starts another, which refuses this page's key: the window then
    // loads the page again by itself (keyRefused). A browser tab has to be opened again.
    let back = false;
    for (let i = 0; i < 60 && !back; i += 1) {
      await sleep(500);
      try {
        await getJson("/api/setup");
      } catch (error) {
        back = Boolean(error.body?.auth);
      }
    }
    if (!back) showToast("Talkies hasn’t started again. Quit it from the menu bar and open it", "error");
    else if (!nativeHandler()) showToast("Talkies has started again. Open this page from its menu");
  } catch (error) {
    showToast(error.message, "error");
  }
  S.restarting = false;
  if (region("setup")) updateSetup();
}

/* ---------- microphone ---------- */

function viewMicrophone() {
  const microphone = (S.setup?.access || []).find((item) => item.key === "microphone");
  const meter = S.meter || {};
  const speech = S.speech;
  // macOS shows its own question when the microphone is first opened: only after a click.
  const waiting = microphone?.state === "unasked" && !S.micAsked;
  paint("step-lead", `<p class="p">The line moves when Talkies hears you. Nothing is recorded: the sound only moves the line, and only while this step is open.</p>`);
  let state = "";
  if (waiting) state = '<div class="acts"><button type="button" class="btn pri" data-action="setup-mic" data-focus="mic">Allow the microphone</button><span class="dim">macOS asks once</span></div>';
  else if (microphone?.state === "needed") state = `<div class="aside-row"><p class="err">macOS isn’t letting Talkies use the microphone.</p><a class="btn" href="${PRIVACY}Privacy_Microphone">Open Settings</a></div>`;
  else if (meter.state === "failed") state = `<div class="aside-row"><p class="err">This microphone won’t open. Check that it’s plugged in, or choose another.</p><button type="button" class="btn" data-action="setup-mic" data-focus="mic">Try again</button></div>`;
  else if (meter.state === "resting") state = '<div class="aside-row"><p>Talkies stopped listening after three minutes.</p><button type="button" class="btn" data-action="setup-mic" data-focus="mic">Listen again</button></div>';
  else if (meter.state === "busy") state = '<p class="state">Talkies is recording. The line moves again when that’s done.</p>';
  else if (meter.silent) state = '<p class="state err">Complete silence. This microphone may be muted: check its switch, or choose another.</p>';
  else if (S.micHeard) state = `<p class="state ok">${svg("check")}Talkies hears you.</p>`;
  else if (meter.state === "listening") state = '<p class="state">Listening. Say anything.</p>';
  else state = '<p class="state">Opening the microphone…</p>';
  paint("step-state", state);
  if (S.micHeard) say("Talkies hears you");
  else if (meter.silent) say("Complete silence from this microphone");
  paint(
    "step-main",
    speech
      ? `<div class="pick"><select class="pop" data-input="speech-microphone" data-focus="microphone" aria-label="Microphone" aria-describedby="mic-why">${microphoneChoices(speech)
          .map((choice) => `<option value="${esc(choice.value)}"${choice.value === microphoneNow(speech) ? " selected" : ""}>${esc(choice.text)}</option>`)
          .join("")}</select><p class="s" id="mic-why">${esc(microphoneDetail(speech))}</p></div>`
      : "",
  );
}

// The last few seconds of the level, newest at the right, as the pill draws a dictation.
function paintWave(level) {
  S.wave = [...(S.wave || Array(WAVE_BARS).fill(0)), level].slice(-WAVE_BARS);
  const bars = region("wave")?.children;
  if (!bars?.length) return;
  // With Reduce Motion nothing travels: the bars fill from the left, a plain gauge.
  const still = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
  S.wave.forEach((value, i) => {
    bars[i].style.setProperty("--l", still ? (i / WAVE_BARS < level ? "1" : "0") : value.toFixed(2));
  });
}

/* ---------- talk key ---------- */

function viewKey() {
  const live = S.liveSetup || {};
  const talk = S.setup?.talk_key || {};
  const deaf = talk.on === false || (S.setup && !talk.works);
  paint("step-lead", `<p class="p">Hold it to talk, let go to paste. Here it only lights up: nothing is recorded.</p>`);
  paint("press", keyCaps(Boolean(live.key_down)));
  let state = "";
  if (S.keySeen) state = `<p class="state ok">${svg("check")}Talkies hears ${esc(talkKey())}.</p>`;
  else if (talk.on === false) state = `<p class="state">The talk key is turned off. Turn it on under Keys in <button type="button" class="link" data-page-link="settings">${pageLabel("settings")}</button>.</p>`;
  else if (talk.needs_restart && mac()) state = `<div class="aside-row"><p>macOS won’t let Talkies hear keys until it starts again.</p>${restartButton(true)}</div>`;
  else if (talk.needs_restart) state = '<p class="state">Talkies can read your keyboards but hears no key from them. Run <code>talkies restart</code> in a terminal.</p>';
  else if (deaf && setupSteps().some(([key]) => key === "access") && !stepDone("access")) state = `<p class="state">Talkies can’t hear keys yet. <button type="button" class="link" data-action="setup-step" data-step="access">${mac() ? "Open Permissions" : "See what’s needed"}</button></p>`;
  else state = `<p class="state">Press ${esc(talkKey())} now.</p>`;
  paint("step-state", state);
  if (S.keySeen) say(`Talkies hears ${talkKey()}`);
  const binding = S.hotkey?.binding || S.service?.hold_key || (mac() ? "Fn" : "Control_R");
  const presets = (S.hotkey?.presets || (Array.isArray(S.hotkey?.available) ? S.hotkey.available : [])).map((p) => (typeof p === "string" ? [p, p] : [p.binding, p.label || p.binding]));
  const first = binding.split("+")[0];
  const handsFree = mac()
    ? `<span class="keys">${caps([first, "space"])}</span>`
    : `<span class="keys">${caps(binding)}<span class="how">twice</span></span>`;
  paint(
    "step-main",
    `<div class="plain"><div class="fr"><span><b>Hands-free</b><span class="s">Keeps listening until you press ${esc(talkKey())} again</span></span>${handsFree}</div>
      <div class="fr keyrow"><span><b>Use another key</b><span class="s" role="status" data-region="key-state"></span></span><span class="acts">${
        presets.length
          ? `<select class="pop" data-input="setup-key" data-focus="key" aria-label="Talk key">${(presets.some(([v]) => v === binding) ? presets : [[binding, describeBinding(binding)], ...presets]).map(([v, l]) => `<option value="${esc(v)}"${v === binding ? " selected" : ""}>${esc(l)}</option>`).join("")}</select>`
          : ""
      }<button type="button" class="btn" data-action="setup-detect" data-focus="detect">Press one…</button></span></div></div>`,
  );
}

function keyCaps(lit) {
  const binding = S.hotkey?.binding || S.service?.hold_key || (mac() ? "Fn" : "Control_R");
  const name = describeBinding(binding);
  const labels = name.startsWith("the ") ? [name.slice(4)] : binding.split("+").filter(Boolean).map(keyLabel);
  return labels.map((label) => `<span class="keycap${lit ? " lit" : ""}">${esc(label)}</span>`).join("");
}

async function setTalkKey(binding) {
  try {
    const response = await sendJson("/api/hotkey", "PUT", { binding });
    S.hotkey = response.hotkey || S.hotkey;
    S.keySeen = false;
    S.keyBase = null;
    S.capture = "";
    showToast(`Talk key set to ${describeBinding(binding)}`);
    renderStatus();
  } catch (error) {
    S.capture = error.message;
  }
  updateSetup();
  paintCapture();
}

// "Press one…": the next key pressed becomes the talk key.
async function detectTalkKey(button) {
  await startCapture(button);
  const found = S.capturedKey;
  S.capturedKey = "";
  if (found && region("setup")) await setTalkKey(found);
}

/* ---------- what to keep ---------- */

function viewKeep() {
  const now = S.settings?.retention;
  if (!now) {
    paint("step-main", '<p class="p">Loading…</p>');
    return;
  }
  const until = now.preset === "custom" ? `${stepDone("keep") ? "Your own choice now is" : "Until you choose, that’s"} ${esc(keepNow(now))}.` : `You can change this any time in ${pageLabel("settings")}.`;
  paint("step-main", `<p class="p">${until}</p>${keepChoices()}<p class="p dim">${keepNote(now)}</p>`);
}

/* ---------- the rehearsal ---------- */

const speaksEnglish = () => !S.speech?.language || S.speech.language === "en" || (S.speech.language === "auto" && /^en/i.test(navigator.language || "en"));
const trialLine = () => (speaksEnglish() ? LINES[S.trial.line % LINES.length] : "Say anything you like, in your own language.");

function viewTry() {
  const trial = S.trial;
  const field = nodes.page.querySelector('[data-input="setup-try"]');
  if (field) {
    if (field.placeholder !== trialLine()) field.placeholder = trialLine();
    if (document.activeElement !== field && field.value !== trial.text) field.value = trial.text;
    grow(field);
  }
  const lit = Boolean(S.liveSetup?.key_down) || trial.phase === "listening";
  paint("step-lead", `<p class="p" id="try-line">Hold <span class="keys${lit ? " lit" : ""}">${caps(S.hotkey?.binding || S.service?.hold_key || (mac() ? "Fn" : "Control_R"))}</span> and read the line below, then let go.<span class="sr-only"> The line: ${esc(trialLine())}</span></p>`);
  paint("step-state", tryState(trial));
  paint("step-main", stepDone("try") ? tryElsewhere(trial) : "");
}

function grow(field) {
  if (!field.style || !field.scrollHeight) return;
  field.style.height = "auto";
  field.style.height = `${field.scrollHeight}px`;
}

function tryState(trial) {
  const model = modelState(S.service || {});
  const again = '<button type="button" class="btn" data-action="setup-again" data-focus="again">Try another line</button>';
  if (model.state !== "ready") {
    const how = model.state === "downloading" ? `It’s at ${model.percent}%.` : model.state === "loading" ? "It’s nearly ready." : "";
    return `<p class="state">This works once the speech model is here. ${how} ${how ? "" : '<button type="button" class="link" data-action="setup-step" data-step="model">Get the speech model</button>'}</p>`;
  }
  if (trial.phase === "listening") return '<p class="state">Listening. Let go when you’ve read it.</p>';
  if (trial.phase === "writing") return '<p class="state">Writing it down…</p>';
  if (trial.phase === "nothing" || trial.phase === "failed") {
    say(trial.phase === "nothing" ? "Talkies heard no words" : "That one didn’t work");
    return `<div class="aside-row"><p class="err">${trial.phase === "nothing" ? "Talkies heard no words. Hold the key down the whole time you talk, and check the line moves under Microphone." : "Talkies recorded you but couldn’t write it down. The recording is in History, to try again."}</p>${trial.phase === "nothing" ? '<button type="button" class="btn" data-action="setup-step" data-step="microphone">Test the microphone</button>' : ""}</div>`;
  }
  if (trial.phase === "landed" && trial.item) {
    const { raw_text: raw = "", text = "" } = trial.item;
    const diff = raw ? wordDiff(compact(raw), compact(text), { removed: true }) : null;
    say(`Your words: ${compact(text)}`);
    const heard = diff?.changed
      ? `<p class="heard">You said: ${diff.html}</p><p class="p dim">Talkies tidies as it writes. What it changed is always in History.</p>`
      : `<p class="heard">That’s what Talkies heard, word for word.</p>`;
    const hand = trial.byHand ? `<p class="p dim">Talkies couldn’t paste, so this page put the words in for you.${setupSteps().some(([key]) => key === "access") ? ' <button type="button" class="link" data-action="setup-step" data-step="access">See what’s missing</button>' : ""}</p>` : "";
    return `${heard}${hand}<div class="acts">${again}</div>`;
  }
  return "";
}

function tryElsewhere(trial) {
  const app = trial.elsewhere ? appLabel(trial.elsewhere.app_name) || "another app" : "";
  if (stepDone("elsewhere")) {
    say(app ? `It worked in ${app}` : "It works in your other apps");
    return `<div class="else"><h4>${svg("check")}${app ? `It worked in ${esc(app)}` : "It works in your other apps"}</h4><p class="p">That’s all there is to it. Talkies stays out of the way until you hold ${esc(talkKey())}.</p></div>`;
  }
  return `<div class="else"><h4>Now try it in another app</h4><p class="p">Click into a message, a document or a search box, hold ${esc(talkKey())} and talk. This page ticks it off when your words arrive.</p></div>`;
}

// The dictation just finished: into the field here, or into whichever app was in front.
async function trialFinished(id) {
  const trial = S.trial;
  let item;
  try {
    ({ item } = await getJson(`/api/transcripts/${id}`));
  } catch {
    return;
  }
  if (!item) return;
  if (!trial.here) {
    trial.phase = trial.item ? "landed" : "";
    if (item.status !== "failed" && compact(item.text)) {
      trial.elsewhere = item;
      markStep("try");
      markStep("elsewhere");
    }
    return;
  }
  if (item.status === "failed" || !compact(item.text)) {
    trial.phase = item.metadata?.recovery?.reason === "no_output" || item.status !== "failed" ? "nothing" : "failed";
    return;
  }
  trial.item = item;
  trial.phase = "landed";
  markStep("try");
  // Pasted into the field as into any app. Where that failed the words are put there anyway, and
  // the page says so.
  await sleep(PASTE_WAIT_MS);
  const field = nodes.page.querySelector('[data-input="setup-try"]');
  if (field && !field.value.trim()) {
    field.value = item.text;
    trial.text = item.text;
    trial.byHand = true;
  }
}

function followTrial(live) {
  const trial = S.trial;
  if (trial.latest === null && live.latest !== undefined) trial.latest = live.latest;
  if (live.recording === "dictation") {
    if (trial.phase !== "listening") {
      trial.phase = "listening";
      trial.byHand = false;
      trial.idleAt = 0;
      trial.here = typeof document.hasFocus !== "function" || document.hasFocus();
      if (trial.here) nodes.page.querySelector('[data-input="setup-try"]')?.focus();
    }
  } else if (live.busy) {
    if (trial.phase === "listening") trial.phase = "writing";
  } else if (live.latest !== undefined && trial.latest !== null && live.latest > trial.latest) {
    trial.latest = live.latest;
    // Missed the recording itself (a very short one): who has the focus now says where it went.
    if (!["listening", "writing"].includes(trial.phase)) trial.here = typeof document.hasFocus !== "function" || document.hasFocus();
    return trialFinished(live.latest);
  } else if (trial.phase === "listening" || trial.phase === "writing") {
    trial.idleAt ||= Date.now();
    if (Date.now() - trial.idleAt > NOTHING_HEARD_MS) trial.phase = trial.here ? "nothing" : trial.item ? "landed" : "";
  }
  return null;
}

/* ---------- the live parts ---------- */

let setupTimer = null;

// What to ask for now; null while nothing on screen needs it.
function setupWants() {
  if (S.offline || document.hidden || !region("setup")) return null;
  if (S.step === "microphone") {
    const microphone = (S.setup?.access || []).find((item) => item.key === "microphone");
    if (microphone?.state === "needed" || (microphone?.state === "unasked" && !S.micAsked)) return null;
    if (S.meter?.state === "resting" || S.meter?.state === "failed") return null;
    return { meter: true };
  }
  if (S.step === "key") return { key: true };
  if (S.step === "try") return { words: true };
  return null;
}

function watchSetup() {
  if (setupTimer === null && region("setup")) setupTimer = window.setTimeout(setupTick, LIVE_MS[S.step] || 500);
}

async function setupTick() {
  setupTimer = null;
  if (!region("setup")) {
    leaveSetup();
    return;
  }
  const wants = setupWants();
  const step = S.step;
  if (!wants?.meter) stopMeter();
  if (wants) {
    try {
      S.metering = Boolean(wants.meter);
      const live = await sendJson("/api/setup/live", "POST", wants);
      if (step === S.step && region("setup")) await setupLive(live);
    } catch {
      /* the health check reports the outage */
    }
  }
  if (!document.hidden && !S.offline && Date.now() - (S.setupAt || 0) > SETUP_STATUS_MS) {
    await loadSetup();
    if (region("setup")) updateSetup();
  }
  watchSetup();
}

async function setupLive(live) {
  S.liveSetup = live;
  if (S.step === "microphone" && live.meter) {
    S.meter = live.meter;
    paintWave(live.meter.level || 0);
    if (live.meter.heard && !S.micHeard) {
      S.micHeard = true;
      markStep("microphone");
    }
  } else if (S.step === "key") {
    S.keyBase ??= live.key_presses || 0;
    if (live.key_down || live.key_presses > S.keyBase) {
      S.keySeen = true;
      markStep("key");
    }
  } else if (S.step === "try") {
    await followTrial(live);
  }
  if (region("setup")) updateSetup();
}

// The microphone is let go of at once, not when the service notices nobody asked.
function stopMeter() {
  if (!S.metering) return;
  S.metering = false;
  sendJson("/api/setup/live", "POST", {}).catch(() => {});
}

function leaveSetup() {
  stopMeter();
  if (setupTimer !== null) window.clearTimeout(setupTimer);
  setupTimer = null;
}

/* ---------- moving about ---------- */

function markStep(step) {
  if (!S.setup || S.setup.steps.includes(step)) return;
  S.setup.steps.push(step);
  sendJson("/api/setup", "POST", { step }).catch(() => {});
}

function openStep(step, { focus = "title" } = {}) {
  S.step = step;
  S.keep.ask = null;
  S.liveSetup = null;
  if (step === "microphone") Object.assign(S, { meter: null, wave: null, micHeard: false });
  if (step === "key") Object.assign(S, { keyBase: null, keySeen: false, capture: "" });
  if (step === "try") S.trial = { ...NO_TRIAL, line: S.trial?.line || 0, text: S.trial?.text || "", item: S.trial?.item || null, phase: S.trial?.item ? "landed" : "", elsewhere: S.trial?.elsewhere || null };
  if (step !== "microphone") stopMeter();
  drawSetup();
  updateSetup();
  if (setupTimer !== null) window.clearTimeout(setupTimer);
  setupTimer = null;
  watchSetup();
  // The field, ready to be dictated into; else where the keyboard was, or the new step's title.
  if (step === "try") nodes.page.querySelector('[data-input="setup-try"]')?.focus();
  else if (focus === "title") region("step-title")?.focus();
  else nodes.page.querySelector(`[data-focus="step-${step}"]`)?.focus();
}

async function endSetup() {
  leaveSetup();
  S.setupOpen = false;
  if (S.setup) S.setup.state = "done";
  nodes.scroller.scrollTop = 0;
  mountPage();
  renderHeader();
  renderStatus();
  try {
    await sendJson("/api/setup", "POST", { state: "done" });
  } catch (error) {
    showToast(error.message, "error");
  }
  S.insights.clear();
  await load("home");
}

async function setupAction(action, target) {
  switch (action) {
    case "setup-step":
      // Pressed in the list it stays where it was pressed; from inside a step it moves on there.
      openStep(target.dataset.step, { focus: target.dataset.focus ? "list" : "title" });
      break;
    case "setup-open":
      S.setupOpen = true;
      S.step = target.dataset.step || "";
      if (S.page === "home") mountPage();
      else go("home");
      break;
    case "setup-next":
      openStep(nextStep(S.step));
      break;
    case "setup-leave":
    case "setup-done":
      await endSetup();
      break;
    case "setup-mic":
      S.micAsked = true;
      S.meter = null;
      await sendJson("/api/setup/live", "POST", {}).catch(() => {}); // a rested meter starts afresh
      updateSetup();
      break;
    case "setup-restart":
      await restartTalkies();
      break;
    case "setup-paste":
      try {
        await sendJson("/api/setup/paste", "POST", {});
        await loadSetup();
      } catch (error) {
        showToast(error.message, "error");
      }
      updateSetup();
      break;
    case "setup-copy":
      try {
        await navigator.clipboard.writeText(target.dataset.text);
        showToast("Copied");
      } catch {
        showToast("Select the command and copy it", "error");
      }
      break;
    case "setup-detect":
      await detectTalkKey(target);
      break;
    case "setup-again": {
      const field = nodes.page.querySelector('[data-input="setup-try"]');
      S.trial = { ...NO_TRIAL, latest: S.trial.latest, line: S.trial.line + 1, elsewhere: S.trial.elsewhere };
      if (field) field.value = "";
      updateSetup();
      field?.focus();
      break;
    }
    default:
      return false;
  }
  return true;
}
