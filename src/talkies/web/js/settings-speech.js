"use strict";

/* Speech: the microphone, the language and the speech model. A choice whose model isn't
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
  const chosenModel = models.find((choice) => choice.value === model);
  const active = speech.in_use || service.model;
  const differs = service.model_ready !== false && active && (service.model_upgrade || (model !== "auto" && active !== model));
  const modelDetail = `${speechModelDetail(chosenModel)}${loaded}${differs ? `. Currently using ${modelName(active)}` : ""}`;
  const rows = [
    settingRow("microphone", "Microphone", microphoneDetail(speech), pick("speech-microphone", "Microphone", microphoneChoices(speech), microphoneNow(speech)), { tone: speech.microphone_missing ? " warn" : "" }),
    settingRow("language", "Language", languageDetail, pick("speech-language", "Language", languageChoices, language)),
    settingRow("model", "Speech model", modelDetail, pick("speech-model", "Speech model", modelChoices, model)),
  ];
  if (models.some(choice => choice.value === "cohere-transcribe-2.0-nano-gguf") || S.settings?.switches?.native_language_beta) {
    rows.push(...switchRows(S.settings?.switches || {}, "native-language"));
  }
  if (!pending && !["downloading", "loading"].includes(service.model_download?.state)) {
    rows.push(speechModelSuggestions(speech), cachedModelChoices(speech));
  }
  // A choice for meetings waits under Meetings (meetingModelRows), not here.
  const waiting = pending && pending.key !== "meeting_model" && speechNeeds(speech, pending);
  if (waiting) {
    rows.push(
      `<div class="fr"><span><b>${esc(waiting)}</b></span><span class="acts" style="margin:0"><button type="button" class="btn pri" data-action="speech-confirm">Download and use</button><button type="button" class="btn" data-action="speech-cancel">Cancel</button></span></div>`,
    );
  }
  const download = service.model_download || {};
  const busy = ["downloading", "loading"].includes(download.state);
  const needed = service.model_upgrade || (!service.model_ready && service.model_needed);
  const failed = service.model_download_for !== "meetings" && download.state === "failed" && (download.model === service.model_needed || (!service.model_ready && !service.model_needed));
  if ((service.model_download_for !== "meetings" && busy) || failed) {
    rows.push(speechDownloadRow(download));
  } else if (!waiting && !busy && needed) {
    const size = sizeLabel(service.model_size);
    rows.push(
      `<div class="fr"><span><b>Download ${esc(modelName(needed))}</b><span class="s">${size ? `${esc(size)}. ` : ""}Dictation uses it once it’s here</span></span><button type="button" class="btn pri" data-action="model-download">Download</button></div>`,
    );
  }
  if (speech.pending && service.state === "recording") rows.push(`<div class="fr"><span><b>Applies when this recording ends</b></span><span></span></div>`);
  return rows;
}

// The same model explanation before confirmation in Settings and setup.
function speechModelDetail(choice) {
  if (!choice) return "";
  const nativeNano = choice.value === "cohere-transcribe-2.0-nano-gguf";
  const sentences = [String(choice.description || "").replace(/[.\s]+$/, "")];
  if (choice.experimental && /^cohere-/.test(choice.value) && !/experimental/i.test(choice.description || "")) {
    sentences.push(nativeNano
      ? "Experimental dictation. Seven more languages need the beta switch and an explicit language choice. Meetings and voice notes use their own model"
      : "Experimental English dictation. Meetings and voice notes use their own model");
  }
  if (!choice.downloaded && choice.weights_size) {
    const runtime = nativeNano ? "the native runtime" : /^cohere-/.test(choice.value) ? "the shared Cohere runtime" : "its runtime";
    sentences.push(`${sizeLabel(choice.weights_size)} model files${choice.runtime_size ? ` + about ${sizeLabel(choice.runtime_size)} for ${runtime}` : ""}`);
  }
  if (!choice.downloaded && choice.runtime_size && choice.runtime_note) {
    sentences.push(String(choice.runtime_note).replace(/[.\s]+$/, ""));
  }
  return sentences.filter(Boolean).map(sentence => `${sentence}. `).join("");
}

function speechModelSuggestions(speech, setup = false) {
  const choices = (speech?.models || []).filter(choice => choice.speaks
    && ["cohere-transcribe-2.0-nano-4bit", "cohere-transcribe-2.0-4bit"].includes(choice.value)
    && choice.value !== speech.model
    && !(speech.cached_models || []).some(cached => cached.value === choice.value));
  if (!choices.length) return "";
  const detail = "Experimental English dictation. Nano uses less space and is suited to short dictation. Large had fewer transcription errors in our tests.";
  const buttons = choices.map(choice => `<button type="button" class="btn" data-action="speech-preview" data-model="${esc(choice.value)}" aria-label="Choose ${esc(choice.label)}">Choose ${esc(choice.label.replace(/^Cohere /, ""))}</button>`).join("");
  return setup
    ? `<div class="model-offer"><div><b>Try Cohere</b></div><p class="p">${detail}</p><div class="acts">${buttons}</div></div>`
    : `<div class="fr"><span><b>Try Cohere</b><span class="s">${detail}</span></span><span class="acts" style="margin:0">${buttons}</span></div>`;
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
    ? "Turn on “Names meetings from your calendar”. Until then, every call is offered."
    : state && state !== "ok" && state !== "off"
      ? "Talkies can’t read your calendar now, so every call is offered."
      : "";
  const show = `<button type="button" class="link" data-page-link="settings" data-setting="calendar_names">Show it</button>`;
  return text ? [`<div class="fr"><span><b>Calendar</b><span class="s warn">${esc(text)}</span></span>${show}</div>`] : [];
}

/* Settings, Meetings: what became of the last calls ("Zoom call at 19:31: offered, not
   recorded"), so a call that wasn't recorded has an answer. Sentences from the service
   (call_log.py): the app's name and the times, never a title. */
