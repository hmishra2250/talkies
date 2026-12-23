"use strict";

/* Transcription: the language, the speech model and the microphone. A choice whose model isn't
   downloaded says so and waits for a click, which saves it and starts the download; the service
   uses the new model between recordings, without a restart. */
function speechRows(speech, service, loaded) {
  const pick = (input, label, choices, current) =>
    `<select class="pop" data-input="${input}" aria-label="${esc(label)}">${choices
      .map((choice) => `<option value="${esc(choice.value)}"${choice.value === current ? " selected" : ""}${choice.disabled ? " disabled" : ""}>${esc(choice.text)}</option>`)
      .join("")}</select>`;
  const pending = S.speechPending;
  const languages = speech.languages || [];
  const language = pending?.key === "language" ? pending.value : speech.language;
  const languageName = languages.find((choice) => choice.value === speech.language)?.label || speech.language;
  const languageChoices = languages.map((choice) => ({
    value: choice.value,
    text: choice.uses ? `${choice.label} (${choice.uses})` : choice.ready ? choice.label : `${choice.label} (needs ${choice.needs})`,
  }));
  const languageDetail =
    speech.language === "auto"
      ? /^qwen3-asr/i.test(speech.in_use || speech.model || "") // the model at work, if one is
        ? "Qwen3-ASR hears which language you speak"
        : !speech.in_use || /^(auto|parakeet)/i.test(speech.in_use)
          ? "Parakeet v3 hears which of its 25 European languages you speak. For Hindi, or Hindi mixed with English, choose Hindi"
          : "Whisper hears which language you speak"
      : speech.language
        ? "The language you dictate in"
        : "Whisper hears which language you speak";
  const models = speech.models || [];
  const model = pending?.key === "model" ? pending.value : speech.model;
  // A model's note ("Hindi + English, Hinglish"), "suggested" for the language, and whether it
  // still needs downloading, in one parenthesis.
  const modelText = (choice) => {
    if (!choice.speaks) return `${choice.label} (${speech.language === "auto" ? "English only" : `not for ${languageName}`})`;
    const parts = [choice.note, choice.suggested ? "suggested" : "", choice.downloaded ? "" : `not downloaded${choice.size ? `, ${sizeLabel(choice.size)}` : ""}`].filter(Boolean);
    return parts.length ? `${choice.label} (${parts.join("; ")})` : choice.label;
  };
  const modelChoices = models.map((choice) => ({
    value: choice.value,
    disabled: !choice.speaks && choice.value !== speech.model,
    text: modelText(choice),
  }));
  const chosenModel = models.find((choice) => choice.value === speech.model);
  const fr = (label, detail, control, tone = "") =>
    `<div class="fr"><span><b>${esc(label)}</b>${detail ? `<span class="s${tone}">${esc(detail)}</span>` : ""}</span>${control}</div>`;
  const rows = [
    fr("Language", languageDetail, pick("speech-language", "Language", languageChoices, language)),
    fr("Speech model", chosenModel ? `${chosenModel.description}. ${loaded}` : loaded, pick("speech-model", "Speech model", modelChoices, model)),
  ];
  // A choice for meetings waits under Meetings (meetingModelRows), not here.
  const waiting = pending && pending.key !== "meeting_model" && speechNeeds(speech, pending);
  if (waiting) {
    rows.push(
      `<div class="fr"><span><b>${esc(waiting)}</b></span><span class="acts" style="margin:0"><button type="button" class="btn pri" data-action="speech-confirm">Download and use</button><button type="button" class="btn" data-action="speech-cancel">Cancel</button></span></div>`,
    );
  }
  const download = service.model_download || {};
  if (service.model_download_for !== "meetings" && (download.state === "downloading" || download.state === "loading" || (download.state === "failed" && !service.model_ready))) {
    rows.push(speechDownloadRow(download));
  }
  if (speech.pending && service.state === "recording") rows.push(fr("Applies when this recording ends", "", "<span></span>"));
  rows.push(fr("Microphone", microphoneDetail(speech), pick("speech-microphone", "Microphone", microphoneChoices(speech), microphoneNow(speech)), speech.microphone_missing ? " warn" : ""));
  return rows;
}

