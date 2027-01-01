"use strict";

// Every start in the window asks for this meeting. A settings change that permits unattended
// recording asks separately. This is the operator's acknowledgement, never a participant release.
const recordSheet = document.querySelector("#record-consent");
let recordConsent = null;

function meetingRecordingInfo(settings) {
  const audio = settings.retention?.audio;
  const switches = settings.switches || {};
  const options = settings.options || {};
  const hasRule = audio && Object.hasOwn(audio, "meeting");
  const kept = hasRule ? audio.meeting !== null : switches.keep_meeting_audio;
  const days = hasRule ? audio.meeting : options.meeting_audio_retention_days;
  const retention = kept === undefined
    ? "Review the meeting audio setting before deciding how long to keep this recording."
    : !kept
      ? "Audio is removed after successful transcription. If transcription fails or returns no text, audio is kept for retry."
      : days ? `Meeting audio is kept for ${keepSpan(days)}.` : "Meeting audio stays until you delete it.";
  const app = options.system_audio_app;
  const source = mac()
    ? app ? `Your microphone and sound from ${S.soundApps?.find((one) => one.id === app)?.name || app}.` : "Your microphone and all of this Mac’s sound, including other apps."
    : "Your microphone and computer playback, including other apps.";
  const voices = settings.switches?.remember_voices ?? settings.retention?.voices;
  const choice = settings.notes_provider || "local";
  const writer = (settings.notes_providers || []).find((one) => one.id === choice);
  const notes = switches.never_send === true
    ? "Talkies is set to send nothing to other companies."
    : settings.notes_provider === undefined ? ""
      : choice === "local" ? "Talkies writes the notes on my computer too."
        : `If I ask for written notes, the transcript goes to ${writer?.name || "an AI service"}.`;
  return { source, notes, prompts: switches.meeting_prompts === true, remembers: voices === true, retention: `${retention} Meeting text stays until you delete it.`,
    voices: voices === undefined ? "Review voice memory in Meetings settings before remembering participants." : voices ? "Voice memory is on. Get permission before saving voices for recognition in later meetings." : "Voice memory is off. Speakers can still be labelled within this meeting." };
}

function defaultRecordingNotice(info) {
  const source = info.source.replace(/^Your microphone/, "my microphone");
  const retention = info.retention.replaceAll("you delete", "I delete");
  const voices = info.remembers ? " May I also save local voiceprints of named speakers so Talkies can recognise them in later meetings?" : "";
  return `May I record this meeting to prepare a transcript and notes? Talkies will capture ${source} It is transcribed on my computer. ${info.notes ? `${info.notes} ` : ""}${retention} Let’s agree on who can access the recording and notes before I start.${voices}`;
}

function unattendedRecording(key, value) {
  return key === "meeting_detection" && ["calendar", "zoom_meet", "auto"].includes(value)
    || key === "always_record" && typeof value === "string" && Boolean(value.trim());
}

async function openRecordConsent(option = null) {
  if (recordSheet.open) return;
  const current = { option, before: document.activeElement, busy: true, info: null, notice: "", error: "" };
  recordConsent = current;
  drawRecordConsent();
  recordSheet.showModal();
  await loadRecordConsent(current);
}

async function loadRecordConsent(current = recordConsent) {
  if (!current || current.busy === "saving") return;
  current.busy = true;
  current.error = "";
  drawRecordConsent();
  try {
    const answer = await getJson("/api/settings", { within: 8000 });
    if (!answer.settings) throw new Error("The recording settings couldn’t be read. Try again before starting.");
    if (recordConsent !== current) return;
    S.settings = answer.settings;
    current.info = meetingRecordingInfo(answer.settings);
    current.notice ||= defaultRecordingNotice(current.info);
  } catch (error) {
    if (recordConsent !== current) return;
    current.info = null;
    current.error = error.message;
  }
  current.busy = false;
  if (recordConsent === current) drawRecordConsent();
}

function drawRecordConsent() {
  const current = recordConsent;
  if (!current) return;
  const auto = current.option;
  const info = current.info;
  const off = current.busy || !info || current.noticeStale;
  const title = auto ? "Allow automatic recording?" : "Before recording this meeting";
  const explain = auto
    ? "This choice lets calls start recording without asking each time. Tell everyone covered before each recording and arrange any permission you need. You can choose Offer to record it to decide for each call."
    : "Tell everyone why you’re recording, who may access it and how long you’ll keep it. Continue when you have the permission you need for this meeting.";
  const how = auto ? `<p class="lead"><b>${esc(OPTIONS[auto.key]?.[0] || "Automatic recording")}</b> — ${esc(Array.isArray(OPTIONS[auto.key]?.[2]) ? OPTIONS[auto.key][2].find(([value]) => value === auto.value)?.[1] || auto.value : auto.value)}</p>` : "";
  const prompts = info?.prompts ? '<p class="note">Spoken prompts are on. People nearby may hear them. Wait for the recording indicator before speaking.</p>' : "";
  const details = info ? `<p class="note"><b>Audio source</b><br>${esc(info.source)}</p>${prompts}<p class="note"><b>What stays</b><br>${esc(info.retention)}</p><p class="note">${esc(info.voices)}</p>` : `<p class="note" role="status">${current.busy ? "Reading your recording settings…" : "Recording settings are unavailable."}</p>`;
  const notice = info ? `<label class="stack">Notice to tell participants<textarea class="field" rows="5" data-record="notice" aria-label="Notice to tell participants">${esc(current.notice)}</textarea></label><p class="note">Edit this notice for your purpose, audience and sharing plans, including any assistants you use. Copying it does not send it.</p>${current.noticeStale ? '<p class="note err" role="alert" data-record="stale-warning">Your edited notice describes earlier settings. Update it before confirming, or use the current notice.</p><button type="button" class="btn" data-record="reset">Use current notice</button>' : ""}<button type="button" class="btn" data-record="copy"${current.busy ? " disabled" : ""}>Copy participant notice</button>` : "";
  recordSheet.innerHTML = `<h2 id="record-consent-t">${title}</h2>${how}<p class="lead">${explain}</p><p class="note"><b>Talkies does not notify other participants or collect their consent.</b></p>${details}${notice}${current.error ? `<p class="note err" role="alert">${esc(current.error)}</p>` : ""}<div class="acts sheet-end"><button type="button" class="btn" data-record="cancel"${current.busy === "saving" ? " disabled" : ""}>Cancel<kbd>esc</kbd></button>${!info && !current.busy ? '<button type="button" class="btn" data-record="retry">Try again</button>' : ""}<button type="button" class="btn pri" data-record="confirm"${off ? " disabled" : ""}>${current.busy === "saving" ? "Saving…" : current.uncertain ? "Check recording status" : auto ? "Allow automatic recording" : "I have permission — start recording"}</button></div>`;
  recordSheet.querySelector('[data-record="cancel"]')?.focus();
}

