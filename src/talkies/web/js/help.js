"use strict";

/* ---------- Help: why nothing appeared, and what people ask first ----------

   Opened from ⌘K, in whatever words ("not working", "how to dictate"), from Home while Talkies is
   new, and from Settings. Its first half looks for what is wrong instead of listing what might be:
   the keys, what the system allows, the speech model, pasting, and what became of the last
   dictation. Then what people ask, and what else Talkies can do in a terminal. S.help: `last`, that
   dictation; `open`, the question open; `checked`, once looked. */

S.help = { last: null, open: "", checked: false };

async function loadHelp() {
  const lastOne = (more = "") => getJson(`/api/history?limit=1&mode=dictation${more}`).then((page) => page.items?.[0] || null, () => null);
  const [kept, cancelled] = await Promise.all([
    lastOne(),
    lastOne("&status=cancelled"), // left out of History's own list
    loadSetup(),
    S.settings ? null : loadSettings(),
    S.speech ? null : loadSpeech(),
  ]);
  S.help.last = cancelled && (!kept || cancelled.id > kept.id) ? cancelled : kept;
  S.help.checked = true;
}

const stepButton = (step, label, main = false) => `<button type="button" class="btn${main ? " pri" : ""}" data-action="setup-open" data-step="${step}" data-focus="help-${step}">${label}</button>`;
const settingButton = (row, label, main = false) => `<button type="button" class="btn${main ? " pri" : ""}" data-page-link="settings" data-setting="${row}" data-focus="help-${row}">${label}</button>`;
const pageButton = (page, label) => `<button type="button" class="btn" data-page-link="${page}" data-focus="help-${page}">${label}</button>`;

/* ---- what was checked ---- */

// Each thing a dictation needs, in the order it needs them: { ok, name, how, act }. The first that
// isn't there is what the page says; those after it can't be blamed yet.
function helpChecks() {
  const starting = startingAgain();
  if (starting && !starting.waits) return [{ ok: false, name: starting.title, how: `${starting.detail}.`, act: "" }];
  if (S.offline) return [{ ok: false, name: "Talkies isn’t running", how: mac() ? "Open Talkies again from your Applications folder." : "Run talkies restart in a terminal.", act: "" }];
  const key = talkKey();
  const talk = S.setup?.talk_key || {};
  const refused = (S.setup?.access || []).filter(lacking).map((item) => item.key);
  const keysRefused = refused.some((key) => key !== "microphone");
  const system = mac() ? "macOS" : "Your desktop";
  const model = modelState(S.service || {});
  const heard = talk.on === false
    ? { ok: false, name: "The talk key is turned off", how: "Until you turn it on, Talkies starts only from its menu.", act: settingButton("hold_hotkey", "Turn it on", true) }
    : (talk.works === false || talk.needs_restart) && !keysRefused
      ? { ok: false, name: talk.works === false ? "Talkies isn’t listening to your keys" : "Talkies has to start again once", how: mac() ? "Nothing is missing. It only has to start again, which takes a few seconds and loses nothing." : "Run talkies restart in a terminal.", act: mac() ? restartButton(true) : "" }
      : { ok: !keysRefused, name: `Talkies hears your talk key, ${key.replace(/^the /, "")}`, act: stepButton("key", "Test it") };
  return [
    { ok: model.usable, ...(model.usable
      ? { name: `The part that turns speech into text is on ${where()}`, act: "" }
      : model.loadFailed ? { name: "The speech model couldn’t load", how: "Try loading the downloaded files again.", act: stepButton("model", "Review and retry", true) }
      : { name: "The part that turns speech into text isn’t here yet", how: ["downloading", "loading"].includes(model.state) ? `It is being downloaded: ${model.percent}% so far. Talking works once it is here.` : `It is downloaded once${model.size ? `, ${model.size}` : ""}, and then works without the internet.`, act: stepButton("model", "Open the download", true) }) },
    ...(setupSteps().some(([step]) => step === "access")
      ? [onlyMicLeft(S.setup.access)
        ? { ok: false, name: "Microphone access not requested", how: "Start the microphone test and choose Allow when macOS asks.", act: stepButton("microphone", "Test the microphone", true) }
        : refused.length
        ? { ok: false, name: `${system} isn’t letting Talkies ${keysRefused ? "hear your key or write for you" : "use the microphone"} yet`, how: "You turn that on once. Talkies shows you where.", act: stepButton("access", "Show me where", true) }
        : { ok: true, name: `${system} lets Talkies listen, and write where your cursor is`, act: "" }]
      : []),
    // Not told is not the same as nothing missing.
    ...(S.setup ? [heard] : [{ ok: false, name: "Talkies couldn’t check your keys and what it is allowed to do", how: "It looks again by itself, every few seconds.", act: "" }]),
    S.settings?.switches?.paste === false
      ? { ok: false, name: "Writing into other apps is turned off", how: `Your words are kept and copied, for you to paste with ${mac() ? "⌘V" : "Ctrl+V"}.`, act: settingButton("paste", "Turn it on", true) }
      : { ok: true, name: "Your words are written where the cursor is", act: "" },
    ...(!S.setup || refused.includes("microphone") ? [] : [{ ok: true, name: `The microphone: ${stepStatus("microphone")[0]}`, act: stepButton("microphone", "Test it") }]),
  ];
}