// The microphone picker's parts, for Settings and for setup's own step.
function microphoneChoices(speech) {
  const auto = speech.automatic;
  return (speech.microphones || []).map((choice) => ({
    value: choice.value,
    text: choice.value === "auto" && auto ? `Automatic (${auto.label})` : MIC_KINDS[choice.kind] ? `${choice.label} (${MIC_KINDS[choice.kind]})` : choice.label,
  }));
}

function microphoneNow(speech) {
  return speech.microphone_missing ? "default" : speech.microphone;
}

function microphoneDetail(speech) {
  if (speech.microphone_missing) return `${speech.microphone} isn’t connected. Talkies uses the system default until it is.`;
  const auto = speech.automatic;
  return speech.microphone === "auto" && auto ? `Using ${auto.label}: ${auto.reason}` : "Used from the next recording, whenever it’s connected";
}

/* "Record it if it’s in my calendar" needs the calendar: without it every call is only offered, and
   the row under the choice says so, as Screen Recording's does under its switch. */
function calendarDetectionNote(settings, options) {
  if (options.meeting_detection !== "calendar" || !settings.calendar) return [];
  const state = S.calendar?.state;
  const text = !settings.calendar.names
    ? "Turn on Names meetings from your calendar, under Calendar below. Until then, every call is offered."
    : state && state !== "ok" && state !== "off"
      ? "Talkies can’t read your calendar now, so every call is offered."
      : "";
  return text ? [`<div class="fr"><span><b>Calendar</b><span class="s warn">${esc(text)}</span></span></div>`] : [];
}

/* Settings, Meetings: what became of the last calls ("Zoom call at 19:31: offered, not
   recorded"), so a call that wasn't recorded has an answer. Sentences from the service
   (call_log.py): the app's name and the times, never a title. */
function recentCallRows(settings) {
  const calls = settings.calls || [];
  if (!calls.length) return [];
  return [
    `<div class="fr"><span><b>Recent calls</b>${calls.map((call) => `<span class="s">${esc(call.text)}</span>`).join("")}</span></div>`,
  ];
}

/* Settings, Meetings: "Transcribe meetings with", the same model as dictation or another one
   (a Whisper on the GPU for quick dictation, Parakeet for meetings, say). Applies from the next
   meeting; one not downloaded waits for a click, as the Speech model picker's does. */
function meetingModelRows(speech, service) {
  const choices = speech?.meeting_models;
  if (!choices) return []; // an older service: meetings use dictation's model
  const pending = S.speechPending?.key === "meeting_model" ? S.speechPending : null;
  const current = pending ? pending.value : speech.meeting_model || "";
  const dictating = modelName(speech.in_use || service.model);
  const languageName = (speech.languages || []).find((choice) => choice.value === speech.language)?.label || speech.language;
  const options = choices
    .map((choice) => {
      const text = choice.value === ""
        ? `Same as dictation${dictating ? ` (${dictating})` : ""}`
        : !choice.speaks
          ? `${choice.label} (${speech.language === "auto" ? "English only" : `not for ${languageName}`})`
          : choice.downloaded
            ? choice.label
            : `${choice.label} (not downloaded${choice.size ? `, ${sizeLabel(choice.size)}` : ""})`;
      const off = !choice.speaks && choice.value !== speech.meeting_model ? " disabled" : "";
      return `<option value="${esc(choice.value)}"${choice.value === current ? " selected" : ""}${off}>${esc(text)}</option>`;
    })
    .join("");
  const chosen = choices.find((choice) => choice.value === (speech.meeting_model || ""));
  const notice = speech.meeting_notice;
  const detail = notice
    ? `${notice}, so meetings use ${dictating || "the dictation model"}.`
    : chosen && chosen.value
      ? `${chosen.description}. While a meeting records, when it’s saved and when it’s transcribed again. Applies from the next meeting`
      : "While a meeting records, when it’s saved and when it’s transcribed again. Voice notes use the dictation model";
  const rows = [
    `<div class="fr"><span><b>Transcribe meetings with</b><span class="s${notice ? " warn" : ""}">${esc(detail)}</span></span><select class="pop" data-input="meeting-model" aria-label="Transcribe meetings with">${options}</select></div>`,
  ];
  const waiting = pending && speechNeeds(speech, pending);
  if (waiting) {
    rows.push(
      `<div class="fr"><span><b>${esc(waiting)}</b></span><span class="acts" style="margin:0"><button type="button" class="btn pri" data-action="speech-confirm">Download and use</button><button type="button" class="btn" data-action="speech-cancel">Cancel</button></span></div>`,
    );
  }
  const download = service.model_download || {};
  const fetching = service.model_download_for === "meetings" && download.model === speech.meeting_needed && ["downloading", "loading", "failed"].includes(download.state);
  if (fetching) {
    rows.push(speechDownloadRow(download, "meeting-model-download"));
  } else if (!waiting && notice && chosen?.value && chosen.speaks && chosen.runs !== false && !chosen.downloaded) {
    rows.push(
      `<div class="fr"><span><b>Download ${esc(chosen.label)}</b><span class="s">${chosen.size ? `${esc(sizeLabel(chosen.size))}. ` : ""}Meetings use it once it’s here</span></span><button type="button" class="btn pri" data-action="meeting-model-download">Download</button></div>`,
    );
  }
  return rows;
}

