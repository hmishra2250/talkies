"use strict";

/* Setting up: Home's first page. A list of steps beside the one that is open; any can be opened
   at any time, and Continue goes to the next one not done. What each step shows is looked up
   (/api/setup, /api/health), so a permission given in System Settings ticks itself here.

   While the microphone, talk key or rehearsal step is on screen the page asks /api/setup/live
   several times a second: that is what keeps the microphone's level coming, and what makes the
   talk key light its keycap instead of recording. Leaving the step ends both. */

const LIVE_MS = { microphone: 90, key: 90, try: 200, pace: 200 };
const SETUP_STATUS_MS = 2000;
const SETUP_SAVE_MS = 8000;
const NOTHING_HEARD_MS = 2000;
const PASTE_WAIT_MS = 700;
const KEY_WAIT_MS = 12000; // on the rehearsal with no key seen: long enough to have read the line
const STILL_THERE = 19; // looks, half a second apart: a service still answering then isn’t restarting
const WAVE_BARS = 44;

// Read aloud in the rehearsal. Each shows one thing Talkies does with what it hears.
const LINES_THAT_TURN = 2; // the first of them, which have a change of mind
const LINES = [
  "Um, can we, like, move lunch to one? Actually no, let’s say one thirty.",
  "Um, let’s meet on Tuesday, no, Wednesday at four.",
  "Are we still on for tonight, question mark",
  "Please review this function for bugs and add a test for the empty input.",
  "Thanks for meeting today. Please send the revised draft by Friday.",
];

const NO_TRIAL = { phase: "", latest: null, here: true, item: null, did: null, text: "", line: 0, elsewhere: null, byHand: false, idleAt: 0, before: "", presses: null, since: 0, attempt: 0, pastedHere: null };

// true: setup is on Home. false: the usual Home. null: not known yet.
function settingUp() {
  if (S.setupOpen) return true;
  if (S.setup === undefined || S.count === null) return null;
  const state = S.setup?.state;
  if (state) return state === "started";
  const data = S.insights.get(7);
  return data ? !data.first_day && !S.count : null;
}

let setupRead = 0;
async function loadSetup() {
  // The focus refresh after System Settings can overtake an older background poll.
  const read = ++setupRead;
  try {
    const fresh = await getJson("/api/setup");
    if (read !== setupRead) return;
    if (S.micAsked && fresh.access?.some(row => row.key === "microphone" && row.state === "unasked")
        && S.setup?.access?.some(row => row.key === "microphone" && row.state !== "unasked")) {
      S.micAsked = false;
      S.micHeard = false;
    }
    S.setup = fresh;
    S.setup.steps ||= [];
    S.setup.access ||= [];
    if (S.setup.starting_again) noteStarting(true);
  } catch {
    if (read !== setupRead) return;
    S.setup ||= null;
    S.setupAt = Date.now();
    renderStatus();
    return false;
  }
  S.setupAt = Date.now();
  renderStatus(); // health can arrive before setup, or a permission can change between polls
  return true;
}

// Read actual access even on a Mac that has years of history or a completed setup.
// A disabled talk key is a preference. Don't prompt someone to repair it on every launch.
function setupBlocker() {
  if (!S.setup || S.offline) return "";
  if (dictationAccess().length || S.service?.needs_restart || S.setup.talk_key?.needs_restart) return "access";
  if (["missing", "failed"].includes(modelState(S.service || {}).state)) return "model";
  if (S.setup.talk_key?.on && S.setup.talk_key.works === false) return "key";
  return "";
}

// A "pasted" record only means the command was sent. A copy or manual paste can rescue the
// words, but neither proves Talkies can type in the destination.
function pasteChecked() {
  const trial = S.step === "pace" ? S.rehearsal : S.trial;
  return Boolean(trial?.elsewhere?.status === "pasted" && trial.externalConfirmed != null
    && trial.externalConfirmed === trial.elsewhere.id
    && !trial.copied && !trial.externalHelp && !["listening", "writing"].includes(trial.phase));
}

function pendingCheck() {
  if (!S.setup || S.offline || !stepDone("model")) return "model";
  if (!stepDone("access")) return "access";
  if (!stepDone("microphone")) return "microphone";
  if (!stepDone("key")) return "key";
  return pasteChecked() ? "" : "try";
}

/* ---------- the steps ---------- */

function setupSteps() {
  const access = S.setup?.access || [];
  const steps = [["model", "Speech model"]];
  if (access.length) steps.push(["access", mac() ? "Permissions" : "Keyboard and pasting"]);
  steps.push(["microphone", "Microphone"], ["key", "Talk key"]);
  if (!S.repair) steps.push(["keep", "What to keep"], ["assistants", "Connect your assistants"]);
  steps.push(["try", "Try it"]);
  if (!S.repair) steps.push(["pace", "Typing and talking"]);
  return steps;
}

function stepDone(key) {
  const service = S.service || {};
  if (key === "model") return modelState(service).usable;
  if (key === "access") return !S.setup?.talk_key?.needs_restart && !(S.setup?.access || []).some(lacking);
  if (key === "assistants") return assistantsHere().some(isConnected);
  if (key === "microphone" && (S.setup?.access || []).some((item) => item.key === "microphone" && lacking(item))) return false;
  if (key === "key" && (keyIsDeaf() || S.setup?.talk_key?.needs_restart)) return false;
  if (S.recheck && key === "microphone") return Boolean(S.micHeard);
  if (S.recheck && key === "key") return Boolean(S.keySeen);
  if (S.recheck && key === "try") return S.trial?.phase === "landed" || Boolean(S.trial?.elsewhere?.text);
  return Boolean(S.setup?.steps.includes(key));
}

// Left undone, these leave nothing of Talkies' own unready.
const OPTIONAL = new Set(["assistants", "pace"]);

// Permission still needs a decision, or is allowed for some apps only.
const lacking = (item) => item.state !== "allowed";
const onlyMicLeft = (access = []) => access.some((item) => item.key === "microphone" && item.state === "unasked")
  && !access.some((item) => item.key !== "microphone" && lacking(item));

function nextStep(after = "") {
  if (after === "model" && S.recheck && S.setup?.access?.length) return "access";
  // The last is only for who opens it; the assistants are passed by when none is known to be here.
  const keys = setupSteps().map(([key]) => key).filter((key) => key !== "pace" && (key !== "assistants" || assistantsHere().length));
  const from = keys.indexOf(after) + 1;
  return [...keys.slice(from), ...keys.slice(0, from)].find((key) => key !== after && !stepDone(key)) || "try";
}

// The few words under a step's name: where it has got to, seen without opening it.
function stepStatus(key) {
  const service = S.service || {};
  if (key === "model") {
    const model = modelState(service);
    if (model.state === "checking") return ["Waiting for Talkies"];
    if (S.step === "model" && pendingSetupModel() && !fetchingModel()) return ["Waiting for confirmation"];
    if (model.state === "ready") return [`Ready on ${where()}`];
    if (model.state === "downloading") return [`Downloading, ${model.percent}%`];
    if (model.state === "loading") return ["Getting it ready"];
    if (model.state === "failed") return [model.loadFailed ? "Couldn’t load the model" : "The download stopped", "err"];
    if (availableCachedModels(S.speech).length) return ["Available offline"];
    return [model.size ? `${model.size} to download` : "To download"];
  }
  if (key === "access") {
    const access = S.setup?.access || [];
    const left = access.filter(lacking).length;
    if (onlyMicLeft(access)) return ["Microphone access not requested"];
    if (!left) return [S.setup.starting_again ? "Starting again" : S.setup.talk_key?.needs_restart ? "Talkies needs a restart" : "Allowed"];
    return [`${left} of ${access.length} still needed`];
  }
  if (key === "microphone") {
    const microphone = (S.setup?.access || []).find((item) => item.key === "microphone");
    if (microphone?.state === "unasked") return ["Allow and test it"];
    if (microphone && lacking(microphone)) return ["Microphone access needed", "err"];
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
    return [now.preset === "everything" ? (Number(now.words) > 0 ? "Audio until deleted" : "Everything") : now.preset === "text_only" ? "Only the text" : `Text, and audio for ${keepSpan(now.days)}`];
  }
  if (key === "assistants") return [assistantsStatus()];
  if (key === "pace") return [stepDone("pace") ? `You type ${typingNow()} words a minute` : "Optional, 40 seconds"];
  if (S.trial?.elsewhere && S.trial.externalConfirmed !== S.trial.elsewhere.id) return ["Check the other app"];
  return [pasteChecked() ? "Paste confirmed" : stepDone("try") ? "Now try another app" : "Your first dictation"];
}

/* ---------- drawing ---------- */

function mountSetup() {
  if (!S.setupOpen && S.setup && !S.setup.state) {
    S.firstSetup = true;
    S.setup.state = "started"; // from now on it is setup's page until it is finished or skipped
    sendJson("/api/setup", "POST", { state: "started" }).catch(() => {});
  }
  if (!S.step || !setupSteps().some(([key]) => key === S.step)) {
    // Reinstalling over an existing profile should start on a quiet review, even if the model
    // is cached and all permissions are already granted. Never open the meter on launch.
    const first = nextStep();
    if ((S.count && !S.setup?.steps?.length) || first === "microphone") S.recheck = true;
    S.step = S.recheck ? "model" : first;
  }
  S.trial ||= { ...NO_TRIAL };
  S.pace ||= { ...NO_PACE };
  drawSetup();
  updateSetup();
  watchSetup();
  if (!S.speech) loadSpeech().then(() => region("setup") && updateSetup());
  if (!S.repair) loadConnections().then(() => region("setup") && updateSetup());
}

