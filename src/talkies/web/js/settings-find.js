"use strict";

/* Finding a setting: the search over Settings' panes, which shows the rows themselves, and
   showSetting(id), which opens the pane a row is in and tints the row for a second. Both read the
   rows as they are drawn, so a row that isn't there now is never offered. */

// Other words people use for a row, by its name (data-row).
const SETTING_WORDS = {
  setup: "onboarding welcome start over first run wizard",
  help: "how do i broken not working nothing appears support question problem",
  text_size: "bigger larger font letters zoom magnify small big read see eyes enlarge",
  background: "theme dark light mode appearance colour color look gradient transparency",
  typing_wpm: "words per minute time saved insights",
  updates: "version upgrade new release build",
  check_for_updates: "version upgrade automatic new release",
  microphone: "mic input headset airpods bluetooth audio device",
  language: "hindi hinglish english spanish multilingual translate tongue languages",
  your_name: "you i me myself share email who am i",
  model: "whisper parakeet qwen nano cohere engine speech recognition stt asr accuracy download",
  native_language_beta: "nano german french spanish italian portuguese dutch polish multilingual beta",
  stable_live_words: "stable preview revisions flicker delay incremental streaming Parakeet",
  streaming_dictation: "experimental incremental streaming Parakeet cache latency",
  live_words: "preview captions overlay partial",
  copy_while_talking: "clipboard paste this that reference attach snippet code point",
  finish_when_quiet: "silence pause auto stop automatic end hands-free endpoint by itself do",
  sound_cues: "beep chime noise sound feedback effects",
  spoken_cues: "voice announcement start stop recording nudges dictation notes hands free",
  auto_analyze_meetings: "proactive automatic post-call summary summaries insights analysis notes decisions actions",
  meeting_timezone: "timezone date time title EST Eastern UTC daylight saving New York Kolkata",
  meeting_prompts: "voice announcement speak aloud start stop recording nudges",
  other_sound: "music volume mute duck spotify pause",
  max_dictation_minutes: "limit length maximum timeout",
  pill_position: "overlay bubble indicator move drag location floating bar hide",
  paste: "insert type clipboard copy",
  paste_where: "focus window switch cursor",
  look_over: "review check ramble long blocks think out loud before agent prompt it",
  fit_cursor: "spacing capital punctuation full stop period",
  readable_terminals: "claude code codex terminal ghostty iterm pasted text collapse",
  voice_routing: "switch app send to slack",
  app_aliases: "alias nickname",
  cleanup_level: "filler um umm uh er tidy raw verbatim punctuation polish",
  remove_fillers: "um umm uh er filler",
  remove_verbal_tics: "you know like filler",
  backtrack: "correction scratch that",
  shadow_provider: "shadow cleanup compare second experimental side by side",
  press_enter_command: "return submit send",
  return_finishes: "enter submit send hands-free shift finish key",
  spoken_edits: "command voice undo delete change scratch spoken",
  spoken_commands: "punctuation comma full stop period new line",
  "coding-agents": "claude code codex cursor terminal editor developer programming prompt spoken code mentions readable paste",
  spoken_code: "camel snake case programming developer",
  spoken_numbers: "digits port version developer",
  hide_words_in_menu: "menu bar privacy screen sharing hidden recent",
  pause_key: "hold break stop hotkey",
  command_key: "hotkey shortcut edit by voice change rewrite selected text selection instruction",
  agent_key: "answer reply question claude code codex cursor terminal tmux waiting hotkey jump coding agents",
  latin_hindi: "hinglish roman script devanagari transliterate",
  file_mentions: "at file path claude code cursor",
  learn_from_edits: "correction dictionary vocabulary words",
  spell_vocabulary: "dictionary vocabulary words names",
  context_awareness: "names screen context accessibility awareness",
  screen_ocr: "ocr screenshot screen recording context",
  edit_provider: "ai llm claude codex chatgpt ollama lm studio command mode rewrite model by voice editing selected text local",
  check_edits: "guard safety ai hallucination",
  transform_new: "prompt command translate shortcut selected text",
  "rewrite-new": "prompt tone ai per app",
  "style-new": "tone per app",
  "style-messages": "tone formal casual slack whatsapp full stop",
  "style-email": "tone formal casual mail",
  "style-code": "tone terminal editor",
  "style-other": "tone browser documents",
  hold_key: "hotkey shortcut push to talk fn trigger change hold",
  shortcuts: "hotkey keyboard keys",
  hold_hotkey: "hotkey disable talk key off",
  correct_key: "say the right word wrong misheard fix by voice shift hotkey shortcut",
  read_key: "text to speech tts speak listen selected hotkey",
  note_key: "hotkey shortcut memo",
  panel_key: "hotkey shortcut search history clipboard spotlight overlay paste",
  talk_button: "side button back forward",
  meeting_detection: "zoom teams meet facetime call automatic record detect",
  always_record: "zoom teams meet automatic",
  stop_with_call: "end hang up zoom teams meet",
  open_live_panel: "live transcript window captions chat",
  recent_calls: "history missed detected",
  system_audio_app: "bundle id call audio only one app zoom teams browser tab",
  meeting_model: "whisper parakeet qwen engine model download",
  live_transcription: "real time live",
  separate_channels: "overlap crosstalk microphone two people interruptions adaptive echo",
  adaptive_channels: "overlap crosstalk microphone adaptive echo",
  separate_speakers: "diarization diarisation who said voices",
  speaker_separation: "diarization diarisation nemotron pyannote",
  live_speakers: "diarization diarisation who is talking",
  remember_voices: "voiceprint recognise recognize speaker identify name naming a person people",
  search_by_meaning: "semantic search ask embeddings",
  search_by_meaning_older: "semantic search history",
  notes_provider: "summary summarise summarize ai llm claude codex chatgpt ollama minutes write-up without an account on this computer mac local model",
  notes_model_url: "ollama lm studio llama address port",
  "template-new": "summary format prompt sections write-up",
  "folder-new": "organise organize group project",
  calendar_names: "google outlook event title invite next call next meeting upcoming agenda brief prepare",
  calendar_source: "google outlook ical ics",
  meeting_brief: "prepare agenda reminder",
  meeting_reminder: "notification join alert",
  "destination-new": "slack notion zapier webhook integration export share",
  terminal: "talkies cli command line shell path type clip captions subtitles inbox phone collection publish crm hubspot reply visual screenshot draft format shared words",
  "assistant-claude-code": "mcp ai connect agent anthropic terminal",
  "assistant-claude-desktop": "mcp ai connect agent anthropic chat",
  "assistant-codex": "mcp ai connect agent openai chatgpt terminal",
  "assistant-cursor": "mcp ai connect agent editor",
  mcp_allow_changes: "mcp agent claude codex cursor names dictionary",
  mcp_ask_by_voice: "mcp agent claude codex question",
  recording_folders: "phone iphone android voice memos inbox watch folder airdrop icloud import audio walk memo mobile",
  "move-from": "import migrate superwhisper wispr macwhisper hex hexwords dictionary file csv json export switch",
  never_send: "offline cloud network internet private local telemetry",
  what_left: "log record audit network sent",
  things: "export backup folder import bring move disk space size storage finder files",
  offline: "network internet download",
  keep: "retention delete after storage disk space history",
  keep_dictation_audio: "recordings save delete storage",
  keep_note_audio: "recordings save delete storage",
  keep_meeting_audio: "recordings save delete storage",
  dictation_text_retention_days: "retention delete words text after days week month automatically forget erase privacy deleted by themselves itself",
  dictation_audio_retention_days: "retention delete after days storage disk space",
  note_audio_retention_days: "retention delete after days storage disk space",
  meeting_audio_retention_days: "retention delete after days storage disk space",
  history_count: "statistics total number",
  restore_clipboard: "copy paste",
  clipboard_restore_delay_ms: "copy paste old text wrong slow",
  dictation_text: "chunks speed latency fast accuracy battery",
  recorder: "ffmpeg audio capture",
  sample_rate: "khz quality audio",
  channels: "mono stereo audio",
  model_idle_timeout_seconds: "memory ram unload idle",
  device: "gpu cuda cpu graphics nvidia",
  compute_type: "quantization int8 float16 memory",
  cpu_threads: "cores processor performance",
  beam_size: "accuracy beam speed",
  vad_filter: "vad pause hallucination",
  initial_prompt: "glossary vocabulary hint names",
};