// What became of the last dictation, as the person who said it would ask: { ok, name, how, act }.
function lastFate() {
  const item = S.help.last;
  if (!item) return null;
  const words = Boolean((item.text || "").trim());
  const when = `${dayLabel(item.created_at) === "Today" ? "" : `${shortWhen(item.created_at)}, `}${timeLabel(item.created_at)}`;
  const app = appLabel(item.app_name);
  const show = `<button type="button" class="btn" data-action="open-item" data-id="${item.id}" data-focus="help-last">Show it</button>`;
  const said = (name, how = "", ok = false, act = show) => ({ ok, name: `${name} (${when})`, how, act });
  if (item.status === "failed" && words) return said(`Your last dictation couldn’t be written into ${app || "the app"}`, "Your words are safe in History, ready to copy.");
  if (item.status === "failed") {
    const quiet = ["silent", "empty", "quiet"].includes(item.metadata?.recovery?.signal);
    return quiet
      ? said("Your last dictation was silent", "The microphone may be muted, or another one than you think.", false, stepButton("microphone", "Test the microphone", true))
      : said("Your last dictation couldn’t be turned into words", keptSound(item));
  }
  if (item.status === "cancelled") return said("Your last dictation was cancelled or discarded", "Esc cancels while you talk. What you said is kept under Discarded in History.");
  if (item.status === "saved" && item.metadata?.retried) return said("Your last dictation was written down when it was tried again", "It is in History, ready to copy.", true);
  if (item.status === "saved") return said("Your last dictation had nowhere to go", "No text field had the cursor, so the words were kept. Click into the text first, then talk.");
  return said(`Your last dictation was written${app ? ` into ${app}` : ""}`, "", true);
}

function helpNothing() {
  if (!S.help.checked && !S.offline) return '<p class="empty">Looking for what is wrong…</p>';
  const checks = helpChecks();
  const last = S.offline ? null : lastFate();
  const wrong = checks.find((one) => !one.ok) || (last && !last.ok ? last : null);
  const key = talkKey();
  const head = wrong
    ? `<h2 class="big">${esc(wrong.name.replace(/ \([^)]*\)$/, ""))}</h2><p class="lead">${esc(wrong.how || "")}</p>${wrong.act ? `<div class="acts">${wrong.act}</div>` : ""}`
    : `<h2 class="big">Everything Talkies needs is in place</h2><p class="lead">Click into the text first, so that the cursor blinks there. Then hold ${esc(key)} for as long as you talk, and let go. A moment later your words are there.</p><div class="acts">${stepButton("try", "Try it here", true)}</div>`;
  const row = ({ ok, name, how, act }) =>
    `<li class="fr hc${ok ? "" : " no"}"><span><b>${ok ? svg("check") : '<i class="lost-dot"></i>'}<span class="sr-only">${ok ? "Fine: " : "Not yet: "}</span>${esc(name)}</b>${how && !ok ? `<span class="s">${esc(how)}</span>` : ""}</span><span class="acts">${act.replace(" pri", "").replace(/data-focus="([^"]*)"/, 'data-focus="row-$1"')}</span></li>`;
  const rows = [...checks, last].filter((one) => one && one !== wrong);
  return `<div class="help-top" role="status">${head}</div>${rows.length ? `<div class="sh"><h2>What was checked</h2></div><ul class="grp checks">${rows.map(row).join("")}</ul>` : ""}`;
}

