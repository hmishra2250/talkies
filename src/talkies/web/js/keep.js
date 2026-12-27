"use strict";

/* What Talkies keeps: three presets in plain words (retention.py). The same choice is offered in
   setup, before the first meeting, and in Settings with the switches it stands for. A choice that
   would delete audio already saved says how much and waits for a click. */

const KEEP_DAYS = [[7, "1 week"], [14, "2 weeks"], [30, "1 month"], [90, "3 months"], [365, "1 year"]];
const keepSpan = (days) => KEEP_DAYS.find(([n]) => n === days)?.[1] || `${fmt(days)} ${plural(days, "day")}`;

// What becomes of dictations that leave their folder, when they are kept for a time only.
const keptOutside = () => (S.settings?.retention?.words ? ` for ${keepSpan(S.settings.retention.words)} more` : "");

// Audio presets leave voice memory and the separate text expiry unchanged.
function textRetention(now) {
  return now.words
    ? `The words of a dictation stay on ${where()} for ${keepSpan(now.words)}, and are then deleted with the audio unless the dictation is in a folder. Voice notes and meeting text stay until deleted.`
    : `Text stays on ${where()} until you delete it.`;
}

function keepPresets(now) {
  return [
    ["everything", now.words ? "Keep audio" : "Everything", "Keep audio with each saved item. Voice memory is a separate choice."],
    ["audio_days", now.words ? "Keep audio for" : "All text, and audio for", "Delete older audio. Leave the separate voice memory choice unchanged."],
    ["text_only", "Only the text", "Remove new audio after successful transcription. Leave the separate voice memory choice unchanged."],
  ];
}

// What the settings amount to now, in a sentence, for a choice that is no preset (a new install's).
function keepNow(now) {
  const rules = new Map();
  for (const [mode, name] of [["dictation", "dictation"], ["note", "voice note"], ["meeting", "meeting"]]) {
    const days = now.audio?.[mode] ?? null;
    rules.set(days, [...(rules.get(days) || []), name]);
  }
  const parts = [...rules].map(([days, names]) => {
    const audio = `${names.join(" and ")} audio`;
    return days === null ? `no ${audio}` : days ? `${audio} for ${keepSpan(days)}` : `${audio} until you delete it`;
  });
  return `${now.words ? `the words of dictations for ${keepSpan(now.words)}, all other text` : "all text"}, ${parts.join(", and ")}`;
}

function keepNote(now) {
  const only = now?.preset === "text_only" ? " This choice leaves earlier audio and voice profiles in place. Existing expiry rules still apply." : "";
  const memory = typeof now?.voices === "boolean"
    ? now.voices ? "Voice memory is on. Get permission before remembering voices. " : "Voice memory is off. "
    : "";
  return `${memory}${now?.words ? textRetention(now) + " " : ""}Copies that have left Talkies aren’t covered. If transcription fails or returns no text, Talkies keeps the audio for retry even when audio saving is off.${only}`;
}

function keepConfirm() {
  const ask = S.keep.ask;
  if (!ask) return "";
  const n = ask.deletes;
  if (ask.words) {
    return `<div class="keep-ask" role="alert"><p><b>This deletes ${fmt(ask.words)} ${plural(ask.words, "dictation")} now, words and all.</b> ${ask.words === 1 ? "It is" : "They are"} older than ${esc(keepSpan(ask.body.days))}, and in no folder. This can’t be undone.</p><span class="acts"><button type="button" class="btn del" data-action="keep-confirm" data-focus="keep-confirm">Delete ${ask.words === 1 ? "it" : "them"}</button><button type="button" class="btn" data-action="keep-cancel">Keep ${ask.words === 1 ? "it" : "them"}</button></span></div>`;
  }
  return `<div class="keep-ask" role="alert"><p><b>This deletes the audio of ${fmt(n)} ${plural(n, "recording")} now.</b> ${n === 1 ? "It is" : "They are"} older than ${esc(keepSpan(ask.body.days))}. The text stays. This can’t be undone.</p><span class="acts"><button type="button" class="btn del" data-action="keep-confirm" data-focus="keep-confirm">Delete the audio</button><button type="button" class="btn" data-action="keep-cancel">Keep it</button></span></div>`;
}

// The three presets as radio buttons, for setup and the Meetings page.
function keepChoices() {
  const now = S.settings?.retention;
  if (!now) return "";
  const shown = S.keep.ask?.body.preset || now.preset;
  const days = S.keep.ask?.body.days || S.keep.days || now.days;
  const list = KEEP_DAYS.some(([n]) => n === days) ? KEEP_DAYS : [...KEEP_DAYS, [days, keepSpan(days)]];
  const rows = keepPresets(now).map(([key, label, detail]) => {
    const picker =
      key === "audio_days"
        ? ` <select class="pop" data-input="keep-days" data-focus="keep-days" aria-label="Keep audio for">${list.map(([n, name]) => `<option value="${n}"${n === days ? " selected" : ""}>${esc(name)}</option>`).join("")}</select>`
        : "";
    // The select sits beside the label, not in it: opening it must not press the radio.
    return `<div class="keep-row"><input type="radio" name="keep" id="keep-${key}" value="${key}" data-input="keep" data-focus="keep-${key}"${key === shown ? " checked" : ""} aria-describedby="keep-${key}-s"><span><span class="keep-name"><label for="keep-${key}">${esc(label)}</label>${picker}</span><span class="s" id="keep-${key}-s">${esc(detail)}</span></span></div>`;
  }).join("");
  return `<div class="keep" role="radiogroup" aria-label="What Talkies keeps">${rows}</div>${keepConfirm()}${switchRows(S.settings?.switches || {}, null, { only: new Set(["remember_voices"]) }).join("")}`;
}