function recentCallRows(settings) {
  const calls = settings.calls || [];
  if (!calls.length) return [];
  return [
    `<div class="fr" data-row="recent_calls"><span><b>Recent calls</b>${calls.map((call) => `<span class="s">${esc(call.text)}</span>`).join("")}</span></div>`,
  ];
}

/* Settings, Meetings: "Transcribe meetings with", the same model as dictation or another one
   (a Whisper on the GPU for quick dictation, Parakeet for meetings, say). Applies from the next
   meeting; one not downloaded waits for a click, as the Speech model picker's does. */
function meetingModelRows(speech, service) {
  const choices = speech?.meeting_models;
  if (!choices) return speechStatusRows("meeting_model_status"); // an older service: meetings use dictation's model
  const pending = S.speechPending?.key === "meeting_model" ? S.speechPending : null;
  const current = pending ? pending.value : speech.meeting_model || "";
  const dictating = modelName(speech.in_use || service.model);
  const cohere = speech.meetings_apart ?? /^cohere-/.test(speech.model || "");
  const languageName = (speech.languages || []).find((choice) => choice.value === speech.language)?.label || speech.language;
  const options = choices
    .map((choice) => {
      const text = choice.value === ""
        ? cohere ? `${choice.label}${choice.downloaded ? "" : ` (not downloaded${choice.size ? `, ${sizeLabel(choice.size)}` : ""})`}` : `Same as dictation${dictating ? ` (${dictating})` : ""}`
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
    ? cohere ? notice : `${notice}, so meetings use ${dictating || "the dictation model"}.`
    : chosen && chosen.value
      ? `${chosen.description}. Used from the next meeting`
      : cohere ? chosen?.description || "Meetings and voice notes use Parakeet v3"
      : "Voice notes use the dictation model";
  const limit = !notice && chosen?.note ? `. ${chosen.note}` : "";
  const rows = [
    ...speechStatusRows("meeting_model_status"),
    `<div class="fr" data-row="meeting_model"><span><b>Transcribe meetings with</b><span class="s${notice ? " warn" : ""}">${esc(detail + limit)}</span></span><select class="pop" data-input="meeting-model" aria-label="Transcribe meetings with">${options}</select></div>`,
  ];
  const waiting = pending && speechNeeds(speech, pending);
  if (waiting) {
    rows.push(
      `<div class="fr"><span><b>${esc(waiting)}</b></span><span class="acts" style="margin:0"><button type="button" class="btn pri" data-action="speech-confirm">Download and use</button><button type="button" class="btn" data-action="speech-cancel">Cancel</button></span></div>`,
    );
  }
  const download = service.model_download || {};
  const needed = choices.find(choice => choice.value === speech.meeting_needed) || chosen;
  const fetching = service.model_download_for === "meetings" && download.model === speech.meeting_needed && ["downloading", "loading", "failed"].includes(download.state);
  if (fetching) {
    rows.push(speechDownloadRow(download, "meeting-model-download"));
  } else if (!waiting && notice && needed?.value && needed.speaks && needed.runs !== false && (!needed.downloaded || speech.meeting_load_failed)) {
    const retry = speech.meeting_load_failed && needed.downloaded;
    const title = retry ? `Try ${needed.label} again` : `Download ${needed.label}`;
    const detail = retry ? "Retry when you start the next recording. No download needed."
      : `${needed.size ? `${sizeLabel(needed.size)}. ` : ""}Meetings use it once it’s here`;
    rows.push(
      `<div class="fr"><span><b>${esc(title)}</b><span class="s">${esc(detail)}</span></span><button type="button" class="btn pri" data-action="meeting-model-download">${retry ? "Try again" : "Download"}</button></div>`,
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

// The smaller file was gone or not as it should be: why the size went up.
const largerCopy = (download) => (download?.larger ? ". The smaller file couldn’t be used, so this is the larger one" : "");

function speechDownloadRow(download, retry = "model-download") {
  const name = modelName(download.model);
  if (download.state === "failed") {
    const why = String(download.error || "Something went wrong").replace(/\.$/, "");
    return `<div class="fr"><span><b>Couldn’t ${download.load_failed ? "load" : "download"} ${esc(name)}</b><span class="s err">${esc(why)}.</span></span><button type="button" class="btn pri" data-action="${retry}">Try again</button></div>`;
  }
  const percent = download.state === "loading" ? 100 : Math.max(0, Math.min(100, Number(download.percent) || 0));
  const detail =
    download.state === "loading"
      ? "Downloaded. Getting it ready…"
      : `${fmt(megabytes(download.done))}${download.total ? ` of ${fmt(megabytes(download.total))} MB` : " MB"}, ${percent}%${largerCopy(download)}`;
  return `<div class="fr"><span><b>${download.state === "loading" ? "Loading" : "Downloading"} ${esc(name)}</b><span class="s">${esc(detail)}</span><span class="meter" role="progressbar" aria-label="Speech model download" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${percent}"><i style="width:${percent}%"></i></span></span><span></span></div>`;
}

function speechStatusRows(id = "speech_status") {
  if (!S.speechError) return [];
  const detail = `${S.speechError}.${S.speech ? " Showing the last settings Talkies returned." : ""}`;
  return [settingRow(id, "Couldn’t load speech settings", detail, '<button type="button" class="btn" data-action="speech-retry">Try again</button>', { tone: " warn" })];
}

async function loadSpeech() {
  try {
    S.speech = await getJson("/api/speech", { within: 8000 });
    S.speechError = "";
  } catch (error) {
    if (error.message === "HTTP 404" || error.body?.error === "Not found") {
      S.speech = null; // an older service: the model as text
      S.speechError = "";
    } else {
      S.speechError = error.message.replace(/\.$/, ""); // keep the last known choices
    }
  }
  if (S.page === "settings" || region("setup")) updatePage();
}

function chooseSpeech(key, value) {
  if (!S.speech) return;
  if (region("setup") && S.step === "model") {
    if (S.setupSavingSpeech || S.modelAsked || fetchingModel()) return;
    S.modelRefused = "";
    if (value === S.speech[key]) {
      S.speechPending = null;
      updatePage();
      return;
    }
  }
  // A choice whose model isn't here changes nothing until the download is asked for.
  if (key !== "microphone" && speechNeeds(S.speech, { key, value })) {
    S.speechPending = { key, value };
    updatePage();
    return;
  }
  saveSpeech(key, value);
}

// Which models a language changed, in a sentence or two: never one the user chose without a word.
function modelsChanged(was) {
  const { model, models = [], meetings_apart: apart, meeting_model: meetings, meeting_models: forMeetings = [] } = S.speech || {};
  const label = (choices, value) => choices.find((choice) => choice.value === value)?.label || value;
  const meetingDefault = (apart ?? /^cohere-/.test(model || ""))
    ? label(forMeetings, "") || "Parakeet v3" : "the same model as dictation";
  return [
    model && model !== was.model ? `The speech model is now ${label(models, model)}` : "",
    meetings === was.meeting_model || meetings === undefined ? "" : meetings ? `Meetings now use ${label(forMeetings, meetings)}` : `Meetings now use ${meetingDefault}`,
  ].filter(Boolean).join(". ");
}

async function saveSpeech(key, value, { download = false } = {}) {
  const setup = Boolean(region("setup") && S.step === "model");
  if (setup && (S.setupSavingSpeech || S.modelAsked || fetchingModel())) return;
  S.speechPending = null;
  if (setup) {
    S.setupSavingSpeech = true;
    updatePage();
  }
  if (key === "microphone") Object.assign(S, { meter: null, micHeard: false }); // setup tests it afresh
  const was = optionNow(key);
  // A language brings its own models where the ones chosen don't know it.
  const also = key === "language" ? { model: S.speech?.model, meeting_model: S.speech?.meeting_model } : {};
  try {
    const response = { settings: await saveOption(key, value) };
    didOption(key, was, value, { quiet: true, also });
    if (download) await downloadModel(key === "meeting_model" ? { for: "meetings" } : {});
    if (download) await loadSpeech();
    else if (setup) await loadHealth();
    const changed = key === "language" ? modelsChanged(also) : "";
    if (changed) showToast(changed, "ok", "undo");
    else if (key === "meeting_model") showToast(response.settings?.pending ? "Saved. It applies at the next meeting" : "Saved", "ok", "undo");
    else if (!download) showToast(S.service?.state === "recording" ? "Used from the next recording" : "Saved", "ok", "undo");
  } catch (error) {
    showToast(error.message, "error");
    await loadSpeech();
  } finally {
    if (setup) {
      S.setupSavingSpeech = false;
      updatePage();
    }
  }
}

// Known snapshots are checked again by the service before choosing one.
function availableCachedModels(speech) {
  return (speech?.cached_models || []).filter(m => m.value !== speech.model);
}

function cachedModelChoices(speech) {
  const models = availableCachedModels(speech);
  if (!models.length) return "";
  const cards = models.map(model => {
    const choice = (speech.models || []).find(item => item.value === model.value);
    const detail = choice?.experimental ? speechModelDetail({ ...choice, downloaded: true }).trim() : "";
    return `<div class="fr"><span><b>${esc(model.label)}</b>${detail ? `<span class="s">${esc(detail)}</span>` : ""}<span class="s">${esc(sizeLabel(model.bytes))} already here · no download</span></span><button type="button" class="btn" data-action="speech-reuse" data-model="${esc(model.value)}"${S.setupSavingSpeech ? " disabled" : ""}>Use this model</button></div>`;
  });
  return `<div class="grp"><div class="fr"><span><b>Already on this computer</b><span class="s">Use an existing speech model without a download. Its files stay where they are.</span></span></div>${cards.join("")}</div>`;
}

async function reuseSpeechModel(value) {
  if (S.setupSavingSpeech || S.modelAsked || fetchingModel()) return;
  S.setupSavingSpeech = true;
  updatePage();
  try {
    await saveOption("reuse_model", value);
    S.speechPending = null;
    await loadSpeech();
    await loadHealth();
    showToast("Using the local model. No download needed", "ok");
  } catch (error) {
    showToast(error.message, "error");
    await loadSpeech();
  } finally {
    S.setupSavingSpeech = false;
    updatePage();
  }
}
