"use strict";

/* ---------- audio ---------- */

function audioUrl(item) {
  return `/api/transcripts/${item.id}/audio`;
}

/* A recording is fetched with the dashboard's key like any other request and played from memory:
   an <audio> element can't send a header, and a key in its address would be one more place for
   it to leak (the service sends the whole file in either case). One recording at a time. */
async function fetchAudio(item) {
  const response = await fetch(audioUrl(item), { headers: keyHeaders() });
  if (!response.ok) await readResponse(response); // throws the service's reason
  return response.blob();
}

async function loadPlayer(item) {
  if (S.playerFor === item.id) return;
  const blob = await fetchAudio(item);
  if (S.playerFor === item.id) return; // a second click loaded it meanwhile
  if (S.playerUrl) URL.revokeObjectURL(S.playerUrl);
  S.playerUrl = URL.createObjectURL(blob);
  S.playerFor = item.id;
  nodes.player.src = S.playerUrl;
}

// Once the recording's length is known: before that a place in it can't be set.
function whenReady(apply) {
  if (nodes.player.readyState >= 1) apply();
  else nodes.player.addEventListener("loadedmetadata", apply, { once: true });
}

// Play from a moment (seconds from the start): a citation, or a line's time in the transcript.
async function playFrom(item, seconds) {
  S.playing = item.id;
  paintPlayer();
  try {
    await loadPlayer(item);
    if (S.playing !== item.id) return;
    whenReady(() => {
      nodes.player.currentTime = Math.max(0, seconds);
      paintProgress();
    });
    await nodes.player.play();
  } catch (error) {
    showToast(`Can’t play this recording: ${error.message}`, "error");
    if (S.playing === item.id) S.playing = null;
    paintPlayer();
  }
}

async function togglePlay(item) {
  if (S.playing === item.id) {
    nodes.player.pause();
    S.playing = null;
    paintPlayer();
    return;
  }
  S.playing = item.id;
  paintPlayer();
  try {
    await loadPlayer(item);
    if (S.playing === item.id) await nodes.player.play();
  } catch (error) {
    showToast(`Can’t play this recording: ${error.message}`, "error");
    if (S.playing === item.id) S.playing = null;
    paintPlayer();
  }
}

async function seek(item, event, bar) {
  const rect = bar.getBoundingClientRect();
  const fraction = Math.min(1, Math.max(0, (event.clientX - rect.left) / rect.width));
  try {
    await loadPlayer(item);
  } catch (error) {
    showToast(`Can’t play this recording: ${error.message}`, "error");
    return;
  }
  whenReady(() => {
    if (Number.isFinite(nodes.player.duration)) nodes.player.currentTime = fraction * nodes.player.duration;
    paintProgress();
  });
}

function stopAudio() {
  if (S.playing !== null) nodes.player.pause();
  S.playing = null;
}

function paintPlayer() {
  const button = nodes.page.querySelector('.wave [data-action="play"]');
  if (!button) return;
  const playing = S.playing !== null && Number(button.closest(".wave").dataset.wave) === S.playing;
  button.innerHTML = svg(playing ? "pause" : "play");
  button.setAttribute("aria-label", playing ? "Pause" : "Play");
}

function paintProgress() {
  const wave = nodes.page.querySelector(".wave");
  if (!wave || !Number.isFinite(nodes.player.duration)) return;
  const fraction = nodes.player.currentTime / nodes.player.duration;
  const bars = wave.querySelectorAll(".w i");
  bars.forEach((bar, i) => bar.classList.toggle("p", i / bars.length < fraction));
  const time = wave.querySelector("[data-time]");
  if (time) time.textContent = `${fmtDur(nodes.player.currentTime)} of ${fmtDur(nodes.player.duration)}`;
}

const PEAKS_MAX_SECONDS = 2 * 3600;

async function loadPeaks(item) {
  if (!item.audio_path || S.peaks.has(item.id)) return;
  // Drawing it takes all of it in memory, decoded: over 4 GB for six hours. The bars stay flat.
  if (item.duration_seconds > PEAKS_MAX_SECONDS) return;
  S.peaks.set(item.id, null);
  try {
    const Context = window.AudioContext || window.webkitAudioContext;
    const buffer = await (await fetchAudio(item)).arrayBuffer();
    const context = new Context();
    const audio = await context.decodeAudioData(buffer);
    context.close?.();
    const data = audio.getChannelData(0);
    const bins = 56;
    const size = Math.max(1, Math.floor(data.length / bins));
    const peaks = [];
    for (let b = 0; b < bins; b += 1) {
      let sum = 0;
      for (let i = b * size; i < Math.min(data.length, (b + 1) * size); i += 1) sum += data[i] * data[i];
      peaks.push(Math.sqrt(sum / size));
    }
    const top = Math.max(...peaks) || 1;
    S.peaks.set(item.id, peaks.map((v) => Math.min(1, v / top)));
  } catch {
    S.peaks.set(item.id, Array.from({ length: 56 }, () => 0.18));
  }
  const wave = nodes.page.querySelector(`.wave[data-wave="${item.id}"] .w`);
  if (wave) {
    wave.innerHTML = S.peaks
      .get(item.id)
      .map((v) => `<i style="height:${Math.max(8, Math.round(v * 100))}%"></i>`)
      .join("");
    paintProgress();
  }
}
