"use strict";

/* What left this computer (outbound.py, ledger.py): every time Talkies sent, handed over or let an
   assistant read your words, and since when it has been counting. For most people it says
   "Nothing". Opened from Settings, Privacy and from Home; Back returns there. */

async function loadLeft() {
  try {
    S.left = await getJson("/api/left?summary=1");
  } catch {
    S.left = null; /* an older service: Home and Settings say nothing of it */
  }
}

async function loadTrips({ append = false } = {}) {
  const list = S.trips;
  const query = new URLSearchParams();
  if (list.who) query.set("who", list.who);
  if (append && list.items.length) query.set("before", String(list.items[list.items.length - 1].id));
  const { trips = [], more = false, ...summary } = await getJson(`/api/left?${query}`);
  if (S.trips !== list) return; // another place was chosen meanwhile
  S.left = summary;
  S.trips = { ...list, items: append ? [...list.items, ...trips] : trips, more, loaded: true, longer: append };
}

// While the page is open: a send that has ended since, an assistant reading. A list read further
// back than its first page stays as it is, so that it doesn't jump.
async function pollTrips() {
  if (S.trips.longer) return;
  const shown = () => JSON.stringify([S.left, S.trips.items]);
  const before = shown();
  try {
    await loadTrips();
  } catch {
    return; /* the next poll asks again */
  }
  if (S.page === "left" && shown() !== before) updatePage();
}

async function showTrips(who) {
  S.trips = { who, items: [], more: false, loaded: false };
  await load("left");
}

// The switch was turned, here or in Settings: say so where it shows.
async function neverSendChanged() {
  await loadLeft();
  updatePage();
}

function dateSince(value) {
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? "" : date.toLocaleDateString(undefined, { day: "numeric", month: "long", year: "numeric" });
}

// Not "times": a plain script's names are every script's.
const timesOver = (n) => (n === 1 ? "once" : n === 2 ? "twice" : `${fmt(n)} times`);

// Since when, in words that are true of the whole of it. A date alone would take in that day's
// morning, whose lines went when the record was cleared or begun again in the afternoon.
function leftSince(left) {
  const date = dateSince(left.since);
  if (left.because === "cleared") return `since you cleared the record on ${date}`;
  if (left.because === "damaged") return `since ${date}, when a new record was begun`;
  if (left.days) return left.days === 365 ? "in the last year" : `in the last ${fmt(left.days)} ${plural(left.days, "day")}`;
  return `since ${date}`;
}

// "Nothing of yours has left this Mac since 23 December 2026": Settings' line and Home's.
function leftSentence() {
  if (!S.left?.since) return S.left?.unreadable ? "The record can’t be opened, so nothing is sent until it can" : "";
  const since = leftSince(S.left);
  return S.left.left ? `Words of yours have left ${where()} ${timesOver(S.left.left)} ${since}` : `Nothing of yours has left ${where()} ${since}`;
}

// One quiet line for Home.
function leftLine() {
  const text = leftSentence();
  return text ? `<p class="note">${esc(text)}. <button type="button" class="link" data-page-link="left">${S.left.left ? "See what" : "How it knows"}</button></p>` : "";
}

function privacyRows(switches) {
  const rows = switchRows(switches, "privacy");
  const text = leftSentence();
  if (text) {
    rows.push(settingRow("what_left", `What left ${where()}`, text, `<button type="button" class="link" data-page-link="left">See the record</button>`));
  }
  rows.push(settingRow("things", "Your things", "Where everything is, all of it saved as a folder, and words and settings from another computer", '<button type="button" class="link" data-page-link="things">Open</button>'));
  return [...rows, ...switchRows(switches, "network")];
}

const YOURS = ["sent", "handed", "read"];
const SHARED_FILES = ["collection", "shared_words"]; // written in a folder of yours, for others to read
const WHY = {
  compare_cloud: "To transcribe one external recording with AssemblyAI",
  speech_api: "To transcribe one external recording",
  write_up: "To write up notes",
  ask: "To answer a question about your meetings",
  chat: "To answer in a meeting’s chat",
  edit: "To edit text you selected",
  rewrite: "To rewrite a dictation",
  shape: "To write a voice note another way",
  shadow: "To clean up a dictation a second time",
  send_to: "Send to",
  share: "To give notes to somebody",
  collection: "Written on a page you share",
  shared_words: "Written in a file of words you share",
  model: "A download",
  calendar: "To read your calendar",
  join: "You joined a call",
  update: "To look for a new version",
  update_download: "To download a new version",
  update_page: "To read about a new version",
  get_answerer: "To get a program that answers questions",
  notes_model: "To get a model that writes notes here",
};
// What an assistant did, by the tool it used (mcp.py).
const READS = {
  live_meeting: "Followed a meeting as it was recorded",
  list_meetings: "Listed your meetings",
  get_transcript: "Read a transcript",
  search_transcripts: "Searched your transcripts",
  list_folders: "Listed your folders",
  prompt: "Was given a meeting you chose",
  week: "Was given the week’s calls",
  get_decisions: "Read what was decided",
  get_action_items: "Read what is to do",
  ask_user_by_voice: "Was given your spoken answer",
};

