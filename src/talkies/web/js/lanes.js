"use strict";

/* A meeting's voices over time, above its transcript: a row each, its name in its colour and a bar
   wherever it spoke, so a moment is found by its shape. A bar goes there; a name plays that person
   alone. What has played is solid, what is to come pale. */

const LANES = 4; // then "2 more"

function lanesOf(item) {
  const segments = item.metadata?.segments || [];
  const voices = item.metadata?.voices;
  const lanes = new Map();
  for (const seg of segments) {
    const key = segmentVoice(seg);
    if (!key) continue;
    if (!lanes.has(key)) lanes.set(key, { key, who: speakerLabel(seg, voices) || "Somebody", tint: seg.voice ? voiceTint(seg.voice) : seg.speaker, seconds: 0, parts: [] });
    const lane = lanes.get(key);
    lane.seconds += Math.max(0, seg.end - seg.start);
    lane.parts.push([seg.start, seg.end]);
  }
  return [...lanes.values()].sort((a, b) => b.seconds - a.seconds);
}

/* One path for a lane's bars, on a line 1000 wide: a stroke with round ends, so "Yes." is a dot.
   ``apart``: the least space between two bars that still shows. In a long meeting (fine) the ends
   are flat and the bars finer, or they would run together into beads. */
function lanePath(parts, length, apart) {
  const drawn = [];
  for (const [start, end] of parts) {
    const from = (start / length) * 1000;
    const to = Math.max(from + (apart < 5 ? 2 : 0.01), (end / length) * 1000);
    const last = drawn[drawn.length - 1];
    if (last && from - last[1] < apart) last[1] = Math.max(last[1], to); // too close to tell apart
    else drawn.push([from, to]);
  }
  return drawn.map(([from, to]) => `M${from.toFixed(2)} 5H${to.toFixed(2)}`).join("");
}

function lanesHtml(item) {
  const lanes = lanesOf(item);
  const length = item.duration_seconds || lanes.reduce((most, lane) => Math.max(most, lane.parts.at(-1)[1]), 0);
  if (lanes.length < 2 || !length) return "";
  const all = S.meeting?.allLanes || lanes.length <= LANES + 1; // never "1 more", which is no shorter
  const shown = all ? lanes : lanes.slice(0, LANES);
  const kept = Boolean(item.audio_path);
  const fine = lanes.some((lane) => lane.parts.length > 40);
  const rows = shown.map((lane) => {
    const path = lanePath(lane.parts, length, fine ? 2.5 : 11);
    const only = listening.only === lane.key;
    const said = `${esc(lane.who)}, ${fmtSeconds(lane.seconds)}`;
    const name = kept
      ? `<button type="button" class="lane-n" data-action="lane-only" data-voice="${esc(lane.key)}" data-focus="lane-${esc(lane.key)}" aria-pressed="${only}" title="${only ? "Play everybody" : `Play only ${esc(lane.who)}`} (spoke for ${fmtSeconds(lane.seconds)})">${esc(lane.who)}</button>`
      : `<span class="lane-n" title="Spoke for ${fmtSeconds(lane.seconds)}">${esc(lane.who)}</span>`;
    const bars = `<svg viewBox="0 0 1000 10" preserveAspectRatio="none" aria-hidden="true"><path d="${path}" vector-effect="non-scaling-stroke"/></svg>`;
    return `<div class="lane ${lane.tint}${listening.only && !only ? " pale" : ""}">${name}<span class="lane-t" data-action="lane-go" data-voice="${esc(lane.key)}" role="img" aria-label="When ${said} in all">${bars}<span class="done">${bars}</span></span></div>`;
  });
  const more = all ? "" : `<button type="button" class="link" data-action="lanes-all">${lanes.length - LANES} more</button>`;
  const alone = lanes.find((lane) => lane.key === listening.only);
  const foot = alone ? `<p class="note">Playing only ${esc(alone.who)}. <button type="button" class="link" data-action="lane-only" data-voice="${esc(alone.key)}">Play everybody</button></p>` : "";
  return `<div class="lanes${fine ? " fine" : ""}" data-lanes>${rows.join("")}<span class="lane-now"></span></div>${more}${foot}`;
}

function paintLanesPlace(share) {
  const lanes = S.page === "meeting" ? nodes.page.querySelector("[data-lanes]") : null;
  lanes?.style.setProperty?.("--at", share.toFixed(4));
}

// The line of that voice at, or nearest to, a moment.
function nearestLine(item, voice, seconds) {
  let best = null;
  let least = Infinity;
  for (const seg of item.metadata?.segments || []) {
    if (segmentVoice(seg) !== voice) continue;
    const away = seconds < seg.start ? seg.start - seconds : Math.max(0, seconds - seg.end);
    if (away < least) [best, least] = [seg, away];
  }
  return best;
}

function laneAction(action, target, event) {
  const item = shownItem();
  if (!item) return;
  if (action === "lanes-all") S.meeting.allLanes = true;
  else if (action === "lane-go") {
    const bar = target.getBoundingClientRect();
    const seconds = ((event.clientX - bar.left) / bar.width) * (item.duration_seconds || 0);
    const line = nearestLine(item, target.dataset.voice, seconds);
    if (!line) return;
    if (listening.only && listening.only !== target.dataset.voice) hearOnly(null);
    if (item.audio_path) seekTo(item, () => line.start);
    showLine(item.metadata.segments.indexOf(line));
  } else {
    const voice = target.dataset.voice === listening.only ? null : target.dataset.voice;
    hearOnly(voice);
    if (voice) {
      // From their next words on, or from their first when they say no more after this.
      const now = placeOf(item);
      const [start] = sound.spans?.find(([, end]) => end > now) || sound.spans?.[0] || [0];
      playFrom(item, Math.max(start, now));
    }
  }
  updateMeeting();
}
