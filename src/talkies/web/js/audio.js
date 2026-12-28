"use strict";

/* ---------- audio ---------- */

function audioUrl(item) {
  return `/api/transcripts/${item.id}/audio`;
}

/* A recording is fetched with the dashboard's key like any other request and played from memory:
   an <audio> element can't send a header, and a key in its address would be one more place for
   it to leak (the service sends the whole file in either case). One recording at a time. */
async function fetchAudio(item) {
  const response = await reach(audioUrl(item), { headers: keyHeaders() });
  if (!response.ok) await readResponse(response); // throws the service's reason
  return response.blob();
}

/* What is played beside the plain recording:
   until  where a passage ends, in seconds: it stops there by itself (playPassage);
   spans  [[start, end], …] in order, the only parts played: one person's words, or everything but
          the silences (listen.js). null: all of it;
   at     where a recording not fetched yet starts when it is played: { id, seconds }. */
const sound = { until: null, spans: null, at: null };
let seekRequest = 0; // Two passages of the same recording may finish loading in reverse order.
const PASSAGE_LEAD = 0.5; // a passage starts a little before its first word, or that is cut off

async function loadPlayer(item) {
  if (S.playerFor === item.id) return;
  const revision = savedContentRevision;
  const blob = await fetchAudio(item);
  if (revision !== savedContentRevision) throw new Error("The recording changed. Open it again to listen.");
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

// Play from a moment (seconds from the start): a citation, a line's time, or a word.
async function playFrom(item, seconds, { until = null } = {}) {
  const request = ++seekRequest;
  S.playing = item.id;
  sound.until = null; // the passage before it, if one was playing, is over
  sound.at = null;
  listenTo(item);
  paintPlayer();
  try {
    await loadPlayer(item);
    if (S.playing !== item.id || request !== seekRequest) return;
    whenReady(() => {
      if (S.playing !== item.id || request !== seekRequest) return;
      nodes.player.currentTime = Math.max(0, seconds);
      sound.until = until;
      soundTick();
      paintProgress();
    });
    nodes.player.playbackRate = soundSpeed();
    await nodes.player.play();
  } catch (error) {
    // Asked for another moment while this one was on its way: that one plays.
    if (request !== seekRequest || error.name === "AbortError") return;
    showToast(`Can’t play this recording: ${error.message}`, "error");
    if (S.playing === item.id) S.playing = null;
    paintPlayer();
  }
}

/* One passage of a recording, from half a second before ``start`` to ``end``, each word lit as it
   is said: in the item's own text where that is on the page, or in ``into``, an element whose text
   is the passage's words (a quote in a card). Any other use of the player ends the passage. */
async function playPassage(item, start, end, { into = null } = {}) {
  quoteLit(into, start, end);
  await playFrom(item, Math.max(0, start - PASSAGE_LEAD), { until: Math.max(start, end) });
}

async function togglePlay(item) {
  if (S.playing === item.id) {
    nodes.player.pause();
    S.playing = null;
    paintPlayer();
    return;
  }
  if (sound.at?.id === item.id) {
    await playFrom(item, sound.at.seconds);
    return;
  }
  S.playing = item.id;
  listenTo(item);
  paintPlayer();
  try {
    await loadPlayer(item);
    nodes.player.playbackRate = soundSpeed();
    if (S.playing === item.id) await nodes.player.play();
  } catch (error) {
    if (error.name === "AbortError") return;
    showToast(`Can’t play this recording: ${error.message}`, "error");
    if (S.playing === item.id) S.playing = null;
    paintPlayer();
  }
}

/* While it plays, several times a second (every frame where the window is in view): a passage stops
   at its end, what isn't to be played is passed over, and the words being said are lit. */
function soundTick() {
  if (S.playing === null) return;
  const now = nodes.player.currentTime;
  if (sound.until !== null) {
    if (now >= sound.until) {
      sound.until = null;
      stopAudio();
      paintPlayer();
      return;
    }
  } else if (sound.spans) {
    const next = sound.spans.find(([, end]) => end > now);
    if (!next) {
      stopAudio();
      paintPlayer();
      return;
    }
    if (now < next[0] - 0.05) nodes.player.currentTime = next[0];
  }
  followSound(nodes.player.currentTime);
}

let framing = false;
function soundFrames() {
  framing = S.playing !== null && !nodes.player.paused && Boolean(window.requestAnimationFrame);
  if (!framing) return;
  soundTick();
  window.requestAnimationFrame(soundFrames);
}
nodes.player.addEventListener("playing", () => framing || soundFrames());
nodes.player.addEventListener("timeupdate", soundTick); // no frames are drawn for a window out of view

function seek(item, event, bar) {
  const rect = bar.getBoundingClientRect();
  const fraction = Math.min(1, Math.max(0, (event.clientX - rect.left) / rect.width));
  return seekTo(item, (_now, length) => fraction * length);
}

// The keys of a slider, on the recording's bars: 5 seconds an arrow, 30 a page, or either end.
const SEEK_KEYS = {
  ArrowLeft: (now) => now - 5,
  ArrowDown: (now) => now - 5,
  ArrowRight: (now) => now + 5,
  ArrowUp: (now) => now + 5,
  PageDown: (now) => now - 30,
  PageUp: (now) => now + 30,
  Home: () => 0,
  End: (_now, length) => length,
};

function seekKey(event) {
  const place = event.target.dataset?.action === "seek" ? SEEK_KEYS[event.key] : null;
  if (!place || event.metaKey || event.ctrlKey || event.altKey) return false;
  event.preventDefault();
  const item = shownItem();
  if (item) seekTo(item, place);
  return true;
}

// "1 minute 5 seconds of 12 minutes", as a screen reader says where the recording is.
function placeInWords(now, length) {
  const words = (seconds) => {
    const s = Math.max(0, Math.round(Number(seconds) || 0));
    const parts = [[Math.floor(s / 3600), "hour"], [Math.floor((s % 3600) / 60), "minute"], [s % 60, "second"]].filter(([n]) => n);
    return parts.length ? parts.map(([n, unit]) => `${n} ${plural(n, unit)}`).join(" ") : "0 seconds";
  };
  return length ? `${words(now)} of ${words(length)}` : words(now);
}

async function seekTo(item, place) {
  sound.until = null;
  if (S.playerFor !== item.id && item.duration_seconds && listenBar(item.id)) {
    // Not fetched yet, and a long meeting is hundreds of megabytes: it is once it is played.
    const now = sound.at?.id === item.id ? sound.at.seconds : 0;
    sound.at = { id: item.id, seconds: Math.min(item.duration_seconds, Math.max(0, place(now, item.duration_seconds))) };
    paintProgress({ moved: true });
    return;
  }
  try {
    await loadPlayer(item);
  } catch (error) {
    showToast(`Can’t play this recording: ${error.message}`, "error");
    return;
  }
  whenReady(() => {
    const length = nodes.player.duration;
    if (Number.isFinite(length)) nodes.player.currentTime = Math.min(length, Math.max(0, place(nodes.player.currentTime, length)));
    paintProgress({ moved: true });
  });
}

function stopAudio() {
  seekRequest++;
  if (S.playing !== null) nodes.player.pause();
  S.playing = null;
  sound.until = null;
}

function paintPlayer() {
  paintListening();
  const button = nodes.page.querySelector('.wave [data-action="play"]');
  if (!button) return;
  const playing = S.playing !== null && Number(button.closest(".wave").dataset.wave) === S.playing;
  button.innerHTML = svg(playing ? "pause" : "play");
  button.setAttribute("aria-label", playing ? "Pause" : "Play");
}

function paintProgress({ moved = false } = {}) {
  paintPlace({ moved });
  const wave = nodes.page.querySelector(".wave");
  if (!wave || !Number.isFinite(nodes.player.duration)) return;
  const fraction = nodes.player.currentTime / nodes.player.duration;
  const bars = wave.querySelectorAll(".w i");
  bars.forEach((bar, i) => bar.classList.toggle("p", i / bars.length < fraction));
  const time = wave.querySelector("[data-time]");
  if (time) time.textContent = `${fmtDur(nodes.player.currentTime)} of ${fmtDur(nodes.player.duration)}`;
  // While it plays the time is not said over the recording each second, only when it is moved.
  const slider = wave.querySelector('[data-action="seek"]');
  if (!slider || (!moved && S.playing !== null && document.activeElement === slider)) return;
  slider.setAttribute("aria-valuemax", String(Math.round(nodes.player.duration)));
  slider.setAttribute("aria-valuenow", String(Math.round(nodes.player.currentTime)));
  slider.setAttribute("aria-valuetext", placeInWords(nodes.player.currentTime, nodes.player.duration));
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