// "sent 8 times, put into another app once".
function leftHow(places) {
  const count = (kind) => places.filter((place) => place.kind === kind && !place.stopped).reduce((n, place) => n + place.count, 0);
  return [["sent", "sent"], ["handed", "put into another app"], ["read", "read by an assistant"]]
    .filter(([kind]) => count(kind))
    .map(([kind, words]) => `${words} ${timesOver(count(kind))}`)
    .join(", ");
}

function tripWhy(trip) {
  if (trip.kind === "read") return READS[trip.what] || "Read from Talkies";
  if (trip.kind === "handed") return "You put a meeting into it";
  const why = WHY[trip.why] || "";
  if (trip.kind === "fetched" && trip.what) return trip.what[0].toUpperCase() + trip.what.slice(1);
  if (trip.why === "shared_words" && trip.what) return `${why}, from ${trip.what}`;
  if (trip.why === "send_to" && trip.what) return `Send to: ${trip.what.replace("my_notes", "your own notes")}`;
  return why;
}

// How it ended, where that isn't simply "it went".
function tripEnd(trip) {
  const yours = YOURS.includes(trip.kind);
  if (trip.state === "blocked") return "Stopped by Never send anything";
  if (trip.state === "unsent" && SHARED_FILES.includes(trip.why)) return "Couldn’t be written, so nothing was shared";
  if (trip.state === "failed" && SHARED_FILES.includes(trip.why)) return "It was written, but something went wrong right after";
  if (trip.state === "unsent") return yours ? "Couldn’t be reached, so nothing was sent" : "Couldn’t be reached";
  if (trip.state === "failed") return yours ? "It went, but the answer was an error or never came" : "Didn’t finish";
  if (trip.state === "going") return "Under way";
  if (trip.state === "unknown") return "Talkies stopped before it ended";
  return "";
}

// What it was about, where History has no row to open: words that left are listed all the same.
function tripMissing(trip, items) {
  const never = items.some((item) => item.lost);
  if (!never && !items.some((item) => item.unsaved)) return "";
  if (trip.why === "edit") return trip.state === "going" ? "" : "The edit isn’t in History";
  if (trip.why === "rewrite") return never ? "The dictation itself couldn’t be saved" : "A dictation that isn’t in History";
  return never ? "The recording itself couldn’t be saved" : "A recording that wasn’t saved, or is still going";
}

function tripRow(trip) {
  const items = trip.items || [];
  const shown = items.filter((item) => item.title);
  const gone = items.filter((item) => item.gone).length;
  const about = [
    tripWhy(trip),
    trip.words ? `${fmt(trip.words)} ${plural(trip.words, "word")}` : "",
    trip.times > 1 ? timesOver(trip.times) : "",
  ].filter(Boolean).join(" · ");
  const via = trip.via && trip.via !== trip.who && trip.via !== "MCP" ? `, ${trip.kind === "sent" && trip.why === "send_to" ? `“${trip.via}”` : `through ${trip.via}`}` : "";
  const links = shown.slice(0, 5).map((item) => `<button type="button" class="link" data-action="open-item" data-id="${Number(item.id)}">${esc(item.title)}, ${esc(shortWhen(item.made))}</button>`);
  if (shown.length > 5) links.push(`and ${fmt(shown.length - 5)} more`);
  if (gone) links.push(gone === 1 ? "An item deleted since" : `${fmt(gone)} items deleted since`);
  const missing = tripMissing(trip, items);
  if (missing) links.push(missing);
  const end = tripEnd(trip);
  const stopped = trip.state === "blocked" || trip.state === "unsent";
  return `<div class="row trip${stopped ? " dim" : ""}"><span><span class="say">${esc(trip.who)}${esc(via)}</span><span class="app-n">${esc(about)}</span>${
    links.length ? `<span class="app-n on">${links.join("")}</span>` : ""
  }${end ? `<span class="app-n${trip.state === "failed" ? " err" : ""}">${end}</span>` : ""}</span><span class="tm">${esc(whenLong(trip.until || trip.at))}</span></div>`;
}

async function clearLeft() {
  S.clearing = "now";
  updatePage();
  try {
    await sendJson("/api/left", "POST", { action: "clear" });
    S.trips = { who: "", items: [], more: false, loaded: false };
    cannot("The record was cleared, which can’t be undone");
    showToast("The record is cleared");
    await loadTrips();
  } catch (error) {
    showToast(error.message, "error");
  }
  S.clearing = false;
  updatePage();
}