// Settings, Privacy: the same choice in one row, above the switches it sets.
function keepRow() {
  const now = S.settings?.retention;
  if (!now) return [];
  const ask = S.keep.ask;
  const value = (preset, days) => (preset === "audio_days" ? `audio_days:${days}` : preset);
  const current = ask && !ask.body.setting ? value(ask.body.preset, ask.body.days) : value(now.preset, now.days);
  const audioLabel = now.words ? "Keep audio" : "All text, audio";
  const choices = [
    ["everything", now.words ? "Keep audio" : "Everything"],
    ...KEEP_DAYS.map(([n, name]) => [`audio_days:${n}`, `${audioLabel} for ${name}`]),
    ["text_only", "Only the text"],
  ];
  if (!choices.some(([key]) => key === current)) {
    choices.push(now.preset === "custom" ? ["custom", "Your own choice"] : [current, `${audioLabel} for ${keepSpan(now.days)}`]);
  }
  const rows = [
    `<div class="fr wraps" data-row="keep"><span><b>What to keep</b><span class="s">Sets audio retention below. Voice memory is chosen separately</span></span><select class="pop" data-input="keep-preset" data-focus="keep-preset" aria-label="What to keep">${choices
      .map(([key, name]) => `<option value="${key}"${key === current ? " selected" : ""}>${esc(name)}</option>`)
      .join("")}</select></div>`,
  ];
  if (ask && !ask.words) rows.push(`<div class="fr keep-fr">${keepConfirm()}</div>`);
  return rows;
}

// Before the first meeting, on the Meetings page: asked once, never in the way of recording.
function keepBeforeMeeting() {
  if (!S.settings?.retention || !S.meetings || S.meetings.length) return "";
  if (S.settings.retention.preset !== "custom" && !S.keep.asked) return "";
  S.keep.asked = true; // the choice stays on screen once made, so it can be changed
  return `<div class="sh"><h2>Before your first meeting: what should Talkies keep?</h2></div>
    <div class="grp pad">${keepChoices()}</div><p class="note">${keepNote(S.settings.retention)} Change it any time in ${pageLabel("settings")}.</p>`;
}

// What was kept until now, to be put back; null for a mix no single choice stands for.
function keepWas(body) {
  const now = S.settings?.retention;
  const days = body.setting ? S.settings?.options?.[body.setting] : now?.days;
  if (body.setting) return days === undefined ? null : { setting: body.setting, days };
  return !now || now.preset === "custom" ? null : { preset: now.preset, days };
}

async function saveKeep(body, { confirmed = false, step = true } = {}) {
  const was = keepWas(body);
  try {
    const response = await sendJson("/api/retention", "POST", { ...body, ...(confirmed ? { confirmed } : {}) });
    if (response.saved === false) {
      S.keep.ask = { body, deletes: Number(response.deletes) || 0, words: Number(response.deletes_words) || 0 };
    } else {
      S.keep.ask = null;
      if (S.setup && !body.setting && !S.setup.steps.includes("keep")) S.setup.steps.push("keep");
      await loadSettings();
      // Taken back, it asks again if that would delete anything.
      const put = (to) => async () => {
        await saveKeep(to, { step: false });
        return S.keep.ask ? "That would delete something: see the question on this page" : "";
      };
      if (confirmed) cannot(`${Number(response.deletes_words) ? "Those dictations were" : "The audio was"} deleted, which can’t be undone`);
      else if (step && !was) cannot("What Talkies kept before was a choice of your own: set it by hand");
      if (!step) return;
      if (confirmed && Number(response.deletes_words)) staleLists();
      if (confirmed || !was) showToast("Saved");
      else did({ said: "What Talkies keeps is changed", undone: "Talkies keeps what it did before", back: put(was), again: put(body) });
    }
  } catch (error) {
    S.keep.ask = null;
    showToast(error.message, "error");
  }
  redrawKeep();
  // Return must not delete a year of words by itself.
  if (S.keep.ask) nodes.page.querySelector(`[data-action="${S.keep.ask.words ? "keep-cancel" : "keep-confirm"}"]`)?.focus();
}

function redrawKeep() {
  if (S.page === "meetings") paintKeep();
  else updatePage();
}

function paintKeep() {
  paint("mtg-keep", keepBeforeMeeting());
}

// Handled here rather than in events.js's tables; true when it was one of these.
function keepChange(target) {
  const kind = target.dataset.input;
  if (kind === "keep") {
    const days = S.keep.days || S.settings?.retention?.days || 30;
    saveKeep({ preset: target.value, days });
  } else if (kind === "keep-days") {
    S.keep.days = Number(target.value);
    saveKeep({ preset: "audio_days", days: S.keep.days });
  } else if (kind === "keep-preset") {
    if (target.value === "custom") return true;
    const [preset, days] = target.value.split(":");
    saveKeep({ preset, days: Number(days) || S.settings?.retention?.days || 30 });
  } else if (kind === "option" && /^(dictation_text|\w+_audio)_retention_days$/.test(target.dataset.key || "")) {
    saveKeep({ setting: target.dataset.key, days: Number(target.value) });
  } else {
    return false;
  }
  return true;
}

async function keepAction(action) {
  if (action === "keep-confirm" && S.keep.ask) await saveKeep(S.keep.ask.body, { confirmed: true });
  else if (action === "keep-cancel") {
    S.keep.ask = null;
    redrawKeep();
  } else return false;
  return true;
}