/* ---- what people ask ---- */

const keysHtml = (...names) => `<span class="keys">${caps(names, true)}</span>`;
const talkKeys = () => {
  const name = talkKey();
  return name.startsWith("the ") ? esc(name) : `<span class="keys">${caps((S.hotkey?.binding || S.service?.hold_key || "").split("+").filter(Boolean).map(keyLabel), true)}</span>`;
};

// Copy only a command prefix. The user chooses the file and supplies credentials in Terminal.
function speechApiHelp() {
  const links = `<div class="acts">${guideLink("compare-cloud.md", "Speech API guide")}${settingButton("never_send", "Never send anything")}</div>`;
  if (S.settings?.switches?.never_send) {
    return `<p>Never send anything is on. It blocks all speech API uploads. You can still transcribe files locally in History.</p>${links}`;
  }
  const commands = [["Cloudflare", "cloudflare"], ["Groq", "groq"], ["AssemblyAI EU", "assemblyai"]].map(([name, id]) => {
    const command = `talkies transcribe-cloud --send-to-${id}`;
    return `<div class="to-run"><code>${command}</code><button type="button" class="btn" data-action="setup-copy" data-text="${command}" data-focus="copy-${id}" aria-label="Copy ${name} command">Copy</button></div>`;
  }).join("");
  return `<p>Dictation stays local. For one external WAV up to two minutes long, set up your own credentials using the guide. The provider receives your audio and may bill you or retain it.</p>
    <p>Copy a command into Terminal. Add a space, drag in your WAV and press Return to send it. Copying alone sends nothing.</p>
    ${commands}<p>AssemblyAI uses its EU service with English selected. For a local comparison, run <code>talkies compare-cloud --help</code>.</p>${links}`;
}

