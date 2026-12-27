"use strict";

const soundCheck = { epoch: 0, id: "", active: false, timer: null, result: null, error: "" };

function soundCheckRow(key, label) {
  const reading = soundCheck.result?.[key] || {};
  const checking = soundCheck.active;
  let text = "Waiting for sound";
  if (reading.state === "failed") text = reading.says || reading.error || "This input could not open";
  else if (reading.heard) text = "Sound detected during this check";
  else if (reading.permission === "denied") text = "System Audio Recording permission was denied when this check opened";
  else if (reading.state === "opening" && checking) text = "Opening input";
  else if (!checking || reading.silent) text = "No sound detected yet";
  let guidance = key === "microphone"
    ? "Say a few words. If this stays quiet, check your microphone selection and mute switch."
    : mac()
      ? "Ask someone to speak or play sound in the call app. Check its volume and output device. The built-in call input needs System Audio Recording permission. If you use a loopback device, check its output routing."
      : "Ask someone to speak or play sound in the call app. Check its volume, output device and the PipeWire or PulseAudio monitor source.";
  if (mac()) {
    const label = key === "microphone" ? "Microphone" : "System Audio Recording";
    const pane = key === "microphone" ? "Privacy_Microphone" : "Privacy_AudioCapture";
    guidance += ` <a class="link" href="x-apple.systempreferences:com.apple.preference.security?${pane}">Open ${label} settings</a>. Allow Talkies if needed, then check again.`;
  }
  const value = Math.min(1, Math.max(0, Number(reading.level) || 0));
  return `<div class="fr"><span><b>${label}</b><span class="s">${esc(reading.source || "Finding source")}</span><span class="meter" role="meter" aria-label="${label} level" aria-valuemin="0" aria-valuemax="1" aria-valuenow="${value}"><i style="width:${Math.round(value * 100)}%"></i></span><span class="s${reading.state === "failed" || reading.permission === "denied" && !reading.heard ? " warn" : ""}">${esc(text)}</span>${!reading.heard ? `<span class="s">${guidance}</span>` : ""}</span></div>`;
}

function soundCheckPanel() {
  const tested = Boolean(soundCheck.result || soundCheck.error);
  return `<div class="sh"><h2>Before recording</h2></div><div class="grp pad">
    <div class="panel-h"><span>Check the microphone and call audio separately.</span><button type="button" class="btn" data-action="sound-check-${soundCheck.active ? "stop" : "start"}" data-focus="sound-check">${soundCheck.active ? "Stop checking" : tested ? "Check again" : "Check sound"}</button></div>
    <p class="note">Listens for up to 20 seconds. No audio is saved or sent. Use headphones to check that the call input hears the other side independently. A system output can include other apps.</p>
    ${mac() ? '<p class="note">macOS may ask for Microphone and System Audio Recording permission the first time you check. Allow Talkies in those prompts, then check again.</p>' : ""}
    ${soundCheck.error ? `<p class="err" role="alert">${esc(soundCheck.error)}</p>` : ""}
    ${soundCheck.result ? soundCheckRow("microphone", "Microphone") + soundCheckRow("call", "Call audio") : ""}
    ${soundCheck.result && !soundCheck.active ? '<p class="note" role="status">Sound check ended. Check again after changing an input or output.</p>' : ""}
  </div>`;
}

function paintSoundCheck() {
  if (S.page === "meetings" && !S.live?.active) paint("sound-check", soundCheckPanel());
}

async function startSoundCheck() {
  if (soundCheck.active || S.live?.active || S.page !== "meetings" || document.hidden) return;
  const epoch = ++soundCheck.epoch;
  soundCheck.active = true;
  soundCheck.result = null;
  soundCheck.error = "";
  paintSoundCheck();
  try {
    const result = await sendJson("/api/meeting/sound-check", "POST", { action: "start" }, { within: 3000 });
    if (epoch !== soundCheck.epoch) {
      if (result.id) sendJson("/api/meeting/sound-check", "POST", { action: "stop", id: result.id }, { within: 3000 }).catch(() => {});
      return;
    }
    soundCheck.id = result.id || "";
    soundCheck.result = result;
    soundCheck.active = result.state === "checking";
    paintSoundCheck();
    if (soundCheck.active) soundCheck.timer = window.setTimeout(() => readSoundCheck(epoch), 400);
  } catch (error) {
    if (epoch !== soundCheck.epoch) return;
    soundCheck.error = error.message;
    soundCheck.active = false;
    paintSoundCheck();
  }
}

async function readSoundCheck(epoch) {
  if (epoch !== soundCheck.epoch || !soundCheck.active) return;
  if (S.page !== "meetings" || S.live?.active || document.hidden) {
    stopSoundCheck();
    return;
  }
  try {
    const result = await sendJson("/api/meeting/sound-check", "POST", { action: "read", id: soundCheck.id }, { within: 2000 });
    if (epoch !== soundCheck.epoch) return;
    soundCheck.result = result;
    soundCheck.active = result.state === "checking";
    paintSoundCheck();
    if (soundCheck.active) soundCheck.timer = window.setTimeout(() => readSoundCheck(epoch), 400);
  } catch (error) {
    if (epoch !== soundCheck.epoch) return;
    soundCheck.error = error.message;
    stopSoundCheck();
  }
}

function stopSoundCheck() {
  if (!soundCheck.active && !soundCheck.id) return;
  const id = soundCheck.id;
  ++soundCheck.epoch;
  window.clearTimeout(soundCheck.timer);
  soundCheck.active = false;
  soundCheck.id = "";
  if (id) sendJson("/api/meeting/sound-check", "POST", { action: "stop", id }, { within: 2000 }).catch(() => {});
  paintSoundCheck();
}
