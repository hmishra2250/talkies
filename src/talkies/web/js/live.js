"use strict";

/* The live panel (page "live"; ?compact=1 in the Mac's floating panel, macos_live_panel.py):
   while a meeting records, its live transcript with the speakers' names, following the newest
   line until scrolled up to read and again once back at the end, and the meeting's chat under
   it. Between meetings: Not recording, Start, and the last meeting's chat. The Meeting page's
   own pieces (transcriptLines, chatPanel): the same chat thread, answered by the same model
   under the same rules (a private meeting only ever goes to the model on this computer). */

let liveDrawn = ""; // the layout the panel was drawn for, as S.mtgShape is the Meeting page's
// Whether the transcript follows its newest line: until it is scrolled up, and again once it is
// scrolled back to the end. Kept apart from the scroll position, which a growing chat changes,
// with where the page itself last put it (livePinned), so its own scrolling isn't taken for the
// user's when the lines grow before the browser reports it (the font loading, say).
let liveFollow = true;
let livePinned = -1;

function followLive() {
  const lines = region("lp-lines");
  if (!lines || !liveFollow) return;
  lines.scrollTop = lines.scrollHeight;
  livePinned = lines.scrollTop;
}

// Claude Code, Codex and other assistants can follow the meeting themselves, through Talkies'
// MCP server (mcp.py, live_meeting): said once, quietly. No link: the panel is no place for Settings.
const liveMcp = () => `<p class="note lp-mcp">Claude Code, Codex and others can follow this meeting too, once you connect them in ${pageLabel("settings")}, under Connections.</p>`;

// Help is a page of the main window: the live panel, a small one over the call, only names it.
const liveCaptions = () => `<p class="note lp-mcp">${compactView ? "Captions in a second language: see Help in Talkies’ window." : helpLink("more-captions", "Read it in two languages")}</p>`;

// The live panel's Copy: the meeting so far, its last minutes, or one line, as plain text with
// the speakers' names. The service puts it on the clipboard (a private meeting's on this Mac
// alone), and names the meeting it was asked for, so a newer one is never copied instead.
async function copyLive(body) {
  try {
    await sendJson("/api/meeting/transcript/copy", "POST", { ...body, started_at: S.live?.started_at });
    showToast("Copied");
  } catch (error) {
    showToast(error.message, "error");
  }
}

// The transcript is drawn again with each line, so a screen reader is given the new lines alone, in
// a place of their own. What was said before the panel opened is there to be read, not announced.
let linesSaid = { meeting: null, keys: new Set() };

function sayNewLines(live) {
  const place = region("lp-said");
  if (!place) return;
  const key = (seg) => `${seg.speaker} ${seg.start}`;
  const first = linesSaid.meeting !== live.started_at;
  if (first) linesSaid = { meeting: live.started_at, keys: new Set() };
  const fresh = (live.segments || []).filter((seg) => !linesSaid.keys.has(key(seg)));
  if (!fresh.length) return;
  for (const seg of fresh) linesSaid.keys.add(key(seg));
  if (first) return;
  place.textContent = fresh.map((seg) => [speakerLabel(seg, live.voices), seg.text].filter(Boolean).join(": ")).join(" ");
}

function liveShape() {
  return S.live?.active ? `live ${S.live.started_at}` : `idle ${S.meetings?.[0]?.id ?? ""}`;
}

function mountLive() {
  const chatting = chatFocus();
  liveDrawn = liveShape();
  S.chatTarget = null;
  const last = S.meetings?.[0];
  if (S.live?.active) {
    nodes.page.innerHTML = `<div class="lp">
      <div class="lp-head"><span data-region="lp-dot"></span><b data-region="lp-title"></b><span class="aside" data-region="lp-clock"></span><span data-region="lp-pause"></span>
        <span class="seg flat lp-copy" role="group" aria-label="Copy the transcript"><button type="button" data-action="lp-copy" title="Copy the meeting so far">${svg("copy")}All</button><button type="button" data-action="lp-copy" data-minutes="5" title="Copy the last 5 minutes">Last 5 min</button></span></div>
      <div class="live-audio-warning" role="status" data-region="live-audio-warning" hidden></div>
      <div class="lines lp-lines" data-region="lp-lines"></div><p class="sr-only" data-region="lp-said" aria-live="polite"></p>
      <details class="lp-speakers" data-region="lp-speakers" hidden><summary>Speakers</summary><div data-region="lp-speaker-fields"></div></details>
      <div class="lp-chat">${chatPanel({ started_at: S.live.started_at })}</div>${liveMcp()}${liveCaptions()}</div>`;
  } else {
    const about = last ? `<p class="note lp-last">Last meeting: ${esc([appName(last), shortWhen(last.created_at)].filter(Boolean).join(", "))}</p>` : "";
    nodes.page.innerHTML = `<div class="lp">
      <div class="lp-head"><b>Not recording</b><button type="button" class="btn pri" data-action="mtg-start">Start meeting</button></div>
      ${last ? `${about}<div class="lp-chat grow">${chatPanel({ transcript_id: last.id })}</div>` : ""}${liveMcp()}</div>`;
  }
  liveFollow = true;
  const lines = region("lp-lines");
  if (lines) {
    lines.addEventListener("scroll", () => {
      if (lines.scrollHeight - lines.scrollTop - lines.clientHeight < 40) liveFollow = true;
      else if (lines.scrollTop !== livePinned) liveFollow = false;
    });
    // The chat under it grows (an answer, the box loading), and the transcript gets shorter:
    // its newest line stays in view.
    if (typeof ResizeObserver === "function") new ResizeObserver(followLive).observe(lines);
  }
  updateLive();
  updateChat(chatting);
}

function updateLive() {
  if (liveShape() !== liveDrawn) {
    mountLive();
    return;
  }
  const live = S.live || {};
  if (live.active) {
    const title = region("lp-title");
    if (title) title.textContent = live.mode === "note" ? "Voice note" : meetingTitle(live);
    const clock = region("lp-clock");
    if (clock) clock.textContent = `${live.paused ? "Paused at " : ""}${fmtDur(live.elapsed)}`;
    for (const [name, html] of [["lp-dot", recordingDot(live.paused)], ["lp-pause", pauseButton(Boolean(live.paused), { small: true })]]) {
      const place = region(name);
      draw(place, html);
    }
    const lines = region("lp-lines");
    if (lines) {
      updateLiveLines(lines, live, { copy: true });
      sayNewLines(live);
    }
    const speakers = region("lp-speakers");
    if (speakers) speakers.hidden = !Object.keys(live.voices || {}).some((key) => key.startsWith("them-"));
    updateLiveSpeakers("lp-speaker-fields", live, { compact: true });
  }
  updateChat();
  followLive();
}