/* id, the question, other words for it (what is typed into ⌘K), and its answer. */
const QUESTIONS = [
  ["dictate", "How do I dictate?", ["how to dictate", "start talking", "how does it work", "how to use", "begin", "type with my voice", "speak"],
    () => `<p>Click where the words should go, hold ${talkKeys()}, talk, and let go. Say it as you would to a person: Talkies adds the commas and full stops.</p><p>For something long, press ${talkKeys()} and ${keysHtml("space")} together. It then listens until you press ${talkKeys()} again.</p><div class="acts">${stepButton("try", "Try it here")}</div>`],
  ["cancel", "How do I stop or cancel?", ["stop", "cancel", "escape", "changed my mind", "how to stop"],
    () => `<p>Let go of ${talkKeys()} to finish. Press ${keysHtml("esc")} to throw it away: nothing is written. If that was a slip, the words are in History under Discarded.</p>`],
  ["wrong", "A word came out wrong", ["mistake", "wrong word", "misheard", "correct", "fix", "error", "spelling mistake"],
    () => `<p>Straight away: hold ${keysHtml(mac() ? "⇧" : "Shift")} and ${talkKeys()} and say the right word. Only that word is changed.</p><p>Later: open it in History and press Fix a word. Talkies then offers to remember a name it got wrong.</p><div class="acts">${pageButton("history", "Open History")}</div>`],
  ["slow", "Why is it slow?", ["too slow", "slow", "takes long", "speed", "faster", "lag", "delay", "wait", "stuck", "memory"],
    () => `<p>The first dictation after a start${freedAfter()} can wait a few seconds, until the speech model is loaded. The next ones don’t.</p><p>A mode or an app whose text a model rewrites waits for that model too.</p><p>How dictations are transcribed, and when the model’s memory is freed, is under Speech model in ${esc(pageLabel("settings"))}, Advanced. <code>talkies doctor</code> in a terminal says which model you have and what is missing.</p><div class="acts">${settingButton("model_idle_timeout_seconds", "When its memory is freed")}${settingButton("dictation_text", "How dictations are transcribed")}${settingButton("model", "Speech model")}</div>`],
  ["names", "How do I teach it a name?", ["teach", "names", "learn a word", "how to spell", "pronounce", "add a name", "vocabulary"],
    () => `<p>Type the name into the Dictionary the way it is written. From then on it is spelled so whenever you say it, with its accents and capitals.</p><div class="acts">${pageButton("dictionary", "Open the Dictionary")}</div>`],
  ["find", "Where did my words go?", ["lost", "disappeared", "find my text", "where is my text", "gone", "paste again", "get it back"],
    () => `<p>If a paste didn’t arrive, check the destination first to avoid duplicates. Open History and find the saved dictation. Use Copy if the words are there. If speech is missing and the audio is still available, try transcribing it again.</p><div class="acts">${pageButton("history", "Open History")}</div>`],
  ["check-saved", "How do I check a number or an address?", ["verify details", "email address", "format code", "port number", "flag", "listen again"],
    () => `<p>Open the transcript and choose More, then Check details. Use Hear when a matching passage is available. Fix selects the exact words in the editor. Read the whole sentence too, since Talkies can miss details.</p><p>For short dictations and voice notes, Code and numbers previews another way to write what you said. Copy text leaves the original as it is.</p><div class="acts">${pageButton("history", "Open History")}</div>`],
  ["reuse-phrase", "How do I reuse something I say often?", ["repeat a phrase", "canned reply", "reusable prompt", "signature"],
    () => `<p>Open a nonprivate dictation or voice note. Under More, choose Save as snippet. Review the text, give it a phrase and save it. Next time say that phrase, or press ${keysHtml(mac() ? "⌘" : "Ctrl", "K")} and choose Copy a snippet.</p><p>Deleting the recording leaves the snippet in Dictionary until you delete it there.</p><div class="acts">${pageButton("dictionary", "Open the Dictionary")}</div>`],
  ["leaves", `What leaves ${where()}?`, ["privacy", "private", "who can hear", "is it safe", "company", "cloud", "internet", "upload", "data", "gdpr"],
    () => `<p>${privacyNote(S.settings || {})}</p><p>The activity log lists Talkies handoffs. It can’t track what other apps do with text you paste or files you sync.</p><div class="acts">${pageButton("left", "See the list")}${settingButton("never_send", "Never send anything")}</div>`],
  ["speech-api", "Can I use my own speech API for one file?", ["cloud transcription", "Cloudflare", "Groq", "AssemblyAI", "transcribe-cloud", "compare-cloud", "API key"],
    speechApiHelp],
  ["kept", "How long is what I say kept?", ["delete after a week", "delete", "retention", "keep", "stored", "erase", "how long", "forget"],
    () => `<p>${esc(keepSentence())} Discarding moves an item to Discarded. To remove it, delete it for good there. Copies in other apps, exports and published pages need to be removed separately.</p><div class="acts">${settingButton("dictation_text_retention_days", "Change it")}</div>`],
  ["tidy", "Can it write more tidily, or exactly what I said?", ["tidy", "clean", "exact", "word for word", "um", "too much", "changes my words", "grammar"],
    () => `<p>Choose how much Talkies tidies: from only the words, to leaving out “um” and what you took back. History always has what you really said.</p><div class="acts">${settingButton("cleanup_level", "How much to clean up")}</div>`],
  ["call", "How do I record a call?", ["meeting", "zoom", "teams", "record", "call", "notes of a meeting", "consent", "recording notice"],
    () => `<p>Press Record a meeting when it begins. Nobody joins the call, and both sides are written down on ${where()}. Talkies doesn’t alert the other participants. Before recording, explain why, who will see the result and how long you’ll keep it. Get any required permission. Other computer audio can be captured too.</p><div class="acts">${pageButton("meetings", "Open Meetings")}</div>`],
  ["website", "Can it write differently for one client or website?", ["website", "site", "web page", "browser", "url", "domain", "per app", "for each client", "two clients", "nda", "confidential", "keep apart", "gmail"],
    () => `<p>Yes, with a mode of its own. Make one under Modes and say there how it writes and which words it knows. Then give it a shortcut${mac() ? ", or name the apps and the websites it is for" : ", or name the apps it is for"}.</p><p>The words of each client go into a list of their own, under Client and project dictionaries.</p><p>To keep one client’s recordings from an assistant that works for another, ${guideLink("guide.md#two-clients", "read Two clients in the guide")}.</p><div class="acts">${pageButton("modes", "Open Modes")}</div>`],
  ["subtitles", "How do I get subtitles for a video?", ["subtitles", "srt", "vtt", "webvtt", "subtitle file", "closed captions", "caption file"],
    () => `<p>Drop the video on this window, or press Transcribe a file. When it is in History, open it, press More and choose Save as Subtitles, SRT. Meetings and voice notes have the same.</p><div class="acts">${pageButton("history", "Open History")}</div>`],
  ["account", "Do I need an account?", ["login", "sign up", "signup", "sign in", "log in", "password", "register", "account", "subscription"],
    () => `<p>No Talkies account is needed. Once the speech model is installed, you can dictate and record meetings offline. History stays on ${where()}.</p><p>Optional services such as Claude Code and Codex use their own sign-in. For local write-ups, choose a local writing model.</p><div class="acts">${settingButton("model", "Speech model")}${settingButton("notes_provider", "Write-ups")}</div>`],
  ["voice-memory", "How do I forget a voice?", ["voiceprint", "biometric", "recognition", "forget speaker", "remember voices", "privacy"],
    () => `<p>Talkies can label speakers in one meeting without remembering them. Voice memory starts off and is chosen separately from audio retention. With voice memory on, Talkies can learn your voice from saved dictations and keep a voiceprint for a speaker you name to recognise them in later meetings. Voiceprints stay on ${where()}.</p><p>Get permission before saving voices. Turning memory off stops future learning and recognition. To remove a saved speaker profile, open Meetings in ${esc(pageLabel("settings"))} and choose Forget voice next to the person. Names in transcripts stay.</p><div class="acts">${settingButton("remember_voices", "Voice memory")}</div>`],
  ["login", "Does it start by itself when I log in?", ["start at login", "open at login", "launch at startup", "start at startup", "autostart", "automatically start", "login item", "boot", "startup"],
    () => (mac() ? "<p>Yes, once Open at Login is ticked in Talkies’ menu, under its icon in the menu bar. Choose it there to turn it on or off.</p>" : "<p>Yes. The installer sets that up, and Talkies then waits in the background for your key.</p>")],
  ["bigger", "Can I make the text bigger?", ["bigger", "larger", "small letters", "zoom", "read", "eyes", "font"],
    () => `<p>Press ${keysHtml(mac() ? "⌘" : "Ctrl", "+")} for bigger and ${keysHtml(mac() ? "⌘" : "Ctrl", "−")} for smaller, on any page.</p><div class="acts">${settingButton("text_size", "Text size")}</div>`],
];