const setupShape = () => JSON.stringify([setupSteps(), S.step, Boolean(S.setupOpen)]);

function drawSetup() {
  S.setupShape = setupShape();
  const intro = S.repair
    ? "Check permissions, test your microphone and key, then try pasting in a blank document. Your history and settings stay in place."
    : `Hold a key, talk, and your words are typed wherever your cursor is. Speech becomes text on ${where()}, with no account, and Talkies never uploads the recording.`;
  nodes.page.innerHTML = `<div class="head setup-head"><div><h2 class="big">${S.repair ? "Check dictation" : "Welcome to Talkies"}</h2>
      <p class="lead">${intro}</p></div>
      <button type="button" class="link leave" data-action="setup-leave">${S.setupOpen ? "Close setup" : "Skip setup"}</button></div>
    <ol class="setup" data-region="setup">${setupSteps()
      .map(([key, label]) => {
        const open = key === S.step;
        return `<li><button type="button" class="step-b" data-action="setup-step" data-step="${key}" data-focus="step-${key}" aria-expanded="${open}"${open ? ' aria-controls="setup-pane"' : ""}><span data-region="tick-${key}"></span><span class="step-n"><b>${label}</b><span class="s" data-region="status-${key}"></span></span></button>${open ? `<section class="det pane" id="setup-pane" aria-labelledby="step-title">${stepFrame(key)}</section>` : ""}</li>`;
      })
      .join("")}</ol>
    ${S.repair ? "" : `<p class="note setup-move">${MOVE_LINE}</p>`}
    <p class="sr-only" role="status" data-region="setup-say"></p>`;
}

const STEP_TITLES = {
  model: "Get the speech model",
  access: "Allow dictation access",
  microphone: "Say something",
  key: "Press your talk key",
  keep: "What should Talkies keep?",
  assistants: "Connect your assistants",
  try: "Read this out loud",
  pace: "Type this line",
};

