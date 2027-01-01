"use strict";

function voiceTint(key) {
  // Six tints; people in the room start half way round, apart from those on the call.
  const number = Number(key.split("-").pop()) - 1 + (key.startsWith("room-") ? 3 : 0);
  return `v${number % 6}`;
}

function speakerAttribution(seg) {
  return !seg.voice && ["overlap", "uncertain"].includes(seg.attribution) ? seg.attribution : "";
}

function speakerLabel(seg, voices) {
  const attribution = speakerAttribution(seg);
  if (attribution) {
    const label = attribution === "overlap" ? "Overlapping voices" : "Speaker unclear";
    const source = seg.speaker === "them" ? "call" : ["you", "mic"].includes(seg.speaker) ? "mic" : "";
    return source ? `${label} (${source})` : label;
  }
  const voice = seg.voice;
  if (voice && voices) {
    const name = (voices[voice]?.name || "").trim();
    if (name) return name;
    if (voice.startsWith("room-")) {
      const room = Object.keys(voices).filter((key) => key.startsWith("room-")).length;
      return room > 1 ? `Room ${voice.split("-").pop()}` : "In the room";
    }
    const side = voice.slice(0, voice.lastIndexOf("-") + 1); // an added file's lines have no other
    if (Object.keys(voices).filter((key) => key.startsWith(side)).length > 1) return `Speaker ${voice.split("-").pop()}`;
  }
  if (seg.speaker === "mic") return "Mic";
  return seg.speaker === "you" ? "You" : seg.speaker === "them" ? "Them" : "";
}

