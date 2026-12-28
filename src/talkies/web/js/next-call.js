"use strict";

/* The next meeting in the calendar with its brief, asked for by name (⌘K, "next call"). With the
   calendar off, what one gets by turning it on, and the button that does. Home and Meetings offer
   that once, in one quiet line, to somebody who records meetings. */

const callSheet = document.querySelector("#next-call");
const nextCall = { now: null, asked: false, busy: false, error: "", timer: null, html: "" };

const calendarOn = () => Boolean(S.settings?.calendar?.names);

const CALENDAR_OFFER = "calendar-offer"; // "no" once "Not now" was pressed
const CALLS_ENOUGH = 2; // meetings recorded, before the calendar is worth offering

function calendarRow() {
  if (!S.settings?.calendar || calendarOn() || keptChoice(CALENDAR_OFFER, "")) return "";
  if (Number(S.stats?.by_mode?.meeting || 0) < CALLS_ENOUGH) return "";
  const button = (yes, words) => `<button type="button" class="btn" data-action="calendar-offer" data-yes="${yes}" data-focus="calendar-offer-${yes}">${words}</button>`;
  return homeRow(svg("calendar"), "See your next meeting here", "With what was decided last time and what is still open, from your calendar.", `${button("", "Not now")}${button("1", "Turn it on")}`);
}

// On the Meetings page, a card of its own.
function calendarLine() {
  const row = calendarRow();
  return row && `<div class="grp todo fix cal-offer">${row}</div>`;
}

async function calendarOffered(yes) {
  if (yes) return openNextCall({ on: true });
  keepChoice(CALENDAR_OFFER, "no");
  return updatePage();
}

/* ---------- the sheet ---------- */

callSheet.addEventListener("click", (event) => {
  if (event.target === callSheet) callSheet.close(); // beside the sheet
  const button = event.target.closest?.("[data-do]");
  if (button?.dataset.do === "on") turnCalendarOn();
  else if (button?.dataset.do === "allow") askForCalendar();
  else if (button) callSheet.close();
  else if (event.target.closest?.("[data-action], [data-page-link]")) {
    nextCall.left = true; // for another page, which says itself where the keys go on
    callSheet.close();
  }
});
callSheet.addEventListener("keydown", (event) => event.stopPropagation()); // not for the page under it
callSheet.addEventListener("close", () => {
  window.clearTimeout(nextCall.timer);
  // Turned on, the offer that opened it is gone from the page: the keys go on from what is there.
  const lost = document.activeElement === document.body || callSheet.contains(document.activeElement);
  if (lost && !nextCall.left) (nodes.page.querySelector(".todo.fix button") || nodes.page.querySelector("button"))?.focus();
});

async function openNextCall({ on = false } = {}) {
  Object.assign(nextCall, { now: null, asked: false, busy: false, error: "", html: "", left: false });
  drawNextCall();
  callSheet.showModal();
  if (on && !calendarOn()) await turnCalendarOn();
  else await lookNextCall();
}

async function lookNextCall() {
  window.clearTimeout(nextCall.timer);
  const waited = nextCall.now?.state === "permission";
  try {
    nextCall.now = await getJson("/api/next-call");
    nextCall.error = "";
  } catch (error) {
    nextCall.error = error.message;
  }
  drawNextCall();
  // macOS's own question stays up until it is answered: looked at again meanwhile.
  if (callSheet.open && nextCall.asked && nextCall.now?.state === "permission") nextCall.timer = window.setTimeout(lookNextCall, 2000);
  if (waited && nextCall.now?.state === "ok") {
    await loadRecall(); // allowed: Home has the next meeting behind the sheet
    updatePage();
  }
}

async function turnCalendarOn() {
  Object.assign(nextCall, { busy: true, error: "" });
  drawNextCall();
  try {
    // The brief as well: what was decided last time is what it is turned on for.
    for (const key of ["calendar_names", "meeting_brief"]) {
      const response = await sendJson("/api/options", "POST", { key, value: true });
      S.settings = response.settings || S.settings;
    }
    cannot("Undo leaves your calendar alone. Change it where you did");
  } catch (error) {
    nextCall.error = error.message;
  }
  nextCall.busy = false;
  await lookNextCall();
  if (nextCall.now?.state === "permission") await askForCalendar();
  await loadRecall();
  updatePage();
}