// Microphones Automatic never picks, said so in the list (audio.rank_microphones).
const MIC_KINDS = { virtual: "virtual", phone: "iPhone, only when chosen", unplugged: "not plugged in", bluetooth: "Bluetooth" };

// What a choice still needs, in a sentence; "" when it can be used now.
function speechNeeds(speech, { key, value }) {
  if (key === "language") {
    const choice = (speech.languages || []).find((item) => item.value === value);
    if (!choice || choice.ready) return "";
    const size = sizeLabel(choice.size);
    return `${choice.label} needs ${choice.needs}, which isn’t downloaded yet${size ? ` (${size})` : ""}.`;
  }
  if (key === "model" || key === "meeting_model") {
    const choice = (speech[key === "model" ? "models" : "meeting_models"] || []).find((item) => item.value === value);
    if (!choice || choice.downloaded) return "";
    const size = sizeLabel(choice.size);
    return `${choice.label} isn’t downloaded yet${size ? ` (${size})` : ""}.`;
  }
  return "";
}

function speechDownloadRow(download, retry = "model-download") {
  const name = modelName(download.model);
  if (download.state === "failed") {
    const why = String(download.error || "Something went wrong").replace(/\.$/, "");
    return `<div class="fr"><span><b>Couldn’t download ${esc(name)}</b><span class="s err">${esc(why)}.</span></span><button type="button" class="btn pri" data-action="${retry}">Retry</button></div>`;
  }
  const percent = download.state === "loading" ? 100 : Math.max(0, Math.min(100, Number(download.percent) || 0));
  const detail =
    download.state === "loading"
      ? "Downloaded. Getting it ready…"
      : `${fmt(megabytes(download.done))}${download.total ? ` of ${fmt(megabytes(download.total))} MB` : " MB"}, ${percent}%`;
  return `<div class="fr"><span><b>Downloading ${esc(name)}</b><span class="s">${esc(detail)}</span><span class="meter" role="progressbar" aria-label="Speech model download" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${percent}"><i style="width:${percent}%"></i></span></span><span></span></div>`;
}

async function loadSpeech() {
  try {
    S.speech = await getJson("/api/speech");
  } catch {
    S.speech = null; /* an older service: the model as text */
  }
  if (S.page === "settings" || region("setup")) updatePage();
}

function chooseSpeech(key, value) {
  if (!S.speech) return;
  // A choice whose model isn't here changes nothing until the download is asked for.
  if (key !== "microphone" && speechNeeds(S.speech, { key, value })) {
    S.speechPending = { key, value };
    updatePage();
    return;
  }
  saveSpeech(key, value);
}

async function saveSpeech(key, value, { download = false } = {}) {
  S.speechPending = null;
  if (key === "microphone") Object.assign(S, { meter: null, micHeard: false }); // setup tests it afresh
  const before = S.speech?.model;
  try {
    const response = await sendJson("/api/options", "POST", { key, value });
    S.settings = response.settings || S.settings;
    if (download) await downloadModel(key === "meeting_model" ? { for: "meetings" } : {});
    await loadSpeech();
    const now = (S.speech?.models || []).find((choice) => choice.value === S.speech?.model);
    if (key === "language" && S.speech?.model !== before && now) showToast(`The speech model is now ${now.label}`);
    else if (key === "meeting_model") showToast(response.settings?.pending ? "Saved. It applies at the next meeting" : "Saved");
    else if (!download) showToast(S.service?.state === "recording" ? "Used from the next recording" : "Saved");
  } catch (error) {
    showToast(error.message, "error");
    await loadSpeech();
  }
}