// The speech model is let go when it hasn't been used for a while, unless that is off.
function freedAfter() {
  const seconds = S.settings?.options?.model_idle_timeout_seconds;
  if (seconds === 0) return "";
  if (seconds === -1) return " or after 5–30 minutes without one, depending on available memory";
  const minutes = Math.max(1, Math.round(seconds / 60));
  return seconds ? ` or after ${fmt(minutes)} ${plural(minutes, "minute")} without one` : " or after a long pause";
}

function keepSentence() {
  const now = S.settings?.retention;
  if (!now?.audio) return "Talkies couldn’t check your retention settings.";
  const sound = (label, days) => {
    if (days === undefined) return "";
    if (days === null) return `${label} is removed after successful transcription.`;
    return `${label} stays ${days ? "for " + keepSpan(days) : "until you delete it"}.`;
  };
  return [
    textRetention(now),
    sound("Dictation audio", now.audio.dictation),
    sound("Voice note audio", now.audio.note),
    sound("Meeting audio", now.audio.meeting),
    "If transcription fails or returns no text, Talkies keeps the audio so you can try again.",
  ].filter(Boolean).join(" ");
}

// Questions, each with its answer under it while it is open: [id, question, , answer].
const askedRows = (rows) => `<div class="grp asked">${rows.map(([id, question, , answer]) => {
  const open = S.help.open === id;
  return `<div class="qa"><button type="button" class="qa-q" data-action="help-ask" data-id="${id}" data-focus="ask-${id}" aria-expanded="${open}"${open ? ` aria-controls="answer-${id}"` : ""}><span>${esc(question)}</span>${svg("down")}</button>${open ? `<div class="qa-a" id="answer-${id}">${answer()}</div>` : ""}</div>`;
}).join("")}</div>`;