async function askForCalendar() {
  nextCall.asked = true;
  try {
    await sendJson("/api/calendar/allow", "POST", {});
  } catch (error) {
    nextCall.error = error.message;
  }
  await lookNextCall();
}

const WHAT_CALENDAR_GIVES = () => [
  "<b>Your next meeting on Home</b>, within the hour before it, with what was decided last time and what is still open. Five minutes before, Talkies reminds you.",
  "<b>Names for your recordings</b>: each gets its event’s name, and who was invited is offered when you name the voices.",
  "<b>An offer to record</b> as a meeting starts, or to open its call and record it.",
];

function howSoon(start) {
  const minutes = Math.round((new Date(start).getTime() - Date.now()) / 60000);
  if (minutes < 60) return startsIn(start);
  const [hours, rest] = [Math.floor(minutes / 60), minutes % 60];
  return `in ${hours} h${rest ? ` ${rest} min` : ""}`;
}

function nextCallBody() {
  const now = nextCall.now;
  const settings = `<button type="button" class="link" data-page-link="settings" data-setting="calendar_source">`;
  if (nextCall.busy || !now) return [`Your next meeting`, `<p class="note">${nextCall.busy ? "Turning it on…" : "Looking at your calendar…"}</p>`, ""];
  if (now.state === "off") {
    const asks = mac() ? "macOS asks you once to allow it." : "The accounts are those of GNOME Calendar.";
    return [
      "Your next meeting",
      `<p class="lead">Talkies can show it, with your calendar turned on. You get:</p><ul class="gives">${WHAT_CALENDAR_GIVES().map((line) => `<li>${line}</li>`).join("")}</ul><p class="note">It is read on ${where()} and sent nowhere. ${asks} ${settings}Use a calendar’s address instead</button></p>`,
      '<button type="button" class="btn pri" data-do="on" data-focus="next-go">Turn on the calendar</button>',
    ];
  }
  if (now.state === "permission") {
    return [
      "Your next meeting",
      `<p class="lead">${nextCall.asked ? "macOS asks whether Talkies may read your calendars. Choose Allow Full Access: Talkies only reads." : esc(now.message || "Talkies needs access to your calendars")}</p>`,
      `<button type="button" class="btn pri" data-do="allow" data-focus="next-go">${nextCall.asked ? "Ask again" : "Allow access"}</button>`,
    ];
  }
  if (now.state !== "ok") return ["Your next meeting", `<p class="lead">${esc(now.message || "The calendar couldn’t be read")}</p><p class="note">${settings}Show the calendar in ${pageLabel("settings")}</button></p>`, ""];
  if (!now.event) return ["Nothing in the next 12 hours", '<p class="lead">Your calendar has no meeting until then. The next one shows on Home an hour before it starts.</p>', ""];
  const { event, brief } = now;
  const names = (event.attendees || []).map((person) => person.name).filter(Boolean);
  const more = names.length - 3;
  const who = names.length ? `, with ${more > 1 ? `${names.slice(0, 3).join(", ")} and ${more} others` : andList(names)}` : "";
  return [
    `${event.title || "Your next meeting"} ${howSoon(event.start)}`,
    `<p class="lead">${esc(`${timeLabel(event.start)} to ${timeLabel(event.end)}${who}`)}</p>${brief ? `<div class="brief">${briefBody(brief)}</div>` : ""}`,
    "",
  ];
}

function drawNextCall() {
  const [title, body, button] = nextCallBody();
  const html = `<h2 id="next-call-t">${esc(title)}</h2>${body}${nextCall.error ? `<p class="note err" role="alert">${esc(nextCall.error)}</p>` : ""}<div class="acts sheet-end"><button type="button" class="btn" data-do="close" data-focus="next-close">Close<kbd>esc</kbd></button>${button}</div>`;
  if (nextCall.html === html) return;
  nextCall.html = html;
  const had = callSheet.contains(document.activeElement);
  callSheet.innerHTML = html;
  if (had) (callSheet.querySelector('[data-focus="next-go"]') || callSheet.querySelector('[data-do="close"]'))?.focus();
}

/* ---------- a meeting that just ended, on Home ---------- */