async function confirmRecordConsent() {
  const current = recordConsent;
  if (!current || current.busy || !current.info || current.noticeStale) return;
  current.notice = recordSheet.querySelector('[data-record="notice"]')?.value || current.notice;
  current.busy = "saving";
  drawRecordConsent();
  if (current.uncertain) {
    await reconcileRecordStart(current);
    return;
  }
  try {
    // Settings may have changed in another window while the notice was being read.
    const latest = await getJson("/api/settings", { within: 8000 });
    if (!latest.settings) throw new Error("The recording settings couldn’t be read. Try again.");
    const info = meetingRecordingInfo(latest.settings);
    S.settings = latest.settings;
    if (JSON.stringify(info) !== JSON.stringify(current.info)) {
      const wasDefault = current.notice === defaultRecordingNotice(current.info);
      current.info = info;
      if (wasDefault) current.notice = defaultRecordingNotice(info);
      else current.noticeStale = true;
      throw new Error("The recording settings changed. Review the audio source and what stays, then confirm again.");
    }
    if (current.option) {
      const { key, value } = current.option;
      await saveOption(key, value, { within: 8000 });
      didOption(key, current.option.was, value);
      updatePage();
    } else {
      try {
        await sendJson("/api/meeting/start", "POST", {}, { within: 8000 });
      } catch (error) {
        if (error.body) throw error;
        current.uncertain = true;
        await reconcileRecordStart(current);
        return;
      }
      // A confirmed start succeeds even if the subsequent live display is temporarily unavailable.
      try { S.live = await getJson("/api/live", { within: 8000 }); } catch { /* next poll retries */ }
      if (S.page === "meetings" || S.page === "live") updatePage();
    }
    recordSheet.close();
  } catch (error) {
    current.busy = false;
    current.error = error.message;
    drawRecordConsent();
  }
}

async function reconcileRecordStart(current) {
  try {
    const live = await getJson("/api/live", { within: 8000 });
    S.live = live;
    if (live.active && (!live.mode || live.mode === "meeting")) {
      recordSheet.close();
      showToast("A meeting is recording. Check the live transcript");
      return;
    }
    current.uncertain = false;
    current.error = "Talkies didn’t show an active meeting. Review the live status and confirm again to retry.";
  } catch {
    current.error = "The start response was lost and recording status is unavailable. Check the status before starting again.";
  }
  current.busy = false;
  drawRecordConsent();
}

recordSheet.addEventListener("click", async (event) => {
  if (!recordConsent) return;
  const action = event.target.closest?.("[data-record]")?.dataset.record;
  if (action === "confirm") await confirmRecordConsent();
  else if (recordConsent.busy !== "saving" && (action === "cancel" || event.target === recordSheet)) recordSheet.close();
  else if (action === "retry") await loadRecordConsent();
  else if (action === "reset") {
    recordConsent.notice = defaultRecordingNotice(recordConsent.info);
    recordConsent.noticeStale = false;
    drawRecordConsent();
  }
  else if (action === "copy") {
    const field = recordSheet.querySelector('[data-record="notice"]');
    recordConsent.notice = field?.value || recordConsent.notice;
    try {
      await navigator.clipboard.writeText(recordConsent.notice);
      showToast("Notice copied. Tell participants before recording");
    } catch {
      field?.focus();
      field?.select?.();
      showToast("Select the notice and copy it", "error");
    }
  }
});
recordSheet.addEventListener("input", (event) => {
  if (recordConsent && event.target.dataset?.record === "notice") {
    recordConsent.notice = event.target.value;
    if (recordConsent.noticeStale) {
      recordConsent.noticeStale = false;
      const button = recordSheet.querySelector('[data-record="confirm"]');
      if (button) button.disabled = false;
      const warning = recordSheet.querySelector('[data-record="stale-warning"]');
      if (warning) warning.hidden = true;
    }
  }
});
recordSheet.addEventListener("keydown", (event) => event.stopPropagation());
recordSheet.addEventListener("cancel", (event) => {
  if (recordConsent?.busy === "saving") event.preventDefault();
});
recordSheet.addEventListener("close", () => {
  const before = recordConsent?.before;
  if (recordConsent?.option) delete S.optDraft[recordConsent.option.key];
  recordConsent = null;
  updatePage(); // restore a select or text field whose unconfirmed choice is still visible
  giveBack(before);
});