// The open step: a title, the parts that change as regions of their own, and its way on.
function stepFrame(key) {
  const parts = {
    model: '<div data-region="step-main"></div>',
    access: '<div data-region="step-main"></div>',
    microphone: `<div data-region="step-lead"></div><div class="wave" data-region="wave" aria-hidden="true">${"<i></i>".repeat(WAVE_BARS)}</div><div data-region="step-state"></div><div data-region="step-main"></div>`,
    key: '<div data-region="step-lead"></div><div class="press"><span class="press-k" data-region="press"></span><div data-region="step-state"></div></div><div data-region="step-main"></div>',
    keep: '<div data-region="step-main"></div>',
    assistants: '<div data-region="step-main"></div>',
    try: `<div data-region="step-lead"></div><textarea class="rehearse" data-input="setup-try" rows="2" aria-label="Your first dictation lands here" aria-describedby="try-line" spellcheck="false"></textarea><div data-region="step-state"></div><div data-region="step-main"></div>`,
    pace: paceFrame(),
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
  const leave = nodes.page.querySelector('[data-action="setup-leave"]');
  if (leave) leave.disabled = endingSetup;
  for (const [key] of setupSteps()) {
    const done = key === "try" ? !pendingCheck() : stepDone(key);
    paint(`tick-${key}`, `<span class="tick${done ? " done" : ""}">${done ? svg("check") : ""}</span><span class="sr-only">${done ? "Done:" : ""}</span>`);
    const [text, tone = ""] = stepStatus(key);
    paint(`status-${key}`, `<span class="${tone}">${esc(text)}</span>`);
  }
  STEP_VIEWS[S.step]();
  paint("step-on", stepOn());
  // Meter samples arrive many times a second. Only sync the native sidebar when a check changes.
  const check = pendingCheck();
  if (S.setupCheck !== check) {
    S.setupCheck = check;
    renderStatus();
  }
}

// What going on without this step means.
const WITHOUT = {
  model: "You can set up your microphone and talk key first.",
  microphone: "You can go on without this test.",
  key: "You can go on without this test.",
  keep: "Until you choose, it stays as it says here.",
  assistants: "You can do it at any time in Connections.",
};

// What each permission is for, as what doesn't work without it.
const CANNOT = { input_monitoring: "hear your key", keyboards: "hear your key", accessibility: "write for you", paste: "write for you", microphone: "hear what you say" };

function without() {
  if (S.step !== "access") return S.step === "key" && keyIsDeaf() ? "" : WITHOUT[S.step] || "";
  const left = (S.setup?.access || []).filter(lacking).map((item) => CANNOT[item.key]).filter(Boolean);
  // All allowed, and Talkies has only to start again: it is told of neither yet.
  const cannot = left.length ? left : ["hear your key", "write for you"];
  return `Until then, Talkies can’t ${[cannot.slice(0, -1).join(", "), cannot.at(-1)].filter(Boolean).join(" or ")}.`;
}

function stepOn() {
  // Confirm or cancel this choice before continuing with a different installed model.
  if (S.step === "model" && pendingSetupModel() && !fetchingModel()) return "";
  if (S.step === "access" && onlyMicLeft(S.setup.access) && !S.setup.talk_key?.needs_restart) {
    return '<button type="button" class="btn pri" data-action="setup-next" data-focus="on">Continue to microphone</button>';
  }
  if (S.step === "try") {
    const check = pendingCheck();
    const label = setupSteps().find(([key]) => key === check)?.[1];
    const review = check && check !== "try" && label
      ? `<button type="button" class="btn pri" data-action="setup-step" data-step="${check}">Check ${label.toLowerCase()}</button>` : "";
    const pace = !S.repair && stepDone("try") && !stepDone("pace") ? '<button type="button" class="btn" data-action="setup-step" data-step="pace">Compare your typing and talking</button>' : "";
    return `${review}<button type="button" class="btn${check ? "" : " pri"}" data-action="setup-done" data-focus="on"${endingSetup ? " disabled" : ""}>${endingSetup ? "Saving…" : check ? "Finish later" : "Go to Home"}</button>${pace}`;
  }
  // Aqua once the step has what it needs; until then going on is there, but quieter. A model
  // being downloaded needs nothing more from anyone.
  const done = (S.step === "pace" ? S.pace.spoken > 0 : stepDone(S.step)) || (S.step === "assistants" && noAssistants()) || (S.step === "model" && ["downloading", "loading"].includes(modelState(S.service || {}).state));
  const [action, label] = S.step === "pace" ? ["setup-done", "Go to Home"] : ["setup-next", done ? "Continue" : "Do this later"];
  return `<button type="button" class="btn${done ? " pri" : ""}" data-action="${action}" data-focus="on"${endingSetup ? " disabled" : ""}>${endingSetup ? "Saving…" : label}</button>${!done && without() ? `<span class="dim">${without()}</span>` : ""}`;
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
  assistants: viewAssistants,
  try: viewTry,
  pace: viewPace,
};

/* ---------- speech model ---------- */

function pendingSetupModel() {
  const change = S.speechPending;
  if (!change || !S.speech || change.key === "meeting_model") return null;
  const choices = change.key === "language" ? S.speech.languages : S.speech.models;
  const choice = choices?.find((item) => item.value === change.value);
  return choice && speechNeeds(S.speech, change) ? { ...change, choice } : null;
}

function modelState(service) {
  const download = service.model_download_for === "meetings" ? {} : service.model_download || {};
  const fetching = ["downloading", "loading"].includes(download.state);
  const percent = Math.max(0, Math.min(100, Number(download.percent) || 0));
  const known = Object.keys(service).length > 0;
  // An optional upgrade can fail while dictation still works with the installed model.
  const target = service.model_upgrade || service.model_needed;
  const failed = download.state === "failed" && (!download.model || !target || download.model === target);
  const usable = known && service.model_ready !== false && ((!failed && !fetching) || Boolean(service.model_upgrade));
  return {
    state: !known ? "checking" : fetching ? download.state : usable ? "ready" : failed ? "failed" : "missing",
    usable,
    failed,
    loadFailed: failed && download.load_failed,
    target: modelName((fetching && download.model) || target || download.model) || "The speech model",
    name: modelName(usable ? service.model || target : target || download.model) || "The speech model",
    size: sizeLabel((fetching && download.total) || service.model_size || (failed && download.total)),
    percent,
    done: Number(download.done) || 0,
    total: Number(download.total) || 0,
    error: String(download.error || "Something went wrong").replace(/\.$/, ""),
  };
}

const fetchingModel = () => ["downloading", "loading"].includes(S.service?.model_download?.state);

// How long is left, from how fast it has come since this page began to watch: said in minutes,
// and only once there is enough to go on.
function downloadLeft(model) {
  const now = Date.now();
  if (!S.fetched || S.fetched.model !== model.target || S.fetched.done > model.done) S.fetched = { at: now, done: model.done, model: model.target };
  const seconds = (now - S.fetched.at) / 1000;
  const bytes = model.done - S.fetched.done;
  if (seconds < 6 || bytes < 1e6 || !model.total) return "";
  const left = (model.total - model.done) / (bytes / seconds) / 60;
  if (left < 1) return "less than a minute left";
  return `about ${left > 90 ? `${Math.round(left / 60)} hours` : `${Math.round(left)} ${plural(Math.round(left), "minute")}`} left`;
}

// The same choices as in the speech settings. Until a download is confirmed the old
// language still applies, so its models aren't offered for the new language.
function setupModelChoices(pending) {
  const { languages = [], models = [], language, model } = S.speech || {};
  if (S.speechError) return '<div class="aside-row"><p>Couldn’t check your language and model choices.</p><button type="button" class="btn" data-action="speech-retry">Try again</button></div>';
  const pick = (key, label, choices, saved) => {
    if (!choices.length) return "";
    const current = pending?.key === key ? pending.value : saved;
    const options = choices.map((choice) => {
      const extra = key === "model" && choice.value !== "auto" ? (choice.downloaded ? "installed" : sizeLabel(choice.size)) : "";
      return `<option value="${esc(choice.value)}"${current === choice.value ? " selected" : ""}>${esc(choice.label)}${extra ? ` · ${esc(extra)}` : ""}</option>`;
    });
    return `<label><b>${label}</b><select class="pop" data-input="speech-${key}" data-focus="setup-${key}"${S.modelAsked ? " disabled" : ""}>${options.join("")}</select></label>`;
  };
  const select = pick("language", "Language", languages, language)
    + (pending?.key === "language" ? "" : pick("model", "Speech model", models.filter((m) => m.speaks), model));
  const selected = !pending && models.find(choice => choice.value === model);
  const detail = speechModelDetail(selected);
  return select ? `<div class="model-pick">${select}</div>${detail ? `<p class="p dim">${esc(detail.trim())}</p>` : ""}` : "";
}

function viewModel() {
  const service = S.service || {};
  const model = modelState(service);
  const busy = ["downloading", "loading"].includes(model.state);
  const meeting = service.model_download_for === "meetings" && fetchingModel();
  const pending = pendingSetupModel();
  const choice = pending?.choice;
  const name = choice?.needs || choice?.label || model.target;
  const size = choice ? sizeLabel(choice.size) : model.size;
  const title = busy ? "Preparing your speech model" : model.usable && !pending ? "Your speech model" : STEP_TITLES.model;
  paint("step-title", title);
  const cached = !meeting && !pending ? cachedModelChoices(S.speech) : "";
  const why = model.usable && !pending
    ? `<p class="p">Talkies can turn speech into text offline on ${where()}. You can change your language or model here.</p>`
    : cached ? '<p class="p">Choose a model already on this computer or download a different one. Both work offline.</p>'
    : `<p class="p">${S.speech?.languages?.length ? "Choose the language you’ll speak. " : ""}After a one-time download, Talkies turns speech into text on ${where()}, even offline.</p>`;
  let html = "";
  if (model.state === "checking" || (S.setupSavingSpeech && !busy)) {
    html = `<p class="state">${S.setupSavingSpeech ? "Applying your choice…" : "Checking the speech model. Waiting for Talkies to answer."}</p>`;
    say(S.setupSavingSpeech ? "Applying your choice" : "Checking the speech model");
  } else if (busy) {
    const whole = model.state === "loading";
    const percent = whole ? 100 : model.percent;
    const left = whole ? "" : downloadLeft(model);
    const detail = whole ? "Downloaded. Getting it ready." : `${sizeLabel(model.done) || "Starting"}${model.total ? ` of ${sizeLabel(model.total)}` : ""}${left ? `, ${left}` : ""}${largerCopy(service.model_download)}`;
    html = `<p class="p">${whole ? "Loading" : "Downloading"} ${esc(model.target)} on ${where()}.</p>
      <div class="fetch"><span class="fetch-n">${percent}%</span><span class="meter" role="progressbar" aria-label="Speech model download" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${percent}" aria-valuetext="${esc(detail)}"><i style="width:${percent}%"></i></span><span class="s">${esc(detail)}</span></div>
      <p class="p dim">${model.usable ? `You can keep dictating with ${esc(model.name)} in the meantime.` : "Continue with setup while this runs in the background. You’ll need the model for “Try it”."}</p>`;
    say(whole ? "Downloaded. Getting the speech model ready" : "Downloading the speech model");
  } else {
    const failed = !pending && model.failed;
    const refused = !pending && S.modelRefused.replace(/\.$/, "");
    const problem = refused || (failed ? `${model.loadFailed ? "Downloaded, but couldn’t load" : "Couldn’t download"} ${name}. ${model.error}` : "");
    const ready = model.usable && !pending;
    const action = pending || !ready || service.model_upgrade || failed;
    html = why + (meeting ? "" : setupModelChoices(pending));
    html += cached;
    if (!meeting && !pending) html += speechModelSuggestions(S.speech, true);
    if (ready) html += `<p class="state ok">${svg("check")}Downloaded. ${esc(model.name)} is ready on ${where()}.</p>`;
    else if (pending && model.usable) html += `<p class="p dim">Currently using ${esc(model.name)}. It stays available while your new model is prepared.</p>`;
    if (meeting) {
      html += '<p class="state">A meeting model is downloading. You can choose another model when it finishes.</p>';
    } else if (action) {
      // What comes after it in the same download, said before it is asked for.
      const also = !pending && !ready ? service.model_also : null;
      const detail = model.loadFailed && !pending ? "Try loading the files already here." : speechModelDetail(choice).trim()
        || (/^Parakeet v3$/i.test(name) ? "Supports 25 European languages. For Hindi or Hinglish, choose Hindi." :
          also ? `For English dictation, and ready first. Then ${also.label}${also.size ? `, ${sizeLabel(also.size)},` : ""} downloads for meetings and voice notes.` :
          /^Qwen3-ASR/i.test(name) ? "For Hindi, English or both in one sentence. Also installs PyTorch if needed." : "");
      const label = pending ? "Download and use" : failed ? "Try again" : ready ? "Download upgrade" : "Download";
      html += `<div class="model-offer"><div><b>${ready ? "Optional upgrade · " : ""}${esc(name)}</b>${size && (!model.loadFailed || pending) ? `<span>${esc(size)}</span>` : ""}</div>${detail ? `<p class="p">${esc(detail)}</p>` : ""}</div>
        ${problem ? `<p class="state err">${esc(problem)}.</p>` : ""}
        <div class="acts"><button type="button" class="btn${ready ? "" : " pri"}" data-action="${pending ? "speech-confirm" : "model-download"}" data-focus="download"${S.modelAsked ? " disabled" : ""}>${label}</button>${pending ? '<button type="button" class="btn" data-action="speech-cancel">Cancel</button>' : ""}</div>`;
    }
    say(S.modelAsked ? "" : problem || (pending ? speechNeeds(S.speech, pending) : ready ? "The speech model is ready" : ""));
  }
  paint("step-main", html);
}

/* ---------- permissions ---------- */

const ACCESS = {
  input_monitoring: ["Input Monitoring", "Detect your talk key in other apps.", "Privacy_ListenEvent"],
  accessibility: ["Accessibility", "Handle the talk key and paste text.", "Privacy_Accessibility"],
  microphone: ["Microphone", "Hear your voice while you dictate.", "Privacy_Microphone"],
};
const PRIVACY = "x-apple.systempreferences:com.apple.preference.security?";

// Reuse the same permission rows during first run and on top of any working page.
// A status update never starts setup, opens a device or takes the user out of a draft.
const accessSheet = document.querySelector("#access-sheet");
let accessBefore = null;
let accessReport = null;

// Native windows host the page below the toolbar and beside the sidebar. The shell
// measures those insets again when the web view resizes or its zoom changes.
function accessInsets(left, top) {
  if (!accessSheet.open || !Number.isFinite(left) || !Number.isFinite(top)) return;
  accessSheet.style.setProperty("--access-left", `${Math.max(0, left)}px`);
  accessSheet.style.setProperty("--access-top", `${Math.max(0, top)}px`);
}

window.addEventListener("resize", () => {
  if (accessSheet.open) nativePost({ accessSheet: true });
});

function drawAccessSheet() {
  const missing = dictationAccess();
  const restart = S.setup?.talk_key?.needs_restart || S.service?.needs_restart;
  const ready = !missing.length && !restart && !S.offline && !S.setup?.starting_again;
  const access = new Map((S.setup?.access || []).map(row => [row.key, row]));
  for (const item of missing) access.set(item.key, item);
  const status = startingAgain()?.line || (S.offline ? "Reconnect to Talkies to check access." : "");
  if (accessReport && (status || restart || ready || accessReport.snapshot !== JSON.stringify(missing))) accessReport = null;
  const title = status ? "Checking access" : ready ? "Access is ready" : "Dictation access";
  const body = status ? `<p class="lead">${esc(status)}</p>` : accessMarkup([...access.values()], true);
  draw(accessSheet, `<div class="access-top"><h2 id="access-title" data-focus="access-title" tabindex="-1" autofocus>${title}</h2>
    <button type="button" class="access-close" aria-label="Close" data-action="access-close">${svg("x")}</button></div>
    ${body}${ready ? '<div class="acts sheet-end"><button type="button" class="btn pri" data-action="access-close">Done</button></div>' : ""}`, { now: true });
}

accessSheet.addEventListener("click", event => {
  if (event.target.closest("[data-action]")) onClick(event);
});
accessSheet.addEventListener("keydown", event => event.stopPropagation());
accessSheet.addEventListener("close", () => {
  if (accessSheet.open) return; // a queued close after reopening
  nativePost({ accessSheet: false });
  accessReport = null;
  if (accessBefore) giveBack(accessBefore);
  accessBefore = null;
});

function viewAccess() {
  paint("step-main", accessMarkup(S.setup?.access || [], false));
  say(stepDone("access") ? "Everything Talkies needs is allowed" : stepStatus("access")[0]);
}

function accessMarkup(access, sheet) {
  const row = (icon, label, detail, action) => `<div class="permit">
    <span class="permit-icon">${svg(icon)}</span>
    <span class="permit-text"><b>${esc(label)}</b><span>${detail}</span></span>
    <div class="permit-action">${action}</div></div>`;
  const allowed = `<span class="v ok">${svg("check")}Allowed</span>`;
  const check = `<button type="button" class="link" data-action="${sheet ? "access-recheck" : "setup-check-access"}" data-focus="check-access" aria-disabled="${Boolean(accessChecking)}">${accessChecking ? "Checking…" : "Check again"}</button>`;
  const lead = text => `<p class="lead access-lead" role="status">${esc(sheet && accessReport?.message || text)}</p>`;
  if (mac()) {
    const order = ["accessibility", "input_monitoring", "microphone"];
    const icons = { accessibility: "cursor", input_monitoring: "kbd", microphone: "mic" };
    const rows = [...access].sort((a, b) => order.indexOf(a.key) - order.indexOf(b.key));
    const first = rows.find(lacking);
    const list = rows.map(item => {
      const [label, detail, pane] = ACCESS[item.key] || [item.key, "", ""];
      const key = esc(item.key);
      const cls = item === first ? "btn pri" : "btn";
      const asked = S.requestedAccess?.has(item.key);
      let action = allowed;
      if (item.state === "unasked") {
        action = `<button type="button" class="${cls}" data-action="${sheet ? "access-microphone" : "setup-step"}" data-step="microphone" data-focus="mic-test">Test mic</button>`;
      } else if (lacking(item)) {
        action = `<a class="${cls}" href="${PRIVACY}${pane}" data-focus="settings-${key}" aria-label="Open ${esc(label)} settings">Open Settings</a>`;
        if (item.state === "needed" && item.key !== "microphone") {
          const pending = S.accessPending === item.key;
          const request = `<button type="button" class="${asked ? "link" : cls}" data-action="setup-access${asked ? "-again" : ""}" data-key="${key}" data-focus="access-${key}" aria-label="${asked ? "Request again for" : "Request access for"} ${esc(label)}"${S.accessPending ? " disabled" : ""}>${pending ? "Requesting…" : asked ? "Request again" : "Request access"}</button>`;
          action = asked ? `${action}${request}` : request;
        }
      }
      return row(icons[item.key], label, esc(item.detail || detail), action);
    }).join("");
    const restart = S.setup?.talk_key?.needs_restart || S.service?.needs_restart;
    const instruction = S.setup?.starting_again ? "Talkies is applying your new permissions."
      : restart ? "Restart Talkies to use the new permissions." : !first ? "Talkies has the permissions it needs."
      : onlyMicLeft(access) ? "Test your microphone when you’re ready. No audio is saved."
      : "Approve access in macOS. Talkies checks again when you return.";
    let foot = "";
    if (restart && !S.setup?.starting_again) foot = `<div class="acts">${restartButton(true)}</div>`;
    else if (!S.setup?.starting_again && first && !onlyMicLeft(access)) {
      const keyboard = access.some(item => item.key !== "microphone" && lacking(item));
      const reveal = S.setup?.can_reveal_app ? '<button type="button" class="link" data-action="setup-reveal-app" data-focus="reveal-app">Show in Finder</button>' : "";
      const help = keyboard ? `<button type="button" class="link" data-focus="access-help" data-action="access-help" aria-expanded="${Boolean(S.accessHelp)}">${svg(S.accessHelp ? "down" : "forward")}Can’t find Talkies?</button>` : "";
      const instructions = keyboard && S.accessHelp ? `<div class="access-help"><p>Request access again. If System Settings shows a + button, use it to add this copy of Talkies.</p><p>Already listed? Turn its switch off and on again, then return here.</p><div class="acts">${reveal}${restartButton(false)}</div></div>` : "";
      foot = `<div class="access-tools">${help}${check}</div>${instructions}`;
    }
    return `${lead(instruction)}<div class="permits">${list}</div>${foot}`;
  }
  const rows = access.map(item => {
    if (item.key === "keyboards") {
      const keyboard = (detail, action = "") => row("kbd", "Hearing the talk key", esc(detail), action);
      if (!lacking(item)) return keyboard("Talkies can read your keyboards through the input group.", allowed);
      if (item.log_in_again) return keyboard(item.detail || "Log out and back in. If you have and this is still here, restart the computer.", '<span class="v">Log in again</span>');
      if (!item.command) return keyboard(item.detail || "Check this session’s keyboard access.");
      const copy = `<button type="button" class="btn" data-action="setup-copy" data-text="${esc(item.command)}" data-focus="copy">Copy command</button>`;
      return `${keyboard("The input group allows keyboard access across apps. Run this command in a terminal, then log out and back in.", copy)}
        <div class="to-run"><code>${esc(item.command)}</code></div>`;
    }
    if (!lacking(item)) return row("copy", "Pasting into other apps", "Talkies can paste at your cursor.", allowed);
    const why = item.error ? `<span class="err">${esc(item.error)}</span>` : esc(item.detail || "In GNOME’s dialog, turn on Allow Remote Interaction, keep the other two on, then choose Share.");
    const ask = `<button type="button" class="btn pri" data-action="setup-paste" data-focus="paste">${item.state === "limited" ? "Ask again" : "Ask now"}</button>`;
    return row("copy", "Pasting into other apps", why, item.asking ? '<span class="v">Waiting for your answer</span>' : ask);
  });
  const foot = access.some(lacking) ? `<div class="access-tools"><span>Use Ctrl+Super+Space to start and stop, then paste with Ctrl + V.</span>${check}</div>` : "";
  return `${lead("Wayland manages keyboard and paste access separately.")}<div class="permits">${rows.join("")}</div>${foot}`;
}

function redrawAccess() {
  if (accessSheet.open) drawAccessSheet();
  else if (region("setup")) updateSetup();
}

function restartButton(primary) {
  return `<button type="button" class="btn${primary ? " pri" : ""}" data-action="setup-restart" data-focus="restart"${S.restarting ? " disabled" : ""}>${S.restarting ? "Restarting…" : "Restart Talkies"}</button>`;
}

async function restartTalkies() {
  S.restarting = true;
  if (S.page === "help") updateHelp();
  else if (region("setup")) updateSetup();
  renderBanner();
  try {
    await sendJson("/api/setup/restart", "POST", {});
    // The service ends and the app starts another, which refuses this page's key: the window then
    // loads the page again by itself (keyRefused). A browser tab has to be opened again.
    // A minute: the old one may take half of that to let go of everything, and the next waits for it.
    let back = false;
    let same = false;
    for (let i = 0; i < 120 && !back; i += 1) {
      await sleep(500);
      try {
        await getJson("/api/setup");
        same = true;
      } catch (error) {
        same = false;
        back = Boolean(error.body?.auth);
      }
      if (same && i >= STILL_THERE) break;
    }
    if (same) showToast("Talkies was busy, so it didn’t restart. Try again when it’s done", "error");
    else if (!back) showToast("Talkies hasn’t started again. Quit it from the menu bar and open it", "error");
    else if (!nativeHandler()) showToast("Talkies has started again. Open this page from its menu");
  } catch (error) {
    showToast(error.message, "error");
  }
  S.restarting = false;
  if (region("setup")) updateSetup();
  if (S.page === "help") updateHelp();
  renderBanner();
}

/* ---------- microphone ---------- */

function viewMicrophone() {
  const microphone = (S.setup?.access || []).find((item) => item.key === "microphone");
  const meter = S.meter || {};
  const blocked = microphone && lacking(microphone) && microphone.state !== "unasked";
  const heard = S.micHeard && (!microphone || !lacking(microphone));
  // macOS shows its own question when the microphone is first opened: only after a click.
  const waiting = microphone?.state === "unasked" && !S.micAsked;
  paint("step-lead", `<p class="p">${waiting ? "Allow microphone access to test your voice. The line moves" : "The line moves"} when Talkies hears you. Nothing is recorded, and Talkies listens only while this step is open.</p>`);
  let state = "";
  if (waiting) state = '<div class="acts"><button type="button" class="btn pri" data-action="setup-mic" data-focus="mic">Allow the microphone</button><span class="dim">Choose Allow when macOS asks to use your microphone</span></div>';
  else if (blocked) state = `<div class="aside-row"><p class="err">${esc(microphone.detail || "macOS isn’t letting Talkies use the microphone.")}</p><a class="btn" href="${PRIVACY}Privacy_Microphone">Open Settings</a></div>`;
  else if (meter.state === "failed") state = `<div class="aside-row"><p class="err">${esc(meter.says || "This microphone won’t open. Check that it’s plugged in, or choose another.")}</p><button type="button" class="btn" data-action="setup-mic" data-focus="mic">Try again</button></div>`;
  else if (meter.state === "resting") state = '<div class="aside-row"><p>Talkies stopped listening after three minutes.</p><button type="button" class="btn" data-action="setup-mic" data-focus="mic">Listen again</button></div>';
  else if (meter.state === "busy") state = '<p class="state">Talkies is recording. The line moves again when that’s done.</p>';
  else if (microphone?.state === "unasked") state = '<p class="state">Waiting for microphone access. Choose Allow in the macOS permission prompt.</p>';
  else if (meter.silent) state = '<p class="state err">Complete silence. This microphone may be muted: check its switch, or choose another.</p>';
  else if (heard) state = `<p class="state ok">${svg("check")}Talkies hears you.</p>`;
  else if (meter.state === "listening") state = '<p class="state">Listening. Say anything.</p>';
  else state = '<p class="state">Opening the microphone…</p>';
  paint("step-state", state);
  if (blocked) say("Microphone access is needed");
  else if (waiting) say("Allow the microphone to test it");
  else if (meter.state === "failed") say(meter.says || "This microphone won’t open. Try again.");
  else if (meter.state === "resting") say("The microphone test has stopped");
  else if (microphone?.state === "unasked") say("Waiting for microphone access");
  else if (meter.silent) say("Complete silence from this microphone");
  else if (heard && meter.state !== "busy") say("Talkies hears you");
  paint("step-main", microphonePick());
}

// Which microphone Talkies uses, by name, and another to choose.
function microphonePick() {
  const speech = S.speech;
  if (!speech) return "";
  const choices = microphoneChoices(speech).map((choice) => `<option value="${esc(choice.value)}"${choice.value === microphoneNow(speech) ? " selected" : ""}>${esc(choice.text)}</option>`);
  return `<div class="pick"><select class="pop" data-input="speech-microphone" data-focus="microphone" aria-label="Microphone" aria-describedby="mic-why">${choices.join("")}</select><p class="s" id="mic-why">${S.micHeard ? "Another one can be chosen here at any time." : esc(microphoneDetail(speech))}</p></div>`;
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
  const deaf = keyIsDeaf();
  paint("step-lead", `<p class="p">Hold it while you talk, and let go when you’re done: your words are written where your cursor is. Here it only lights up, and nothing is recorded.</p>`);
  paint("press", keyCaps(Boolean(live.key_down)));
  let state = "";
  if (S.keySeen && !deaf && !talk.needs_restart) state = `<p class="state ok">${svg("check")}Talkies hears ${esc(talkKey())}.</p>`;
  else if (talk.on === false) state = `<p class="state">The talk key is turned off. Turn it on under Keys in <button type="button" class="link" data-page-link="settings" data-setting="hold_hotkey">${pageLabel("settings")}</button>.</p>`;
  // Nothing more to do: it starts again by itself, though not during a download (window_home.py).
  else if (talk.needs_restart && S.setup.starting_again) state = fetchingModel() ? '<p class="state">Talkies starts again when the speech model is here. Then it can hear your key.</p>' : "";
  else if (talk.needs_restart && mac()) state = `<div class="aside-row"><p>macOS won’t let Talkies hear keys until it starts again.</p>${restartButton(true)}</div>`;
  else if (talk.needs_restart) state = '<p class="state">Talkies can read your keyboards but hears no key from them. Run <code>talkies restart</code> in a terminal.</p>';
  else if (deaf && setupSteps().some(([key]) => key === "access") && !stepDone("access")) state = `<p class="state">Talkies can’t hear keys yet. <button type="button" class="link" data-action="setup-step" data-step="access">${mac() ? "Open Permissions" : "See what’s needed"}</button></p>`;
  else if (deaf) state = keysStopped();
  else state = `<p class="state">Press ${esc(talkKey())} now.</p>`;
  paint("step-state", state);
  if (S.keySeen && !deaf && !talk.needs_restart) say(`Talkies hears ${talkKey()}`);
  else if (deaf || talk.needs_restart) say("Talkies can’t hear your key yet");
  const binding = S.hotkey?.binding || S.service?.hold_key || (mac() ? "Fn" : "Control_R");
  const presets = (S.hotkey?.presets || (Array.isArray(S.hotkey?.available) ? S.hotkey.available : [])).map((p) => (typeof p === "string" ? [p, p] : [p.binding, p.label || p.binding]));
  const first = binding.split("+")[0];
  const switches = S.settings?.switches || {};
  const cues = switchRows(switches, null, { only: new Set(["sound_cues", "spoken_cues", "meeting_prompts"]) });
  const previewButton = (action, label) => `<button type="button" class="btn" data-action="setup-${action}" data-focus="preview-${action}"${S.previewingPrompts ? " disabled" : ""}>${S.previewingPrompts === action ? "Playing…" : label}</button>`;
  const tones = "sound_cues" in switches ? previewButton("tones", "Play tones") : "";
  const voice = "spoken_cues" in switches ? previewButton("prompts", "Hear voice prompts") : "";
  const preview = tones || voice ? `<div class="acts">${tones}${voice}<span class="dim">Preview only. No recording.</span></div>` : "";
  const handsFree = mac()
    ? `<span class="keys">${caps([first, "space"])}</span>`
    : `<span class="keys">${caps(binding)}<span class="how">twice</span></span>`;
  paint(
    "step-main",
    `<div class="plain"><div class="fr"><span><b>Hands-free</b><span class="s">Keeps listening until you press ${esc(talkKey())} again</span></span>${handsFree}</div>
      <div class="fr keyrow wraps"><span><b>Use another key</b><span class="s" role="status" data-region="key-state"></span></span><span class="acts">${
        presets.length
          ? `<select class="pop" data-input="setup-key" data-focus="key" aria-label="Talk key">${(presets.some(([v]) => v === binding) ? presets : [[binding, describeBinding(binding)], ...presets]).map(([v, l]) => `<option value="${esc(v)}"${v === binding ? " selected" : ""}>${esc(l)}</option>`).join("")}</select>`
          : ""
      }<button type="button" class="btn" data-action="setup-detect" data-focus="detect">Press one…</button></span></div>
      </div>${preview}${cues.length ? `<div class="plain">${cues.join("")}</div>` : ""}`,
  );
}

// Everything is allowed, and still no key is heard: the listener has stopped.
const keysStopped = () => (mac() ? `<div class="aside-row"><p>Talkies isn’t listening to the keys. Starting it again usually mends that.</p>${restartButton(true)}</div>` : '<p class="state">Talkies isn’t listening to the keys. Run <code>talkies restart</code> in a terminal.</p>');

function keyCaps(lit) {
  const binding = S.hotkey?.binding || S.service?.hold_key || (mac() ? "Fn" : "Control_R");
  const name = describeBinding(binding);
  const labels = name.startsWith("the ") ? [name.slice(4)] : binding.split("+").filter(Boolean).map(keyLabel);
  return labels.map((label) => `<span class="keycap${lit ? " lit" : ""}">${esc(label)}</span>`).join("");
}

async function setTalkKey(binding) {
  const was = S.hotkey?.binding;
  try {
    await putTalkKey(binding);
    S.keySeen = false;
    S.keyBase = null;
    S.capture = "";
    didTalkKey(was, binding);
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
  const until = now.preset === "custom" ? `Talkies keeps what you say so that you can find it, copy it or hear it again. ${stepDone("keep") ? "Your own choice" : "Until you choose"}: ${esc(keepNow(now))}.` : `You can change this any time in ${pageLabel("settings")}.`;
  const textChoice = Number(now.words) > 0 ? "" : `<p class="p dim">The words of dictations can go by themselves too, after a day, a week or a month: choose that in ${pageLabel("settings")}, Privacy.</p>`;
  paint("step-main", `<p class="p">${until}</p>${keepChoices()}${textChoice}<p class="p dim">${keepNote(now)}</p>`);
}

/* ---------- the rehearsal ---------- */

const speaksEnglish = () => !S.speech?.language || S.speech.language === "en" || (S.speech.language === "auto" && /^en/i.test(navigator.language || "en"));
const trialLine = () => (speaksEnglish() ? LINES[S.trial.line % LINES.length] : "Say anything you like, in your own language.");

function viewTry() {
  const trial = S.trial;
  const field = nodes.page.querySelector('[data-input="setup-try"]');
  if (field) {
    const prompt = trial.elsewhere ? "You can practice again here." : trialLine();
    if (field.placeholder !== prompt) field.placeholder = prompt;
    if (document.activeElement !== field && field.value !== trial.text) field.value = trial.text;
    grow(field);
  }
  const lit = Boolean(S.liveSetup?.key_down) || trial.phase === "listening";
  const landed = trial.phase === "landed" && trial.item;
  paint("step-title", trial.elsewhere ? "Trying another app" : landed ? "What Talkies wrote" : STEP_TITLES.try);
  if (trial.elsewhere) paint("step-lead", '<p class="p" id="try-line">Check your draft in the other app. You can return to this box for another try.</p>');
  else if (landed) paint("step-lead", '<p class="p" id="try-line">Read through the text. Look closely at names and numbers.</p>');
  else paint("step-lead", `<p class="p" id="try-line">Hold <span class="keys${lit ? " lit" : ""}">${talkKeyCaps()}</span> and read the line below, then let go.<span class="sr-only"> The line: ${esc(trialLine())}</span></p>${trialExamples()}`);
  paint("step-state", trial.elsewhere && trial.phase !== "blocked" ? "" : tryState(trial));
  paint("step-main", stepDone("try") || trial.elsewhere ? tryElsewhere(trial) : "");
}

function canChooseTrial() {
  return speaksEnglish() && !stepDone("try") && !S.trial.phase && !S.trial.item && !S.trial.elsewhere && !S.trial.text && !nodes.page.querySelector('[data-input="setup-try"]')?.value;
}

function trialExamples() {
  if (!canChooseTrial()) return "";
  return `<div class="acts" role="group" aria-label="Optional practice examples">${[[0, "Message"], [3, "Code prompt"], [4, "Follow-up"]].map(([line, name]) => `<button type="button" class="chip" data-action="setup-example" data-line="${line}" data-focus="example-${line}" aria-pressed="${S.trial.line === line}">${name}</button>`).join("")}</div>`;
}

function grow(field) {
  if (!field.style || !field.scrollHeight) return;
  field.style.height = "auto";
  field.style.height = `${field.scrollHeight}px`;
}

function tryState(trial) {
  const model = modelState(S.service || {});
  const again = '<button type="button" class="btn" data-action="setup-again" data-focus="again">Try another line</button>';
  if (model.state === "checking") return '<p class="state">Checking the speech model. Wait for Talkies to answer before trying the key.</p>';
  if (!model.usable) {
    if (model.state === "failed") {
      const what = model.loadFailed ? "The speech model couldn’t load." : "The speech model download stopped.";
      return `<p class="state">${what} <button type="button" class="link" data-action="setup-step" data-step="model">Review and retry</button></p>`;
    }
    const how = model.state === "downloading" ? `It’s at ${model.percent}%.` : model.state === "loading" ? "It’s nearly ready." : "";
    return `<p class="state">This works once the speech model is here. ${how} ${how ? "" : '<button type="button" class="link" data-action="setup-step" data-step="model">Get the speech model</button>'}</p>`;
  }
  if (trial.phase === "listening") return '<p class="state">Listening. Let go when you’ve read it.</p>';
  if (trial.phase === "writing") return '<p class="state">Writing it down…</p>';
  const why = tryFailure(trial);
  if (why) {
    say(`${why.what} ${why.how}`);
    return `<div class="went-wrong"><p class="err">${esc(why.what)}</p><p class="p">${esc(why.how)}</p>${why.pick ? microphonePick() : ""}</div>
      <div class="acts">${why.waits ? "" : '<button type="button" class="btn" data-action="setup-retry" data-focus="again">Try again</button>'}${why.restart ? restartButton(true) : ""}${why.step ? `<button type="button" class="link" data-action="setup-step" data-step="${why.step}">${why.link}</button>` : ""}</div>`;
  }
  if (trial.phase === "landed" && trial.item) {
    const { raw_text: raw = "", text = "" } = trial.item;
    const diff = raw ? wordDiff(compact(raw), compact(text), { removed: true }) : null;
    const did = didList(trial.did);
    say(`Your words: ${compact(text)}`);
    const heard = diff?.changed
      ? `<p class="heard">You said: ${diff.html}</p>${did ? "" : '<p class="p dim">Talkies tidies as it writes. What it changed is always in History.</p>'}`
      : `<p class="heard">Review what Talkies transcribed before using it.</p>`;
    const kept = mindKept(trial) ? '<p class="p dim">This time your change of mind was written as you said it. Another line may show it.</p>' : "";
    const hand = trial.byHand ? `<p class="p dim">Pasting is turned off in ${pageLabel("settings")}, so your words are on the clipboard. This page put them in the box for you.</p>` : "";
    const received = trial.pastedHere === trial.item.id && !trial.byHand && trial.item.status === "pasted"
      ? `<p class="p">${svg("check")}Pasted into this box. Try another app below to check that Talkies can write there too.</p>` : "";
    return `${received}${did}${heard}${kept}${hand}<div class="acts">${again}</div>`;
  }
  return "";
}

const keyIsDeaf = () => S.setup?.talk_key?.on === false || Boolean(S.setup && !S.setup.talk_key?.works)
  || (S.setup?.access || []).some((item) => ["input_monitoring", "keyboards"].includes(item.key) && lacking(item));
const accessLacks = () => setupSteps().some(([key]) => key === "access") && !stepDone("access");

// Nothing landed in the box: what went wrong, what to do, and the step that mends it. The key, the
// microphone and the paste each fail in their own way, and only one of them is ever to blame.
function tryFailure(trial) {
  const key = talkKey();
  const lacks = accessLacks();
  const permissions = { step: "access", link: mac() ? "Open Permissions" : "See what’s needed" };
  const microphone = { step: "microphone", link: "Test the microphone" };
  if (!trial.phase && !trial.item && keyIsDeaf()) {
    if (S.setup.talk_key?.on === false) return { what: "The talk key is turned off.", how: `Turn it on under Keys in ${pageLabel("settings")}.`, waits: true };
    return { what: "Talkies can’t hear your keys yet.", how: lacks ? (mac() ? "It has to be allowed first." : "It has to be allowed first. Until then, press Ctrl + Super + Space, read the line, and press it again.") : mac() ? "Everything is allowed, so it only has to start again." : "Run talkies restart in a terminal.", waits: true, ...(lacks ? permissions : { restart: mac() }) };
  }
  switch (trial.phase) {
    case "key":
      return { what: `Talkies hasn’t seen ${key}.`, how: "If you pressed it, another app may be using it, or your keyboard may not have it. You can choose another key.", step: "key", link: "Test the talk key" };
    case "short":
      return { what: "Nothing was recorded.", how: `Talkies saw ${key}. Hold it down the whole time you talk.`, ...microphone };
    case "silent":
      if ((S.setup?.access || []).some((item) => item.key === "microphone" && item.state === "needed")) return { what: "The microphone was silent.", how: "macOS isn’t letting Talkies use it.", ...permissions };
      return { what: "The microphone was silent.", how: "Talkies recorded, but no sound came from it. It may be muted, or the wrong one.", pick: true, ...microphone };
    case "nothing":
      return { what: "Talkies heard sound, but no words.", how: "Speak a little louder, or closer to this microphone.", pick: true, ...microphone };
    case "blocked":
      return { what: "The paste was blocked.", how: trial.here ? "Talkies wrote your words down but couldn’t paste them. This page put them in the box for you. Automatic pasting still needs a check." : `Talkies wrote your words down but couldn’t paste them into ${appLabel(trial.item?.app_name) || "the other app"}. They’re in History.`, restart: mac() && Boolean(S.setup?.talk_key?.needs_restart || S.service?.needs_restart), ...(setupSteps().some(([step]) => step === "access") ? permissions : {}) };
    case "cancelled":
      return { what: "That dictation was cancelled.", how: "This attempt doesn’t confirm automatic pasting. Your text is still here. Try the line again when you’re ready." };
    case "strayed":
      return { what: "The cursor wasn’t in the box.", how: "Talkies pasted your words where the cursor was. Click into the box above, then talk." };
    case "unmatched":
      return { what: "The text in the box changed.", how: "Talkies couldn’t confirm the paste. Your edits are still here and the dictation is in History. Copy any edits you want to keep before trying again." };
    case "failed":
      return { what: "Talkies couldn’t write it down.", how: "The recording is in History, where you can transcribe it again." };
    default:
      return null;
  }
}

function tryElsewhere(trial) {
  const app = trial.elsewhere ? appLabel(trial.elsewhere.app_name) || "another app" : "";
  const item = trial.elsewhere;
  if (item && trial.externalConfirmed !== item.id) {
    if (item.status === "cancelled") return '<div class="else"><h4>That dictation was cancelled</h4><p class="p">It doesn’t confirm that pasting works. You can try again, or finish setup now.</p></div>';
    const complete = Boolean(item.text?.trim()) && (["pasted", "saved"].includes(item.status) || (deliveryFailed(item) && !deliveryPartial(item)));
    const copy = complete ? `<button type="button" class="btn" data-action="setup-external-copy" data-id="${item.id}"${trial.externalBusy ? " disabled" : ""}>Copy saved words</button>` : `<button type="button" class="btn" data-action="open-item" data-id="${item.id}">Review in History</button>`;
    const result = !item.text?.trim() ? "There are no words to confirm. Check the recording in History." : item.status === "saved" ? `Pasting is off. The words were saved to the clipboard. Paste them into a blank document with ${mac() ? "⌘V" : "Ctrl+V"}, then check them.` : item.status === "failed" ? "The paste didn’t complete. Your saved recording is in History." : "Talkies sent the paste command, but can’t check what appeared in another app.";
    const question = complete ? `<p class="p">Did your words appear in ${esc(app)}?</p><div class="acts"><button type="button" class="btn" data-action="setup-external-yes" data-id="${item.id}"${trial.externalBusy ? " disabled" : ""}>Yes, they appeared</button><button type="button" class="btn" data-action="setup-external-no" data-id="${item.id}"${trial.externalBusy ? " disabled" : ""}>No, help me</button>${copy}</div>` : `<div class="acts">${copy}</div>`;
    const help = trial.externalHelp ? `<p class="p">Click in a blank document and try again. Check the words before sending. ${setupSteps().some(([key]) => key === "access") ? '<button type="button" class="link" data-action="setup-step" data-step="access">Review permissions</button>' : '<button type="button" class="link" data-page-link="help">Open Help</button>'}</p>` : "";
    return `<div class="else"><h4>Check the other app</h4><p class="p">${result}</p>${question}${help}${trial.externalError ? `<p class="err" role="alert">${esc(trial.externalError)}</p>` : ""}</div>`;
  }
  if (item && trial.externalConfirmed === item.id) {
    const said = `You confirmed your words appeared in ${esc(app)}`;
    const detail = !pasteChecked() ? "Your words are safe. Try again without copying to test automatic pasting."
      : pendingCheck() ? "Complete the remaining checks before you finish." : "Dictation is ready. You checked the model, microphone, talk key and paste.";
    return `<div class="else"><h4>${svg("check")}${said}</h4><p class="p">${detail}</p></div>`;
  }
  return `<div class="else"><h4>Now try it in another app</h4><p class="p">Click in a blank document, hold ${esc(talkKey())} and talk. Come back here to confirm that your words appeared automatically. You don’t need to send anything.</p></div>`;
}

async function confirmExternal(target, { copy = false } = {}) {
  const trial = S.trial, item = trial?.elsewhere;
  const current = () => S.trial === trial && S.step === "try" && region("setup") && trial.elsewhere === item && Number(target.dataset.id) === item?.id && !["listening", "writing"].includes(trial.phase);
  if (!item || !current() || trial.externalBusy || trial.externalConfirmed === item.id) return;
  trial.externalBusy = true;
  trial.externalError = "";
  updateSetup();
  try {
    const { item: saved } = await getJson(`/api/transcripts/${item.id}`);
    if (!current()) return;
    if (!saved?.text?.trim() || saved.id !== item.id || saved.status !== item.status || saved.text !== item.text || !(["pasted", "saved"].includes(saved.status) || (deliveryFailed(saved) && !deliveryPartial(saved)))) throw new Error("That recording changed. Try a new dictation before confirming.");
    if (copy) {
      await sendJson(`/api/transcripts/${item.id}/paste`, "POST", {});
      if (current()) {
        trial.copied = true;
        showToast(`Copied. Paste into your draft with ${mac() ? "⌘V" : "Ctrl+V"}, then check it.`);
      }
    } else {
      if (!stepDone("elsewhere")) await sendJson("/api/setup", "POST", { step: "elsewhere" });
      if (current()) {
        trial.externalConfirmed = item.id;
        if (!S.setup.steps.includes("elsewhere")) S.setup.steps.push("elsewhere");
      }
    }
  } catch (error) {
    if (current()) trial.externalError = error.message;
  } finally {
    trial.externalBusy = false;
    if (S.trial === trial && region("setup")) updateSetup();
  }
}

// The dictation just finished: into the field here, or into whichever app was in front.
async function trialFinished(id) {
  const trial = S.trial;
  const attempt = trial.attempt, step = S.step;
  const current = () => S.trial === trial && trial.attempt === attempt && S.step === step && region("setup");
  let item;
  try {
    ({ item } = await getJson(`/api/transcripts/${id}`));
  } catch {
    return;
  }
  if (!current() || !item || item.id !== id || (item.mode && item.mode !== "dictation")) return;
  const words = compact(item.text);
  if (words) {
    const did = await loadDid(id);
    if (!current()) return;
    trial.did = did;
  }
  if (!current()) return;
  if (!trial.here) {
    trial.externalConfirmed = null;
    trial.copied = false;
    trial.elsewhere = item;
    trial.externalHelp = false;
    trial.externalError = "";
    trial.phase = trial.item ? "landed" : "";
    if (words && item.status === "failed") {
      trial.item = item;
      trial.phase = "blocked";
    } else if (words && ["pasted", "saved"].includes(item.status)) {
      markStep("try");
    }
    return;
  }
  if (item.status === "cancelled") {
    trial.item = item;
    trial.phase = "cancelled";
    return;
  }
  if (!words) {
    const { reason = "", signal = "" } = item.metadata?.recovery || {};
    if (["silent", "empty"].includes(signal)) trial.phase = "silent";
    else trial.phase = reason === "no_output" || item.status !== "failed" ? "nothing" : "failed";
    return;
  }
  trial.item = item;
  // Pasted into the box as into any app: only what arrives there counts. A failed paste is saved
  // as failed, with its words; one macOS drops is saved as pasted, and never comes.
  const box = () => nodes.page.querySelector('[data-input="setup-try"]');
  const arrived = () => {
    const value = box()?.value;
    if (!value || value === trial.before || item.status !== "pasted") return false;
    const start = trial.selectionStart ?? trial.before.length;
    const end = trial.selectionEnd ?? start;
    return compact(value) === compact(trial.before.slice(0, start) + item.text + trial.before.slice(end));
  };
  const inBox = document.activeElement === box();
  if (item.status !== "failed" && !arrived()) await sleep(PASTE_WAIT_MS);
  if (!current() || !box()) return;
  if (item.status !== "failed" && arrived()) {
    trial.pastedHere = item.id;
    trial.text = box().value;
    trial.phase = "landed";
    markStep("try");
    return;
  }
  if (item.status === "pasted" && !inBox) {
    trial.phase = "strayed";
    return;
  }
  if (box().value && box().value !== trial.before) {
    trial.text = box().value; // leave a draft alone if the person typed while waiting
    trial.phase = "unmatched";
    return;
  }
  box().value = item.text;
  trial.text = item.text;
  trial.byHand = true;
  trial.phase = item.status === "saved" ? "landed" : "blocked";
  if (trial.phase === "landed") markStep("try"); // pasting is off: that is the user's choice
}

function followTrial(live) {
  const trial = S.trial;
  if (trial.latest === null && live.latest !== undefined) trial.latest = live.latest;
  // A press that recorded something is accounted for.
  if (live.recording || live.busy || live.latest > trial.latest) trial.presses = live.key_presses || 0;
  if (live.recording === "dictation") {
    if (trial.phase !== "listening") {
      trial.phase = "listening";
      trial.byHand = false;
      trial.elsewhere = null;
      trial.idleAt = 0;
      trial.here = pageHasFocus();
      const field = nodes.page.querySelector('[data-input="setup-try"]');
      if (trial.here) field?.focus();
      rememberInsertion(trial, field);
    }
  } else if (live.busy) {
    if (trial.phase === "listening") trial.phase = "writing";
  } else if (live.latest !== undefined && trial.latest !== null && live.latest > trial.latest) {
    trial.latest = live.latest;
    // Missed the recording itself (a very short one): who has the focus now says where it went.
    if (!["listening", "writing"].includes(trial.phase)) trial.here = pageHasFocus();
    return trialFinished(live.latest);
  } else if (trial.phase === "listening" || trial.phase === "writing") {
    if (live.key_down) trial.idleAt = 0; // still held: a microphone slow to open
    else trial.idleAt ||= Date.now();
    if (trial.idleAt && Date.now() - trial.idleAt > NOTHING_HEARD_MS) trial.phase = trial.here ? "short" : trial.item ? "landed" : "";
  } else if (!trial.phase || trial.phase === "key") {
    // Nothing yet: has the key been seen at all? Only while someone is here to press it.
    trial.presses ??= live.key_presses || 0;
    const ready = modelState(S.service || {}).usable && pageHasFocus() && !keyIsDeaf();
    if (live.key_down || (live.key_presses || 0) > trial.presses) {
      trial.phase = "listening"; // too short for this page to have seen it record
      rememberInsertion(trial, nodes.page.querySelector('[data-input="setup-try"]'));
      trial.here = pageHasFocus();
      trial.idleAt = 0;
      trial.presses = live.key_presses || 0;
    } else if (!ready) trial.since = 0;
    else {
      trial.since ||= Date.now();
      if (Date.now() - trial.since > KEY_WAIT_MS) trial.phase = "key";
    }
  }
  return null;
}

const pageHasFocus = () => typeof document.hasFocus !== "function" || document.hasFocus();

function rememberInsertion(trial, field) {
  trial.attempt = (trial.attempt || 0) + 1;
  trial.pastedHere = null;
  trial.before = field?.value || "";
  trial.selectionStart = field?.selectionStart;
  trial.selectionEnd = field?.selectionEnd;
}

/* ---------- the live parts ---------- */

let setupTimer = null;
let endingSetup = false;

// What to ask for now; null while nothing on screen needs it.
function setupWants() {
  if (S.offline || document.hidden || !region("setup")) return null;
  if (S.step === "microphone") {
    const microphone = (S.setup?.access || []).find((item) => item.key === "microphone");
    if (microphone && lacking(microphone) && (microphone.state !== "unasked" || !S.micAsked)) return null;
    if (S.meter?.state === "resting" || S.meter?.state === "failed") return null;
    return { meter: true };
  }
  // Tried on this page only while it has the focus: a press meant for another app is a dictation.
  if (S.step === "key") return { key: pageHasFocus() };
  if (S.step === "try" || saidForPace()) return { words: true };
  return null;
}

// The last step waits for the line to be said, once it was typed.
const saidForPace = () => S.step === "pace" && S.pace.typed > 0 && !S.pace.spoken;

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
  if (!wants?.meter && !wants?.key) stopLive();
  if (wants) {
    try {
      S.metering = Boolean(wants.meter || wants.key);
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
    if (live.meter.heard && !S.micHeard && !live.meter.silent && live.meter.state === "listening") {
      S.micHeard = true;
      markStep("microphone");
    }
  } else if (S.step === "key") {
    S.keyBase ??= live.key_presses || 0;
    if (live.key_down || live.key_presses > S.keyBase) {
      S.keySeen = true;
      markStep("key");
    }
  } else if (S.step === "try" || saidForPace()) {
    await followTrial(live);
    if (S.step === "pace" && S.trial.did) paceSpoken(S.trial); // wherever the words went
  }
  if (region("setup")) updateSetup();
}

// The microphone is let go of, and the talk key records again, at once: not when the service
// notices that nobody asked.
function stopLive() {
  if (!S.metering) return;
  S.metering = false;
  sendJson("/api/setup/live", "POST", {}).catch(() => {});
}

function leaveSetup() {
  stopLive();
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
  if (S.step === "model" && step !== "model" && pendingSetupModel()) S.speechPending = null;
  if (S.step === "pace" && S.rehearsal) {
    S.trial = S.rehearsal;
    S.rehearsal = null;
  }
  S.step = step;
  S.keep.ask = null;
  S.liveSetup = null;
  if (step === "microphone") Object.assign(S, { meter: null, wave: null, micHeard: false, micAsked: false });
  if (step === "key") Object.assign(S, { keyBase: null, keySeen: false, capture: "" });
  if (step === "try") S.trial = { ...NO_TRIAL, ...S.trial, latest: null, presses: null, since: 0, externalBusy: false };
  if (step === "pace") {
    S.pace = { ...NO_PACE };
    S.rehearsal = S.trial;
    S.trial = { ...NO_TRIAL, line: S.trial?.line || 0 };
  }
  if (step !== "microphone") stopLive();
  drawSetup();
  updateSetup();
  if (setupTimer !== null) window.clearTimeout(setupTimer);
  setupTimer = null;
  watchSetup();
  // The field, ready to be dictated into; else where the keyboard was, or the new step's title.
  if (["try", "pace"].includes(step)) nodes.page.querySelector(".rehearse")?.focus();
  else if (focus === "title") region("step-title")?.focus();
  else nodes.page.querySelector(`[data-focus="step-${step}"]`)?.focus();
}

async function endSetup() {
  if (endingSetup) return false;
  endingSetup = true;
  updateSetup();
  try {
    const verified = !pendingCheck();
    // "done" dismisses setup. Only a confirmed, automatic paste earns the separate check.
    if (S.firstSetup && verified) await sendJson("/api/setup", "POST", { step: HOME_UPDATE });
    const step = verified ? "paste-verified" : S.firstSetup ? HOME_UPDATE : null;
    await sendJson("/api/setup", "POST", { state: "done", ...(step ? { step } : {}) }, { within: SETUP_SAVE_MS });
    if (step && S.setup && !S.setup.steps.includes(step)) S.setup.steps.push(step);
  } catch (error) {
    showToast(`Setup wasn’t saved. ${error.message}`, "error");
    return false;
  } finally {
    endingSetup = false;
    if (region("setup")) updateSetup();
  }
  leaveSetup();
  S.setupOpen = false;
  S.setupCheck = null;
  S.firstSetup = S.repair = S.recheck = false;
  S.step = "";
  S.trial = S.rehearsal = null;
  if (S.setup) S.setup.state = "done";
  nodes.scroller.scrollTop = 0;
  mountPage();
  renderHeader();
  renderStatus();
  S.insights.clear();
  await load("home");
  return true;
}

async function setupAction(action, target) {
  switch (action) {
    case "access-review":
      if (!accessSheet.open && dictationAccess().length) {
        S.accessHelp = false;
        accessReport = null;
        accessBefore = document.activeElement;
        drawAccessSheet();
        accessSheet.showModal();
        nativePost({ accessSheet: true });
        await refreshAccess();
      }
      break;
    case "access-close":
      accessSheet.close();
      break;
    case "access-help":
      S.accessHelp = !S.accessHelp;
      redrawAccess();
      break;
    case "access-microphone":
      if (!accessSheet.open || !S.setup?.access?.some(item => item.key === "microphone" && item.state === "unasked")) break;
      accessBefore = null;
      accessSheet.close();
      await setupAction("setup-repair", target);
      openStep("microphone");
      break;
    case "setup-check-access":
      if (S.step !== "access") break;
      if (await loadSetup() === false) showToast("Couldn’t check access. Try again in a moment.", "error");
      if (region("setup")) updateSetup();
      break;
    case "setup-reveal-app":
      if (mac() && (accessSheet.open || S.step === "access") && S.setup?.can_reveal_app) {
        try {
          await sendJson("/api/setup/reveal-app", "POST", {});
        } catch (error) {
          showToast(error.message, "error");
        }
      }
      break;
    case "setup-access-again":
    case "setup-access": {
      const key = target.dataset.key;
      if (S.accessPending || !mac() || !["accessibility", "input_monitoring"].includes(key) || (!accessSheet.open && S.step !== "access")
          || !(accessSheet.open ? dictationAccess() : S.setup?.access)?.some(item => item.key === key && item.state === "needed")) break;
      S.requestedAccess ||= new Set();
      // A stale double click is not a request to repeat a system prompt.
      if (S.requestedAccess.has(key) !== (action === "setup-access-again")) break;
      accessReport = null;
      S.accessPending = key;
      redrawAccess();
      try {
        await sendJson("/api/setup/access", "POST", { key });
        await loadSetup();
      } catch {
        showToast("Open System Settings to allow access for Talkies.", "error");
      } finally {
        S.requestedAccess.add(key);
        S.accessPending = null;
        redrawAccess();
      }
      break;
    }
    case "setup-example": {
      const line = Number(target.dataset.line);
      if (S.step !== "try" || !canChooseTrial() || ![0, 3, 4].includes(line)) break;
      S.trial.line = line;
      updateSetup();
      // The next press of the talk key needs a real insertion point.
      nodes.page.querySelector('[data-input="setup-try"]')?.focus();
      break;
    }
    case "setup-external-yes":
    case "setup-external-copy":
      await confirmExternal(target, { copy: action === "setup-external-copy" });
      break;
    case "setup-external-no":
      if (Number(target.dataset.id) === S.trial?.elsewhere?.id) {
        S.trial.externalHelp = true;
        updateSetup();
      }
      break;
    case "setup-step":
      // Pressed in the list it stays where it was pressed; from inside a step it moves on there.
      openStep(target.dataset.step, { focus: target.dataset.focus ? "list" : "title" });
      break;
    case "setup-repair":
    case "setup-open":
      S.setupOpen = true;
      S.repair = action === "setup-repair";
      S.recheck = S.repair || !target.dataset.step;
      S.step = S.repair ? setupBlocker() || "model" : target.dataset.step || "model";
      Object.assign(S, { trial: null, rehearsal: null, meter: null, micHeard: false, micAsked: false, keySeen: false, keyBase: null, liveSetup: null });
      nodes.scroller.scrollTop = 0;
      if (S.page === "home") mountPage();
      else go("home");
      break;
    case "setup-next":
      openStep(nextStep(S.step));
      break;
    case "setup-leave": {
      const undone = !S.setupOpen && setupSteps().some(([key]) => !OPTIONAL.has(key) && !stepDone(key));
      const saved = await endSetup();
      if (saved && undone) showToast(`Setup is in ${pageLabel("settings")} when you want it`);
      break;
    }
    case "setup-done":
      await endSetup();
      break;
    case "setup-pace-again":
      openStep("pace");
      break;
    case "setup-tones":
    case "setup-prompts": {
      if (S.previewingPrompts) break;
      const preview = action === "setup-tones" ? "tones" : "prompts";
      const refresh = () => {
        if (region("setup")) updateSetup();
        else if (S.page === "settings") updatePage();
      };
      S.previewingPrompts = preview;
      refresh();
      try {
        await sendJson(`/api/setup/${preview}`, "POST", {}, { within: 8000 });
      } catch (error) {
        showToast(error.message, "error");
      } finally {
        S.previewingPrompts = false;
        refresh();
      }
      break;
    }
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
      redrawAccess();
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
    case "setup-retry": // the same line once more
    case "setup-again": {
      const field = nodes.page.querySelector('[data-input="setup-try"]');
      S.trial = { ...NO_TRIAL, latest: S.trial.latest, line: S.trial.line + (action === "setup-again" ? 1 : 0), elsewhere: S.trial.elsewhere };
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