const CALLS_OPENED = "calls-opened"; // the ids of the last meetings opened
const CALLS_DISMISSED = "calls-dismissed"; // explicitly put away, without recording their contents
const callsDismissed = new Set(); // also works for this window when local storage is unavailable

function callOpened(id) {
  const opened = keptChoice(CALLS_OPENED, []);
  if (!opened.includes(id)) keepChoice(CALLS_OPENED, [id, ...opened].slice(0, 40));
}

function callJustEnded() {
  const dismissed = keptChoice(CALLS_DISMISSED, []);
  const opened = keptChoice(CALLS_OPENED, []);
  const calls = (S.recall?.ended || []).filter((one) => !dismissed.includes(one.meeting_id) && !callsDismissed.has(one.meeting_id));
  // Opening a transcript does not finish its write-up. Keep unfinished work ahead of read notes.
  return calls.find((one) => !one.written || one.stale) || calls.find((one) => !opened.includes(one.meeting_id));
}

function dismissCall(id) {
  if (!(S.recall?.ended || []).some((call) => call.meeting_id === id)) return;
  const dismissed = keptChoice(CALLS_DISMISSED, []);
  callsDismissed.add(id);
  if (!dismissed.includes(id)) keepChoice(CALLS_DISMISSED, [id, ...dismissed].slice(0, 40));
  updatePage();
  const next = nodes.page.querySelector('[data-focus="home-call"]');
  if (next) next.focus();
  else focusPage();
  tellReader("Put away from Home. The meeting stays in Meetings.");
}

// Useful notes come before optional voice names. Writing stays an explicit action.
function callNeeds(call) {
  if (S.writing.includes(call.meeting_id) || hereWaits(call.meeting_id)) return ["Its notes are being written", "Open", "open"];
  if (!call.written) return ["No notes yet", "Write notes", "notes"];
  if (call.stale) return ["Its notes are from before your last change", "Review notes", "review"];
  if (call.unnamed && !keptChoice("unnamed", []).includes(call.meeting_id)) return [call.unnamed > 1 ? `${call.unnamed} voices have no name yet` : "One voice has no name yet", call.unnamed > 1 ? "Name the voices" : "Name the voice", "names"];
  return ["Its notes are written", "Read them", "review"];
}

function homeCall({ headline = false } = {}) {
  const call = callJustEnded();
  if (!call) return "";
  const [needs, words, next] = callNeeds(call);
  const ago = Math.round((Date.now() - new Date(call.ended_at).getTime()) / 60000);
  const day = dayLabel(call.ended_at) === "Today" ? "" : "yesterday ";
  const ended = ago < 1 ? "Ended just now" : ago < 60 ? `Ended ${ago} min ago` : `Ended ${day}at ${timeLabel(call.ended_at)}`;
  // The other two open its page as well; notes written from here don't.
  const open = next !== "notes" || !localNotes() ? "" : `<button type="button" class="btn" data-action="open-item" data-id="${call.meeting_id}" data-focus="home-call-open" aria-label="Open ${esc(call.title)}">Open</button>`;
  const main = `<button type="button" class="btn${headline ? " pri" : ""}" data-action="home-call" data-next="${next}" data-id="${call.meeting_id}" data-focus="home-call" aria-label="${esc(`${words}: ${call.title}`)}">${words}</button>`;
  const dismiss = `<button type="button" class="btn" data-action="home-call-dismiss" data-id="${call.meeting_id}" aria-label="${esc(`Put ${call.title} away from Home`)}">Put away</button>`;
  if (headline) return `<h2 class="big">${!call.written || call.stale ? "Finish your meeting notes" : "Your meeting notes are ready"}</h2><p class="lead">${esc(`${call.title}. ${ended}. ${needs}.`)}</p><div class="acts home-acts">${main}${open}${dismiss}</div>`;
  return homeRow(svg("people"), esc(call.title), esc(`${ended}. ${needs}.`), `${open}${main}${dismiss}`);
}

// Notes that a model here can write are written; else its page is opened where they are asked for.
async function seeCall(id, next) {
  if (next === "notes" && localNotes()) {
    await writeUp({ dataset: { id: String(id), with: "local" } });
    return;
  }
  await openItem(id);
  if (["notes", "review"].includes(next) && S.meeting?.id === id) showTab("notes");
  if (next === "names" && S.meeting?.id === id) showTab("words");
}