// How long lines are kept, and the end of all of them. Only here, in the window.
function keepingGroup(left) {
  const rows = optionRows(S.settings?.options || {}, ["left_retention_days"]);
  if (left.places?.length || left.because === "damaged") {
    const aside = left.because === "damaged" ? ", and the damaged record goes with them" : "";
    rows.push(
      S.clearing
        ? `<div class="fr" role="alertdialog" aria-label="Clear the record"><span><b>Clear the record?</b><span class="s">Every line goes${aside}, except for a send still under way. This doesn’t call back anything that was sent, and it can’t be undone.</span></span><span class="acts" style="margin:0"><button type="button" class="btn del" data-action="left-clear-confirm"${S.clearing === "now" ? " disabled" : ""}>Clear the record</button><button type="button" class="btn" data-action="left-clear-cancel">Cancel</button></span></div>`
        : `<div class="fr"><span><b>Clear the record</b><span class="s">The page then says when you did</span></span><button type="button" class="btn" data-action="left-clear">Clear the record…</button></div>`,
    );
  }
  return rows.length ? `<div class="sh"><h2>Keeping the record</h2></div><div class="grp">${rows.join("")}</div>` : "";
}

function leftPage() {
  const left = S.left;
  if (!left) return '<p class="empty">Loading…</p>';
  const on = switchRows(S.settings?.switches || {}, "privacy");
  const control = on.length ? `<div class="grp never">${on.join("")}</div>` : "";
  if (left.unreadable) {
    return `<div><div class="head"><div><h2 class="big">The record can’t be opened</h2><p class="lead">Until it can, Talkies sends nothing: ${esc(left.unreadable)}.</p></div></div>${control}</div>`;
  }
  const since = leftSince(left);
  const head = left.left
    ? [`${fmt(left.left)} ${plural(left.left, "time")}`, `Words of yours have left ${where()} ${since}: ${leftHow(left.places)}.`]
    : ["Nothing", `Nothing you said, wrote or recorded has left ${where()} ${since}${left.because ? "" : ", when Talkies began to keep this record"}.`];
  const why = { damaged: " The record before it was damaged and set aside.", kept: " Older lines have been removed, as you chose." }[left.because] || "";
  // What a missing line means: lines that are gone, or a time before there were any.
  const before = {
    cleared: `What left before you cleared the record on ${esc(dateSince(left.since))}. A recording from before then may have left, though nothing here says so.`,
    kept: `What left before ${esc(dateSince(left.since))}. A recording from before then may have left, though nothing here says so.`,
  }[left.because] || `Anything before ${esc(dateSince(left.since))}.`;
  // Each place once, whatever went there; and apart, those that were only asked for something.
  const places = [...new Set((left.places || []).map((place) => place.who))];
  const asked = (left.places || []).filter((place) => !YOURS.includes(place.kind) && !place.stopped);
  const { who, items, more, loaded } = S.trips;
  const options = [["", "Everywhere your words went"], ...places.map((place) => [place, place])];
  const filter = places.length
    ? `<select class="pop" data-input="left-who" aria-label="Show">${options.map(([value, name]) => `<option value="${esc(value)}"${value === who ? " selected" : ""}>${esc(name)}</option>`).join("")}</select>`
    : "";
  const list = items.length
    ? `<div class="grp">${items.map(tripRow).join("")}</div>${more ? '<p class="note"><button type="button" class="link" data-action="left-more">Show older</button></p>' : ""}`
    : `<div class="grp"><p class="empty">${loaded ? "Nothing yet." : "Loading…"}</p></div>`;
  return `<div>
    <div class="head"><div><h2 class="big">${esc(head[0])}</h2><p class="lead">${esc(head[1])}${why}</p></div></div>
    ${control}
    ${places.length || items.length ? `<div class="sh tall"><h2>${who && items.length && !items.some((trip) => YOURS.includes(trip.kind)) ? "What Talkies asked for" : "What left"}</h2>${filter}</div>${list}` : ""}
    ${
      asked.length
        ? `<div class="sh"><h2>Downloads and links</h2></div><div class="grp">${asked
            .map((place) => `<button type="button" class="row" data-action="left-who" data-who="${esc(place.who)}"><span><span class="say">${esc(place.who)}</span><span class="app-n">${place.kind === "opened" ? "Opened" : "Asked"} ${timesOver(place.count)}</span></span><span class="tm">${esc(whenLong(place.last))}</span></button>`)
            .join("")}</div><p class="note">Nothing of yours was sent for these: Talkies asked for a file, or opened a link you clicked. The other end sees your internet address, as with any web page.</p>`
        : ""
    }
    <div class="sh"><h2>What this can’t see</h2></div>
    <ul class="note limits">
      <li>What an assistant does next. One you let read Talkies (Claude Code, Codex), or an app you put a meeting into, can send it on; Talkies records that it was given, and no more.</li>
      <li>What you dictate into an app, paste or copy yourself, and files Talkies saves in a folder that another program syncs.</li>
      <li>Other programs on ${where()} that open Talkies’ own files, or run Talkies from a terminal.</li>
      <li>${before}</li>
    </ul>
    ${keepingGroup(left)}
    <p class="note">The record says where, when, why and how many words, never the words. It stays on ${where()}. If Talkies can’t write a line here first, it doesn’t send.</p></div>`;
}