// The lines that are a word or two nobody can be given, in the middle of one person's sentence:
// shown inside it, marked, instead of cutting it in three. As live.py does (asides).
const SENTENCE_ENDS = /[.!?…।॥。！？]["'”’)\]]*$/;
// Chinese, Japanese, Thai, Lao, Burmese and Khmer, written without spaces between words.
const UNSPACED_SCRIPT = /[\u0e00-\u0eff\u1000-\u109f\u1780-\u17ff\u3040-\u30ff\u31f0-\u31ff\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\u{20000}-\u{3134f}]/u;
const isShort = (text) => (UNSPACED_SCRIPT.test(text) ? [...text].length <= 4 : text.split(/\s+/).length <= 2);
function asidesOf(segments) {
  const whose = (seg) => (speakerAttribution(seg) ? null : `${seg.speaker || ""}/${seg.voice || ""}`);
  return new Set(segments.map((_, at) => at).filter((at) => {
    const [before, seg, after] = [segments[at - 1], segments[at], segments[at + 1]];
    return before && after && speakerAttribution(seg) && whose(before) !== null && whose(before) === whose(after)
      && (seg.speaker || "") === (before.speaker || "") && isShort(seg.text.trim())
      && ![before, seg].some((one) => SENTENCE_ENDS.test(one.text.trim()))
      && seg.start - before.end <= 0.5 && after.start - seg.end <= 0.5 && !seg.after_pause && !after.after_pause;
  }));
}

function asideHtml(seg, html) {
  return `<span class="aside" title="${speakerAttribution(seg) === "overlap" ? "More than one voice was heard here" : "This voice could not be assigned clearly"}">${html}</span>`;
}

// ``copy``: the live panel's lines, each with a Copy button that shows on hover or a click.
// ``at``: the line a citation opened the meeting at ({ start, end, speaker }), marked.
// ``play``: the recording was kept, and each time plays it from there.
function transcriptLines(segments, voices, { copy = false, at = null, play = false } = {}) {
  const turns = [];
  const within = asidesOf(segments || []);
  for (const [index, seg] of (segments || []).entries()) {
    const who = speakerLabel(seg, voices);
    const hit = Boolean(at) && who === at.speaker && seg.start >= at.start && seg.end <= at.end;
    const last = turns[turns.length - 1];
    if (within.has(index)) {
      last.text += ` ${seg.text}`;
      last.end = seg.end;
      last.parts.push([seg.text, hit, seg]);
    } else if (last && !seg.after_pause && !speakerAttribution(seg) && !speakerAttribution(last)
      && last.who === who && last.speaker === seg.speaker && seg.start - last.end <= 20 && last.text.length < 600) {
      last.text += ` ${seg.text}`;
      last.end = seg.end;
      last.parts.push([seg.text, hit]);
    } else {
      turns.push({ ...seg, who, parts: [[seg.text, hit]] });
    }
  }
  // A cited line can be several segments: one mark over them all.
  const said = (turn) => turn.parts
    .map(([text, hit, aside]) => [hit, aside ? asideHtml(aside, esc(text)) : esc(text)])
    .map(([hit, html]) => (hit ? `<mark class="at">${html}</mark>` : html))
    .join(" ")
    .replaceAll('</mark> <mark class="at">', " ");
  return turns
    .map((turn) => {
      const tint = turn.voice ? ` ${voiceTint(turn.voice)}` : "";
      const button = copy
        ? `<button type="button" class="ln-copy" data-action="lp-copy-line" data-start="${turn.start}" data-end="${turn.end}" title="Copy this line" aria-label="Copy this line">${svg("copy")}</button>`
        : "";
      const gap = turn.after_pause ? pauseGap(turn) : "";
      return `${gap}<div class="ln${turn.speaker ? ` ${turn.speaker}` : ""}${tint}"${copy ? ' tabindex="-1"' : ""}><span class="who">${esc(turn.who)}<small>${play ? `<button type="button" class="link" data-action="play-at" data-start="${turn.start}" aria-label="Play from ${fmtDur(turn.start)}">${fmtDur(turn.start)}</button>` : fmtDur(turn.start)}</small>${button}</span><p>${said(turn)}</p></div>`;
    })
    .join("");
}

// Drafts are display-only. They never join the finalized segments used by Copy, chat or
// saved history, and their source side is shown without assigning a speaker's identity.
const draftObservations = new WeakMap(); // each open caption surface has its own history

function draftWords(seg, previous, next) {
  const source = JSON.stringify([seg.speaker, seg.voice, Boolean(seg.after_pause)]);
  const key = JSON.stringify([seg.start, source]);
  const words = seg.text.match(/\S+\s*/gu) || [];
  // A fresh decode can move the same first word slightly. Keep its reading style
  // through that timestamp jitter without carrying it to another turn or source.
  const before = previous.get(key) || [...previous.values()].find((turn) =>
    turn.source === source && Math.abs(turn.start - seg.start) <= 0.1);
  let count = 0;
  if (before) {
    if (before.text === seg.text && before.end === seg.end) count = before.count;
    else {
      while (count < Math.min(words.length, before.words.length)
        && words[count].trimEnd() === before.words[count].trimEnd()) count++;
      // Agreement makes the older words easier to read. Always keep a few recent words
      // visibly provisional, and accept corrections anywhere in the next observation.
      count = Math.max(0, Math.min(count, words.length - 3));
    }
  }
  next.set(key, { source, start: seg.start, text: seg.text, end: seg.end, words, count });
  return `${count ? `<span class="draft-prefix">${esc(words.slice(0, count).join(""))}</span>` : ""}<span class="draft-tail">${esc(words.slice(count).join(""))}</span>`;
}

function partialLines(live, observed = null) {
  if (live.finishing) return "";
  const turns = [];
  const fragments = (live.partial_segments || [])
    .filter((seg) => seg.text?.trim() && !(live.segments || []).some((final) =>
      final.speaker === seg.speaker && (!seg.voice || seg.voice === final.voice)
      && Number(final.end) >= Number(seg.end)));
  for (const seg of fragments) {
    const last = turns[turns.length - 1];
    const text = seg.text.trim();
    // Decoder fragments can be parts of one sentence. Keep actual source/voice changes,
    // pauses and long lines distinct, without modifying the provisional source segments.
    if (last && !seg.after_pause && last.speaker === seg.speaker
      && (last.voice || null) === (seg.voice || null) && seg.start >= last.start
      && seg.start - last.end <= 2 && last.text.length + text.length + 1 <= 600) {
      last.text += ` ${text}`;
      last.end = Math.max(last.end, seg.end);
    } else {
      turns.push({ ...seg, text });
    }
  }
  const previous = observed?.turns || new Map();
  const next = new Map();
  const html = turns
    .map((seg) => {
      const side = ["you", "them", "mic"].includes(seg.speaker) ? seg.speaker : "";
      const who = speakerLabel({ speaker: side }, {});
      const text = observed ? draftWords(seg, previous, next) : esc(seg.text);
      return `<div class="ln provisional${side ? ` ${side}` : ""}"><span class="who">${esc(who)}<small>Draft</small></span><p>${text}</p></div>`;
    })
    .join("");
  if (observed) observed.turns = next;
  return html;
}

function updateLiveLines(lines, live, { copy = false } = {}) {
  const warning = region("live-audio-warning");
  if (warning) {
    const message = live.call_lost
      ? "Call audio disconnected. Check your output device."
      : live.remote_silent ? "No sound from the call, only your microphone. If others are talking, check the call app’s own speaker volume." : "";
    if (warning.textContent !== message) warning.textContent = message;
    warning.hidden = !message;
  }
  const finalHtml = transcriptLines(live.segments, live.voices, { copy });
  let observed = draftObservations.get(lines);
  if (!observed || observed.meeting !== live.started_at || observed.mode !== live.mode || live.paused || live.finishing) {
    observed = { meeting: live.started_at, mode: live.mode, turns: new Map() };
    draftObservations.set(lines, observed);
  }
  // Paused, there is nothing to hear: the last line says so.
  const draftHtml = live.paused ? '<p class="ln-gap"><span>Paused. Nothing is being recorded.</span></p>' : partialLines(live, live.mode === "meeting" ? observed : null);
  const waiting = !finalHtml && !draftHtml
    ? `<p class="dim">${live.finishing ? "Finishing the transcript…" : "Listening. Words appear while you speak."}</p>` : "";
  // Keep finalized lines and selections intact while draft words change in the same place.
  if (lines.dataset.finalHtml !== finalHtml || lines.dataset.waiting !== waiting) {
    lines.innerHTML = finalHtml + waiting + '<div class="live-partials" data-region="live-partials" aria-label="Provisional captions"></div>';
    lines.dataset.finalHtml = finalHtml;
    lines.dataset.waiting = waiting;
    lines.dataset.draftHtml = "";
  }
  if (lines.dataset.draftHtml !== draftHtml) {
    lines.querySelector('[data-region="live-partials"]').innerHTML = draftHtml;
    lines.dataset.draftHtml = draftHtml;
  }
}

// Name the voices in a meeting: everywhere it is shown, and two named alike become one.
function speakersCard(item) {
  if (item.mode !== "meeting" || item.text_only) return "";
  const meta = item.metadata || {};
  const voices = meta.voices || {};
  const segments = meta.segments || [];
  const lines = {};
  for (const seg of segments) {
    const key = seg.voice || seg.speaker;
    if (key) lines[key] = (lines[key] || 0) + 1;
  }
  const rows = Object.entries(voices).map(([key, value]) => ({ key, ...value }));
  if (!rows.length && lines.them) rows.push({ key: "them", name: null, seconds: null });
  if (!rows.length) return "";
  const invitation = invitedNames(meta.calendar, voices);
  wantKnown();
  const busy = meta.voices_status === "working";
  const again = item.audio_path && !busy
    ? `<button type="button" class="btn" data-action="voices-again">Tell apart again</button>`
    : "";
  return `<div class="speakers"><div class="sect">Speakers</div>
    ${rows
      .map((row) => {
        const label = row.key === "them" ? "Them" : speakerLabel({ speaker: meta.file ? "" : row.key.split("-")[0], voice: row.key }, voices) || `Speaker ${row.key.split("-").pop()}`;
        const tint = row.key === "them" ? "" : ` ${voiceTint(row.key)}`;
        const talk = [row.seconds ? fmtDur(row.seconds) : "", lines[row.key] ? `${lines[row.key]} ${plural(lines[row.key], "line")}` : ""].filter(Boolean).join(", ");
        const offer = voiceGuess(row.key, row, meta);
        const hint = row.named_by === "voice"
          ? `<span class="hint">Recognised by voice</span>`
          : offer ? offerButton("voice-accept", row.key, offer) : "";
        return `<form class="vrow ln${tint}" data-form="voice" data-voice="${esc(row.key)}"><span class="who">${esc(label)}</span><span class="note" style="margin:0">${esc(talk)}</span>${nameField("voice-name", row.key, row, label)}${hint}</form>`;
      })
      .join("")}
    <p class="note" style="margin:0">Type a name; the same name twice makes them one person.${invitation.invited.length ? ` Invited: ${esc(invitation.invited.join(", "))}.` : ""}</p>
    ${again ? `<div class="acts">${again}</div>` : ""}</div>`;
}

/* ---------- "Who are these?": naming voices by ear, on a meeting's own page (meeting.js) ---------- */

// The voices to name: those without one, and those named since the card came; or every voice.
function wantsNames(item, { all = false } = {}) {
  const segments = item.metadata?.segments || [];
  if (item.mode !== "meeting" || item.text_only || !segments.length || item.status === "failed") return null;
  const voices = item.metadata.voices || {};
  const rows = Object.entries(voices).map(([key, value]) => ({ key, ...value }));
  if (!rows.length && all && segments.some((seg) => seg.speaker === "them")) rows.push({ key: "them", name: null });
  if (all) return rows.length ? rows : null;
  if (item.metadata.voices_status === "working" || !rows.some((row) => !row.name)) return null;
  return rows.filter((row) => !row.name || S.meeting?.named?.has(row.key));
}

function whoAreThese(item) {
  // "all": asked for from the menu; "none": not now, and not at each opening after that either.
  const how = S.meeting.naming || (keptChoice("unnamed", []).includes(item.id) ? "none" : "");
  const rows = how === "none" ? null : wantsNames(item, { all: how === "all" });
  if (!rows) return "";
  const { voices = {}, calendar } = item.metadata;
  const invitation = invitedNames(calendar, voices);
  wantKnown();
  const said = rows.map((row) => {
    const label = row.key === "them" ? "Them" : speakerLabel({ speaker: item.metadata.file ? "" : row.key.split("-")[0], voice: row.key }, { ...voices, [row.key]: { ...row, name: "" } }) || `Speaker ${row.key.split("-").pop()}`;
    const line = clearestLine(item, row.key);
    const hear = item.audio_path && line ? `<button type="button" class="play" data-action="voice-hear" data-voice="${esc(row.key)}" data-focus="hear-${esc(row.key)}" aria-label="Hear ${esc(label)}">${svg("play")}</button>` : '<span class="play none"></span>';
    const offer = voiceGuess(row.key, row, item.metadata);
    const hint = row.named_by === "voice" ? '<span class="hint">Recognised by voice</span>' : offer ? offerButton("voice-accept", row.key, offer) : "";
    return `<form class="who-row ${row.key === "them" ? "them" : voiceTint(row.key)}" data-form="voice" data-voice="${esc(row.key)}">${hear}<span class="who-said"><b class="who">${esc(label)}</b>${line ? `<q class="lit-in" data-quote="${esc(row.key)}">${esc(line.text)}</q>` : ""}</span><span class="who-name">${nameField("voice-name", row.key, row, label)}${hint}</span></form>`;
  });
  const several = rows.length > 1;
  const foot = [
    several && item.audio_path ? `<kbd>${mac() ? "↩" : "Enter"}</kbd> goes to the next and plays it.` : "",
    Object.keys(voices).length > 1 ? "The same name twice makes them one person." : "",
    invitation.invited.length ? `Invited: ${esc(invitation.invited.join(", "))}.` : "",
  ].filter(Boolean).join(" ");
  return `<section class="who-card" aria-label="Who are these?"><header><h3>${how === "all" ? "Speakers" : several ? "Who are these?" : "Who is this?"}</h3><button type="button" class="link" data-action="mt-names-done">${how === "all" ? "Done" : "Not now"}</button></header>${said.join("")}
    ${foot ? `<p class="note">${foot}</p>` : ""}</section>`;
}

const SAMPLE_SECONDS = 6; // long enough to know somebody by, short enough to hear them all

/* The line to know a voice by: 3 to 6 seconds of it with nobody else speaking, and enough words. A
   longer one is cut at a word. */
function clearestLine(item, voice) {
  const segments = item.metadata?.segments || [];
  const times = wordTimes.get(item.id)?.words || [];
  let best = null;
  let most = -Infinity;
  segments.forEach((seg, i) => {
    if (segmentVoice(seg) !== voice) return;
    const length = seg.end - seg.start;
    const words = seg.text.split(/\s+/).length;
    const near = segments.slice(Math.max(0, i - 6), i + 7);
    const alone = !near.some((other) => segmentVoice(other) !== voice && other.start < seg.end - 0.05 && other.end > seg.start + 0.05);
    const score = (alone ? 0 : -6) - Math.max(0, 3 - length) - (length > SAMPLE_SECONDS ? 0.6 : 0) - Math.max(0, 6 - words) * 0.3 + Math.min(words, 14) * 0.02;
    if (score > most) [best, most] = [{ start: seg.start, end: seg.end, text: seg.text, steps: times[i] || null }, score];
  });
  if (!best || best.end - best.start <= SAMPLE_SECONDS + 0.5) return best;
  const words = best.text.split(/\s+/);
  const starts = lineTimes(best) || words.map((_word, i) => best.start + ((best.end - best.start) * i) / words.length);
  const count = Math.max(1, starts.filter((start) => start < best.start + SAMPLE_SECONDS).length - 1);
  return { start: best.start, end: starts[count] - 0.05, text: `${words.slice(0, count).join(" ").replace(/[,;:]$/, "")}…` };
}

let voiceHeard = null; // whose line plays, for its button
async function hearVoice(key) {
  const item = shownItem();
  const line = item && clearestLine(item, key);
  if (!line || !item.audio_path) return;
  if (S.playing === item.id && voiceHeard === key && sound.until !== null) {
    stopAudio();
    paintPlayer();
    return;
  }
  voiceHeard = key;
  await playPassage(item, line.start, line.end, { into: nodes.page.querySelector(`[data-quote="${key}"]`) });
}

function paintVoicesHeard() {
  for (const button of nodes.page.querySelectorAll('[data-action="voice-hear"]')) {
    const on = S.playing !== null && voiceHeard === button.dataset.voice;
    setHtml(button, svg(on ? "pause" : "play"));
  }
}

// Return in a name's field: on to the next voice without one, which is heard. Leaving the field
// saves the name, as anywhere else.
function nextVoice(form) {
  const rows = [...nodes.page.querySelectorAll('.who-card [data-form="voice"]')];
  const next = rows.slice(rows.indexOf(form) + 1).find((row) => !row.querySelector("input").value.trim());
  if (!rows.includes(form) || !next) return false;
  next.querySelector("input").focus();
  hearVoice(next.dataset.voice);
  return true;
}

// Names from the meeting's calendar invitation to offer (calendars.attendee_suggestions):
// those no voice has yet, and, with one unnamed voice and one person left, that voice's.
function invitedNames(calendar, voices) {
  const taken = new Set(Object.values(voices || {}).map((value) => String(value.name || "").toLowerCase()));
  const invited = [];
  for (const person of calendar?.attendees || []) {
    const name = [...String(person.name || "").split(/\s+/).filter(Boolean).join(" ")].slice(0, 60).join("");
    if (name && !taken.has(name.toLowerCase()) && !invited.includes(name)) invited.push(name);
  }
  let open = Object.entries(voices || {})
    .filter(([key, value]) => !value.name && !value.suggestion && !key.startsWith("room-"))
    .map(([key]) => key);
  if (!Object.keys(voices || {}).length) open = ["them"];
  const byVoice = open.length === 1 && invited.length === 1 ? { [open[0]]: invited[0] } : {};
  return { invited, byVoice };
}

// The name to offer a voice with one click, and why (name_cues.suggest: said in the meeting,
// a remembered voice, or the one person invited left). Meetings saved without those: a
// remembered voice's suggestion, or the one person invited left.
function voiceOffer(key, value, hints, invitation) {
  if (value.name || value.named_by === "voice") return null;
  if (hints) return hints[key]?.offer || null;
  if (value.suggestion) return { name: value.suggestion.name, why: "sounds like them from earlier meetings" };
  if (invitation.byVoice[key]) return { name: invitation.byVoice[key], why: "the one person invited who isn’t named yet" };
  return null;
}

// "It’s Meera", and why next to it ("introduced themselves").
function offerButton(action, key, offer, startedAt = null) {
  const why = offer.why.charAt(0).toUpperCase() + offer.why.slice(1);
  const meeting = startedAt ? ` data-started-at="${esc(startedAt)}"` : "";
  return `<span class="offer"><button type="button" class="btn hint" data-action="${action}" data-voice="${esc(key)}" data-name="${esc(offer.name)}"${meeting} title="${esc(why)}">It’s ${esc(offer.name)}</button><small>${esc(offer.why)}</small></span>`;
}

// Quietly where the name itself shows it: the field, or a voice given one after another.
function didVoice(id, voice, was, now, quiet) {
  const put = (name) => async () => {
    const response = await sendJson(`/api/transcripts/${id}/voices`, "POST", { voice, name });
    if (response.item) replaceItem(response.item);
    return response.note_error || "";
  };
  const called = (name) => (name ? `This voice is ${name}` : "This voice has no name");
  did({ item: id, said: called(now), undone: called(was), back: put(was), again: put(now) }, { quiet });
}

async function nameVoice(item, voice, name) {
  const current = voice === "them" ? "" : item.metadata?.voices?.[voice]?.name || "";
  if (name.trim() === current.trim()) return;
  if (S.meeting) (S.meeting.named ||= new Set()).add(voice); // stays in the card until all are named
  try {
    const response = await sendJson(`/api/transcripts/${item.id}/voices`, "POST", { voice, name });
    if (response.item) replaceItem(response.item);
    if (response.merged_into) cannot("Two voices made one person can’t be told apart again by Undo");
    else didVoice(item.id, voice, current, name.trim(), Boolean(response.note_error));
    if (response.note_error) showToast(response.note_error, "error");
    else if (response.merged_into) showToast(`${name}: one person now`);
  } catch (error) {
    showToast(error.message, "error");
  }
  updateHistory();
}

function voicesNote(item) {
  const status = item.metadata?.voices_status;
  if (status === "working") return `<p class="why">${esc(tellingApart(item.metadata))}</p>`;
  if (status === "failed") return `<p class="why">Couldn’t tell the voices apart: ${esc(item.metadata.voices_error || "unknown error")}</p>`;
  const voices = item.metadata?.voices || {};
  const keys = Object.keys(voices);
  if (keys.length < 2) return "";
  return `<p class="why">${keys.length} voices${item.metadata.file ? "" : " on the call"}, told apart on this device.</p>`;
}

// "Telling 5 voices apart… 40%": how many the call had live, and how far the separation after
// the meeting has got (diarize.run_channels), while it replaces the live labels.
function tellingApart(meta) {
  const live = Object.entries(meta?.voices || {}).filter(([key, value]) => key.startsWith("them-") && value.live).length;
  const done = Number(meta?.voices_progress);
  const share = done > 0 ? ` ${Math.round(done * 100)}%` : "";
  return `${live > 1 ? `Telling ${live} voices apart` : `Telling the voices ${meta?.file ? "" : "on the call "}apart`}…${share}`;
}

// The call's voices while it records (live_speakers.py): a name can carry into the saved
// meeting on a clear voice match. Available as soon as one remote voice has an actual id.
function liveSpeakersCard(live, { compact = false } = {}) {
  const voices = Object.entries(live.voices || {}).filter(([key]) => key.startsWith("them-"));
  if (!voices.length) return "";
  wantKnown();
  const rows = voices
    .map(([key, value]) => {
      const label = speakerLabel({ speaker: "them", voice: key }, live.voices);
      const talk = value.seconds ? fmtDur(value.seconds) : "";
      const offer = voiceGuess(key, value, live);
      const hint = value.named_by === "voice"
        ? `<span class="hint">Recognised by voice</span>`
        : offer ? offerButton("live-voice-accept", key, offer, live.started_at) : "";
      return `<form class="vrow ln ${voiceTint(key)}" data-form="live-voice" data-voice="${esc(key)}"><span class="who">${esc(label)}</span>${compact ? "" : `<span class="note" style="margin:0">${esc(talk)}</span>`}${nameField("live-voice-name", key, value, label, live.started_at)}${hint}</form>`;
    })
    .join("");
  return `${compact ? "" : '<div class="sh"><h2>Speakers</h2></div>'}<div class="${compact ? "" : "grp pad "}speakers">${rows}
    <p class="note" style="margin:0">Speakers are checked again when the meeting ends. A name carries into the saved meeting only when the voice match is clear.</p></div>`;
}

function updateLiveSpeakers(id, live, options = {}) {
  const speakers = region(id);
  if (!speakers) return;
  // Keep a typed name and its cursor through fast caption refreshes.
  if (document.activeElement?.dataset?.input === "live-voice-name") return;
  const html = liveSpeakersCard(live, options);
  if (speakers.dataset.html !== html) {
    speakers.innerHTML = html;
    speakers.dataset.html = html;
  }
}

async function nameLiveVoice(voice, name, startedAt = S.live?.started_at) {
  // Inputs and suggestions name their original meeting, including a late blur after the
  // panel has already switched to another meeting with the same voice id.
  if (!S.live?.active || S.live.started_at !== startedAt || !S.live.voices?.[voice]) return;
  const current = S.live?.voices?.[voice]?.name || "";
  if (name.trim() === current.trim()) return;
  try {
    await sendJson("/api/meeting/voices", "POST", { voice, name, started_at: startedAt });
    // Only on the meeting it was typed for: another may have started while this was sent.
    if (S.live?.started_at === startedAt && S.live?.voices?.[voice]) S.live.voices[voice] = { ...S.live.voices[voice], name: name.trim() || null, suggestion: undefined, named_by: undefined };
  } catch (error) {
    showToast(error.message, "error");
  }
  if (S.page === "meetings" || S.page === "live") updatePage();
}