// A row that is only there with another's choice made: a link to it lands on that one instead.
const SETTING_WITH = {
  app_aliases: "voice_routing",
  voice_routing_return: "voice_routing",
  speaker_separation: "separate_speakers",
  adaptive_channels: "separate_channels",
  live_speakers: "separate_speakers",
  search_by_meaning_older: "search_by_meaning",
  dictation_audio_retention_days: "keep_dictation_audio",
  note_audio_retention_days: "keep_note_audio",
  meeting_audio_retention_days: "keep_meeting_audio",
  meeting_brief: "calendar_names",
  meeting_reminder: "calendar_names",
  calendar_ics: "calendar_source",
  shadow_model: "shadow_provider",
  edit_provider_model: "edit_provider",
  terminal: "mcp_allow_changes",
  ...Object.fromEntries(["remove_fillers", "remove_verbal_tics", "backtrack", "spoken_lists", "spell_vocabulary", "context_awareness"].map((key) => [key, "cleanup_level"])),
};

const plainText = (html) =>
  html
    .replace(/<(select|textarea)\b[\s\S]*?<\/\1>|<[^>]*>/g, " ")
    .replace(/&lt;/g, "<").replace(/&gt;/g, ">").replace(/&quot;/g, '"').replace(/&#0?39;/g, "'").replace(/&nbsp;/g, " ").replace(/&amp;/g, "&")
    .replace(/\s+/g, " ").trim();

/* Every row there is now, in the order of the panes: { id, title, detail, pane, paneName, group,
   html }. A row's own html takes in what is drawn under it (a download, a question to answer). */
function settingRows() {
  const rows = [];
  for (const [pane, name] of PANES) {
    paneGroups(pane).forEach(([title, parts, , whole], index) => {
      let row = null;
      for (const html of parts) {
        const id = html.match(/^\s*<(?:div|form)\b[^>]*\bdata-row="([^"]*)"/)?.[1];
        if (id === undefined && row) {
          row.html += html;
          continue;
        }
        row = {
          id: plainText(id || ""),
          title: plainText(html.match(/<b>([\s\S]*?)<\/b>/)?.[1] || title),
          detail: plainText(html.match(/<span class="s[^"]*"[^>]*>([\s\S]*?)<\/span>/)?.[1] || ""),
          pane,
          paneName: name,
          group: title,
          place: `${pane} ${index}`,
          whole: Boolean(whole),
          html,
        };
        rows.push(row);
      }
    });
  }
  return rows;
}

const wordsOf = (text) =>
  String(text).normalize("NFKD").replace(/[\u0300-\u036f’']/g, "").toLowerCase().split(/[^\p{L}\p{N}]+/u).filter(Boolean);

// How well each word of the question fits a row: its title first, then the other words people
// use, what it says, the group over it, and last the choices in its menu.
function fits(row, asked) {
  const choices = [...row.html.matchAll(/<option\b[^>]*>([^<]*)/g)].map((match) => match[1]).join(" ");
  const titled = wordsOf(row.title);
  const places = [
    [titled, 8],
    [wordsOf(SETTING_WORDS[row.id] || ""), 6],
    [wordsOf(row.group), 4],
    [wordsOf(plainText(row.html)), 3],
    [wordsOf(plainText(choices)), 2],
  ];
  let score = 0;
  for (const word of asked) {
    let best = 0;
    if (titled[0]?.startsWith(word)) score += 2; // "mic" is Microphone before "… your mic …"
    for (const [words, worth] of places) {
      if (word.length < 3 && worth < 6) continue; // two letters are in everything
      if (words.includes(word)) best = Math.max(best, worth + 1);
      else if (words.some((one) => one.startsWith(word))) best = Math.max(best, worth);
      else if (word.length > 3 && worth > 3 && words.some((one) => one.includes(word))) best = Math.max(best, 1);
    }
    if (!best) return 0;
    score += best;
  }
  return score;
}

/* The rows a search finds, best first. Words that only join others ("the", "for") are left out
   unless there is nothing else. */
const JOINING = new Set(["a", "an", "the", "of", "to", "for", "in", "on", "my", "is", "and", "or"]);
function findSettings(query, rows = settingRows()) {
  const all = wordsOf(query);
  const telling = all.filter((word) => !JOINING.has(word));
  const asked = telling.length ? telling : all;
  if (!asked.length) return [];
  return rows
    .map((row, order) => ({ ...row, order, score: fits(row, asked) }))
    .filter((row) => row.score)
    .sort((a, b) => b.score - a.score || a.order - b.order);
}

/* What was looked for here and is somewhere else: a page, the lists for clients, or what Help says,
   by the names ⌘K has for them. The three that fit best. */
const elsewhere = () => [...COMMANDS.filter((one) => ["word-lists", "file"].includes(one.id) && can(one)), ...pageCommands().filter((one) => one.page !== "settings"), ...helpCommands()];
function findElsewhere(query) {
  return elsewhere()
    .map((command, order) => ({ command, order, fit: fitsName(query, { name: commandName(command), also: command.also }) }))
    .filter(({ fit }) => fit && fit.tier <= OTHER_NAME)
    .sort((a, b) => a.fit.tier - b.fit.tier || a.fit.at - b.fit.at || a.order - b.order)
    .slice(0, 3)
    .map(({ command }) => command);
}

function elsewhereHtml(query) {
  const found = findElsewhere(query);
  if (!found.length) return "";
  const row = (command) => `<div class="fr"><span><b>${esc(commandName(command))}</b><span class="s">${esc(command.page ? "A page of its own" : command.detail?.() || "")}</span></span><button type="button" class="btn" data-action="set-elsewhere" data-id="${esc(command.id)}" aria-label="Open ${esc(commandName(command))}">Open</button></div>`;
  return `<div class="sh"><h2>Not in ${esc(pageLabel("settings"))}, but in Talkies</h2></div><div class="grp">${found.map(row).join("")}</div>`;
}

/* The rows found, working where they are, under the name of the pane they are in: the pane with
   the best one first. Then what is found elsewhere. */
function foundHtml(query) {
  const rows = settingRows();
  const found = findSettings(query, rows);
  const beside = elsewhereHtml(query);
  if (!found.length && beside) return `<p class="sr-only" role="status">No setting, but found elsewhere</p>${beside}`;
  if (!found.length) {
    return `<div class="set-none"><p class="set-t">No setting has “${esc(query)}”</p><p class="note">Try another word for it, or a shorter one: “mic”, “paste”, “delete”.</p><button type="button" class="btn" data-action="set-clear">Clear the search</button></div>`;
  }
  const panes = [...new Set(found.map((row) => row.pane))];
  const parts = panes.map((pane) => {
    const here = found.filter((row) => row.pane === pane);
    const done = new Set();
    const cards = [];
    let loose = [];
    for (const row of here) {
      if (!row.whole) {
        loose.push(row.html);
        continue;
      }
      if (done.has(row.place)) continue;
      done.add(row.place);
      if (loose.length) cards.push(["", loose.join("")]);
      loose = [];
      cards.push([row.group, rows.filter((one) => one.place === row.place).map((one) => one.html).join("")]);
    }
    if (loose.length) cards.push(["", loose.join("")]);
    return `<div class="sh"><h2>${esc(paneName(pane))}</h2><button type="button" class="link" data-action="set-show" data-id="${esc(here[0].id)}" aria-label="Show in ${esc(paneName(pane))}">Show there</button></div>${cards.map(([title, card]) => `${title ? `<p class="set-g">${esc(title)}</p>` : ""}<div class="grp">${card}</div>`).join("")}`;
  });
  return `<p class="sr-only" role="status">${fmt(found.length)} ${plural(found.length, "setting")} found</p>${parts.join("")}${beside}`;
}

/* ---------- to a row ---------- */

/* Opens Settings at one row, or at a group by its title, and tints it for about a second. For
   links from other pages (data-page-link="settings" data-setting="<row>") and for the palette,
   which has the rows and their names from settingRows(). */
function showSetting(id) {
  S.set.land = id;
  go("settings"); // route() lands on it, and again once Settings has loaded
}

function settingAt(id, rows = settingRows()) {
  return rows.find((row) => row.id === id) || rows.find((row) => row.group === id) || (SETTING_WITH[id] ? settingAt(SETTING_WITH[id], rows) : null);
}

function landOnSetting() {
  const row = S.set.land && settingAt(S.set.land);
  if (!row) return;
  if (S.set.query || S.set.pane !== row.pane) openPane(row.pane);
  const group = row.id !== S.set.land && row.group === S.set.land;
  const quoted = String(row.id).replace(/["\\]/g, "\\$&");
  const at = group ? region(`group ${row.group}`) : nodes.page.querySelector(`[data-row="${quoted}"]`);
  if (!at) return;
  at.scrollIntoView?.({ block: group ? "start" : "center" });
  tintRow(group ? at.nextElementSibling : at);
}

function tintRow(row) {
  // Not a class: the page would be drawn again for it, and a redraw would take it away.
  row?.animate?.([{ backgroundColor: "var(--set-tint)" }, { backgroundColor: "var(--set-tint)", offset: 0.65 }, { backgroundColor: "transparent" }], { duration: 1200, easing: "linear" });
}

/* ---------- clicks, typing and keys ---------- */

function settingsAction(action, target) {
  if (action === "set-pane") openPane(target.dataset.pane);
  else if (action === "set-size") nativePost({ size: Number(target.dataset.step) });
  else if (action === "set-show") showSetting(target.dataset.id);
  else if (action === "set-elsewhere") runCommand(elsewhere().find((one) => one.id === target.dataset.id));
  else if (action === "set-clear") searchSettings("", { focus: true });
  else if (action === "set-more") {
    const { id } = target.dataset;
    if (!S.set.more.delete(id)) S.set.more.add(id);
    updatePage();
  }
}

const searchField = () => nodes.page.querySelector('[data-input="set-query"]');

// What is typed redraws the page around the field, never the field: a word being composed (Hindi,
// or a dictation going in) isn't cut off.
function searchSettings(query, { focus = false } = {}) {
  S.set.query = query;
  const field = searchField();
  if (field && field.value !== query) field.value = query;
  draw(region("set-nav"), settingsNav(), { now: true });
  draw(region("set-body"), settingsBody(), { now: true });
  nodes.scroller.scrollTop = 0;
  if (focus) field?.focus();
}

function settingsKey(event) {
  if (S.page !== "settings" || event.defaultPrevented) return;
  const { key, target } = event;
  const stop = () => event.preventDefault();
  const plain = !event.metaKey && !event.ctrlKey && !event.altKey;
  if (key.toLowerCase() === "f" && (mac() ? event.metaKey && !event.ctrlKey : event.ctrlKey) && !event.altKey && !event.shiftKey) {
    stop();
    searchField()?.focus();
    searchField()?.select?.();
  } else if (key === "/" && plain && !typesText(target)) {
    stop();
    searchField()?.focus();
  } else if (target.dataset?.input === "set-query") {
    if (key === "Escape") {
      stop();
      if (S.set.query) searchSettings("");
      else target.blur();
    } else if ((key === "ArrowDown" || key === "Enter") && plain && !event.isComposing) {
      stop();
      const first = S.set.query.trim() ? region("set-body")?.querySelector(".grp :is(button, select, input, a[href], textarea)") : nodes.page.querySelector('.set-item[aria-current="page"]');
      first?.focus();
    }
  } else if (target.dataset?.action === "set-pane" && plain) {
    const at = PANES.findIndex(([id]) => id === target.dataset.pane);
    const to = { ArrowDown: at + 1, ArrowUp: at - 1, Home: 0, End: PANES.length - 1 }[key];
    if (to === undefined || !PANES[to]) return;
    stop();
    openPane(PANES[to][0]);
    nodes.page.querySelector(`[data-pane="${PANES[to][0]}"]`)?.focus();
  }
}
document.addEventListener("keydown", settingsKey);