function helpQuestions() {
  return `<div class="sh"><h2>What people ask</h2></div>${askedRows(QUESTIONS)}<p class="note">For everything else, press ${keysHtml(mac() ? "⌘" : "Ctrl", "K")} and type what you want in your own words. ${keysHtml("?")} shows the keys of this window.</p>`;
}

/* ---- what else it can do ---- */

// The guide on the web. Nothing is fetched from there: the link opens in the browser.
const GUIDE = "https://github.com/hmishra2250/talkies/blob/main/docs/";
const guideLink = (page, label, look = "link") => `<a class="${look}" href="${GUIDE}${page}" target="_blank" rel="noopener noreferrer">${label}</a>`;

/* What has a command and no page of its own, under what it is about: id (its command's name with
   "more-"), what somebody wants of it, other words for that (⌘K and Settings' search), what it does,
   the command to copy, and its page of the guide. */
const MORE = [
  ["Meetings", [
    ["more-clip", "Send a client only the two minutes that matter", ["clip", "cut", "excerpt", "extract", "highlight", "export a passage", "part of a recording", "send a part", "trim"],
      "Saves the sound, the text and the subtitles of one part of a meeting in a new folder. A meeting’s page does it too: press Share there, then Cut a clip.", "talkies clip 42 ~/Desktop/decision --start 90 --end 135", "meeting-clips.md"],
    ["more-transcribe", "Get the text of a recording, with who said what", ["speakers in a file", "tell voices apart", "interview", "podcast", "diarization", "subtitles with names", "transcribe a video"],
      "Tells the voices in an audio or video file apart, on this computer, as Speaker 1 and Speaker 2. The models for it come once, with talkies download-model voices.", "talkies transcribe interview.mp4 --speakers --output interview.srt", "file-speakers.md"],
    ["more-captions", "Read a call in two languages while people talk", ["captions", "translate", "translation", "live translation", "bilingual", "interpreter", "foreign language", "two languages", "live subtitles"],
      "Shows what is said and its translation side by side, from a writing model on this computer. Check names and numbers before you quote them.", "talkies captions --to French", "captions.md"],
    ["more-collection", "Give a client one page with every update", ["collection", "client updates", "publish", "web page", "status page", "client page", "portal", "report"],
      "Puts the write-ups you choose on one page, which you can bring up to date later. You see it before it is saved.", "talkies collection preview --ids 42 57 --title \"Project updates\"", "collections.md"],
    ["more-crm", "Put a meeting with its deal in your CRM", ["crm", "hubspot", "salesforce", "pipedrive", "deal", "contact", "customer", "account"],
      "Keeps the IDs of the deal, the contact and the company with a meeting, and sends them along when you send it to a webhook. You can add them in the window too: open the meeting, press “Find or do” at the top left, and type CRM.", "talkies crm 42 --deal DEAL-42 --contact CONTACT-9", "crm.md"],
  ]],
  ["Writing", [
    ["more-reply", "Answer a long thread by saying what you want", ["reply", "draft a reply", "answer an email", "respond", "thread", "conversation", "write back"],
      "Writes a reply from the messages you give it and one sentence of yours, with the model on this computer. It only shows it: you copy what you like.", "talkies reply 'Friday works, ask whether 2 pm is okay' --reference thread.txt", "context-replies.md"],
    ["more-visual", "Show what is wrong on a screen, and say it", ["visual", "screenshot", "screen shot", "picture", "image", "slide", "bug report", "mark up", "annotate"],
      "Makes one page of a picture and what you said about it, for a colleague or a coding agent. You choose the picture: Talkies never watches the screen for it.", "talkies visual --capture --instruction \"Move this button beside search\" --output issue.html", "visual-context.md"],
    ["more-draft", "Read a voice note while you are still talking", ["draft", "live typing", "words as i speak", "live preview", "real time"],
      "Shows the words of the voice note being recorded, as they come and change.", "talkies draft", "live-typing.md"],
    ["more-format", "Run what you dictate through a script of your own", ["format", "formatter", "script", "pipe", "json", "automation", "hook"],
      "Hands your last dictation, or each new one, to a program you wrote.", "talkies format --latest | my-formatter", "formatters.md"],
  ]],
  ["Your phone and your team", [
    ["more-inbox", "Bring in what you recorded on your phone", ["inbox", "phone", "iphone", "android", "voice memos", "mobile", "folder of recordings", "watch a folder", "recorder"],
      () => `Choose the folder in ${pageLabel("settings")}, Connections, and they come in by themselves. This does it once from a terminal: it lists them first, and --apply brings them in.`, "talkies inbox scan ~/Phone-recordings", "recording-inbox.md"],
    ["more-shared-words", "Spell names the same way as your whole team", ["shared words", "team dictionary", "team glossary", "shared dictionary", "company dictionary", "colleagues", "share my words", "company words"],
      "One of you puts a list of words in a folder you all have. The others see what changed, and say yes to it.", "talkies shared-words publish ~/Shared/Talkies-words.json", "shared-words.md"],
  ]],
];
const moreRows = () => MORE.flatMap(([, rows]) => rows);

const moreAnswer = (what, command, page) =>
  `<p>${esc(typeof what === "function" ? what() : what)}</p><div class="to-run"><code>${esc(command)}</code><button type="button" class="btn" data-action="setup-copy" data-text="${esc(command)}" data-focus="copy-${page}" aria-label="Copy the command">Copy</button></div>${/ (?:clip|crm|--ids) \d/.test(command) ? '<p>The number is the meeting’s own. It stands under the meeting’s title: press it there to copy it.</p>' : ""}<p>${guideLink(page, "Read how it works")}</p>`;

function helpMore() {
  const groups = MORE.map(([title, rows]) => `<p class="set-g">${esc(title)}</p>${askedRows(rows.map(([id, name, also, what, command, page]) => [id, name, also, () => moreAnswer(what, command, page)]))}`).join("");
  return `<div class="sh tall"><h2>What else Talkies can do</h2></div><p class="note">You run these in a terminal. If yours doesn’t know <code>talkies</code> yet, <button type="button" class="link" data-page-link="settings" data-setting="terminal" data-focus="help-command">put the command in place</button> in ${esc(pageLabel("settings"))}, Connections.</p>${groups}
    <p class="note">${guideLink("guide.md", "Read the whole guide")} or ${guideLink("workflows.md", "see how the parts work together for clients")}. Both open in your browser.</p>`;
}

/* ---- the page ---- */

function mountHelp() {
  nodes.page.innerHTML = '<div data-region="help-nothing"></div><div data-region="help-asked"></div><div data-region="help-more"></div>';
}

function updateHelp() {
  if (!region("help-nothing")) return;
  draw(region("help-nothing"), helpNothing());
  draw(region("help-asked"), helpQuestions());
  draw(region("help-more"), helpMore());
}

function openQuestion(id) {
  S.help.open = S.help.open === id ? "" : id;
  updateHelp();
}

// From ⌘K: the page, with that question open and under the keys.
async function goHelp(id = "") {
  S.help.open = id;
  if (S.page === "help") updateHelp();
  else go("help");
  await sleep(0);
  const at = id ? nodes.page.querySelector(`[data-focus="ask-${id}"]`) : null;
  if (!id) nodes.scroller.scrollTop = 0;
  at?.focus({ preventScroll: true });
  at?.scrollIntoView?.({ block: "center" });
}

// From the page somebody is on to the entry about it.
const helpLink = (id, label) => `<button type="button" class="link" data-action="help-open" data-id="${id}">${esc(label)}</button>`;

// What ⌘K finds of it: the page itself under what somebody types when nothing works, each question,
// and each thing Talkies can also do.
const helpCommands = () => [
  { id: "help", group: ABOUT_APP, name: "Nothing appears when I talk", also: ["help", "why nothing appeared", "not working", "doesn't work", "nothing happens", "no text", "no words", "broken", "problem", "it didn't write anything", "support", "troubleshoot", "trouble", "wrong", "not listening", "can't hear me"], icon: "ask", rare: true, detail: () => "Help looks for what is wrong", run: () => goHelp() },
  ...QUESTIONS.map(([id, name, also]) => ({ id: `help ${id}`, group: ABOUT_APP, name, also, icon: "ask", rare: true, detail: () => "Help", run: () => goHelp(id) })),
  ...moreRows().map(([id, name, also]) => ({ id: `help ${id}`, group: ABOUT_APP, name, also, icon: "next", rare: true, detail: () => "Help", run: () => goHelp(id) })),
];
