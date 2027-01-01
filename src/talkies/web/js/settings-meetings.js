"use strict";

/* "Finds answers by meaning" (meaning.py): on needs a model, which nothing downloads until the
   button here is pressed; then how far the meetings have been read. */
function meaningRows(label, detail, on, more) {
  const state = S.service?.meaning || {};
  const size = sizeLabel(state.size);
  const download = state.download || {};
  const fetching = ["downloading", "loading", "failed"].includes(download.state) && !state.ready;
  const asking = S.meaningAsked && !state.ready && !fetching;
  const reading = on && state.ready && state.waiting ? `. ${fmt(state.waiting)} ${state.waiting === 1 ? "meeting" : "meetings"} still to read, ${state.on_battery ? `once ${where()} is on mains power` : "in the background"}` : "";
  const rows = [
    settingRow("search_by_meaning", label, `${detail}${reading}`, toggle(on || state.ready ? "option" : "meaning-ask", "search_by_meaning", label, on || asking), { more }),
  ];
  if (fetching) {
    rows.push(speechDownloadRow(download, "meaning-download"));
  } else if (asking || (on && !state.ready)) {
    rows.push(
      `<div class="fr wraps"><span><b>${esc(state.label || "The model")} isn’t downloaded yet</b><span class="s">Downloaded once from Hugging Face. It then reads the last ${fmt(state.days || 90)} days of your meetings on ${where()}, in the background and only on mains power, at a few minutes of processor time for an hour of talk. Older meetings are found by their words alone unless you ask for them too. Nothing is sent anywhere</span></span><span class="acts" style="margin:0"><button type="button" class="btn pri" data-action="meaning-download">Download and use${size ? ` (${esc(size)})` : ""}</button><button type="button" class="btn" data-action="meaning-cancel">Cancel</button></span></div>`,
    );
  }
  return rows;
}

// What reading so much talk takes, at three minutes of the processor for an hour of it: what an
// Apple M5 needed (docs/meetings.md).
function readingTime(seconds) {
  const minutes = seconds / 1200;
  if (minutes < 90) return `${fmt(Math.max(1, Math.round(minutes)))} ${plural(Math.max(1, Math.round(minutes)), "minute")}`;
  return `${fmt(Math.round(minutes / 60))} hours`;
}

/* "Reads older meetings too": shown once there is something to read them with, and with what it
   would take, since a few years of meetings are hours of work. */
function olderMeaningRow(label, detail, on, switches) {
  const state = S.service?.meaning || {};
  if (!switches.search_by_meaning || !state.ready) return [];
  const left = !on && state.older ? `. ${fmt(state.older)} older ${plural(state.older, "meeting")}${state.older_seconds ? `: about ${readingTime(state.older_seconds)} of processor time, on mains power only` : ""}` : "";
  return [settingRow("search_by_meaning_older", label, `${detail}${left}`, toggle("option", "search_by_meaning_older", label, on))];
}

/* "Write meeting notes with": a model on this computer, or a subscription CLI that is installed
   (Claude Code, Codex). Choosing a CLI says where meetings will go and waits for one click. */
function notesGroup(settings) {
  const choices = settings.notes_providers || [];
  const values = settings.options || {};
  const provider = settings.notes_provider || "local";
  const automatic = switchRows(settings.switches || {}, "meeting-notes");
  // The model on this computer, or the subscription's model: typed, saved when the field is left.
  const models = provider === "local" ? optionRows(values, ["notes_model_url", "notes_model"]) : optionRows(values, ["notes_provider_model"]);
  if (choices.length < 2 && provider === "local") return models.length || automatic.length ? ["Meeting notes", [...automatic, ...models]] : null;
  const current = S.notesPending || settings.notes_provider || "local";
  const options = choices
    .map((choice) => {
      const label = choice.id === "local" ? `A model on ${where()} (Ollama, LM Studio)` : `${choice.label}${choice.installed === false ? " (not installed)" : ""}`;
      return `<option value="${esc(choice.id)}"${choice.id === current ? " selected" : ""}>${esc(label)}</option>`;
    })
    .join("");
  const rows = [
    `<div class="fr" data-row="notes_provider"><span><b>Write meeting notes with</b><span class="s">Private meetings are only ever written up on ${where()}</span></span><select class="pop" data-input="notes-provider" aria-label="Write meeting notes with">${options}</select></div>`,
  ];
  const pending = S.notesPending && choices.find((choice) => choice.id === S.notesPending);
  if (pending) {
    rows.push(
      `<div class="fr"><span><b>${esc(pending.consent || "Meeting transcripts leave this computer when you write up notes.")}</b></span><span class="acts" style="margin:0"><button type="button" class="btn pri" data-action="notes-provider-confirm">Use ${esc(pending.name)}</button><button type="button" class="btn" data-action="notes-provider-cancel">Cancel</button></span></div>`,
    );
  } else {
    const chosen = choices.find((choice) => choice.id === settings.notes_provider && choice.consent);
    if (chosen) rows.push(`<div class="fr"><span><span class="s">${sendingOff(settings, chosen.name) || esc(chosen.consent)}</span></span></div>`);
  }
  return ["Meeting notes", [...automatic, ...rows, ...models]];
}

async function chooseNotesProvider(value) {
  // Anything but this computer sends meetings away: nothing changes until the user confirms.
  if (value !== "local") {
    S.notesPending = value;
    updatePage();
    return;
  }
  await saveNotesProvider(value);
}

async function saveNotesProvider(value) {
  S.notesPending = null;
  try {
    const response = await sendJson("/api/options", "POST", { key: "notes_provider", value });
    S.settings = response.settings || S.settings;
    cannot(SENDING);
    await loadNotesModel({ fresh: true });
  } catch (error) {
    showToast(error.message, "error");
  }
  updatePage();
}

/* Write-up templates: the five built in, which can be duplicated, and the user's own: a name,
   what the notes should cover, and optionally their sections. Offered wherever a write-up is
   asked for (the meeting page, History, talkies write-up --template, MCP). */
async function loadTemplates() {
  try {
    const response = await getJson("/api/templates");
    S.templates = response.templates || [];
  } catch {
    /* an older service: the templates the notes model listed */
  }
}

function templateLabel(id) {
  return S.templates.find((t) => t.id === id)?.label || "";
}

/* A template's instructions in a line: without the Markdown marks and the "Write up … in
   Markdown:" opening every built-in shares, cut at a word with an ellipsis. */
function templateSummary(text, limit = 140) {
  let line = compact(text).replace(/\*\*/g, "").replace(/^Write up [^:]{0,80}? in Markdown:\s*/i, "");
  line = line.charAt(0).toUpperCase() + line.slice(1);
  if (line.length <= limit) return line;
  const cut = line.slice(0, limit);
  return `${cut.slice(0, Math.max(cut.lastIndexOf(" "), limit - 20)).replace(/[\s,;:.]+$/, "")}…`;
}

// What each built-in covers, in words: their instructions are written for a model.
const TEMPLATE_SAYS = {
  general: "A short summary, key points, decisions and action items",
  standup: "For each person what is done, next and blocked, then action items",
  one_on_one: "A short summary, topics, feedback either way, and action items",
  interview: "A short summary, strengths and concerns with the evidence, questions, next steps",
  customer: "A summary, needs and pain points, objections, what we promised, next steps",
};

function templateGroup() {
  if (!S.templates.length) return null;
  const t = S.tpl;
  const rows = S.templates
    .filter((tpl) => tpl.id !== t.editing)
    .map((tpl) => {
      const what = tpl.builtin && TEMPLATE_SAYS[tpl.id] ? TEMPLATE_SAYS[tpl.id] : tpl.sections?.length ? `Sections: ${tpl.sections.join(", ")}` : templateSummary(tpl.instructions);
      const dup = `<button type="button" class="btn" data-action="tpl-duplicate" data-id="${esc(tpl.id)}" aria-label="Duplicate ${esc(tpl.label)}">Duplicate</button>`;
      const own = tpl.builtin
        ? ""
        : `<button type="button" class="btn" data-action="tpl-edit" data-id="${esc(tpl.id)}" aria-label="Edit ${esc(tpl.label)}">Edit</button>`;
      const remove = tpl.builtin
        ? ""
        : `<button type="button" class="icon-btn" data-action="tpl-delete" data-id="${esc(tpl.id)}" aria-label="Delete ${esc(tpl.label)}" title="Delete">${svg("x")}</button>`;
      return `<div class="fr" data-row="template-${esc(tpl.id)}"><span><b>${esc(tpl.label)}${tpl.builtin ? "" : ' <span class="tag">Yours</span>'}</b><span class="s">${esc(what)}</span></span><span class="acts" style="margin:0">${own}${dup}${remove}</span></div>`;
    });
  if (t.open || t.editing) {
    const err = (key) => (t.fields?.[key] ? `<span class="s err">${esc(t.fields[key])}</span>` : "");
    rows.push(`<form class="addform stack" data-row="template-new" data-form="tpl">
      <label>Name${err("name")}<input class="field" name="name" data-input="tpl-name" maxlength="60" required value="${esc(t.name)}" placeholder="Sales discovery" autocomplete="off" spellcheck="true"></label>
      <label>What the notes should cover${err("instructions")}<textarea class="field" name="instructions" data-input="tpl-instructions" maxlength="4000" rows="4" placeholder="This is a first call with a customer. Note their budget, timeline and who decides, and quote any numbers exactly." spellcheck="true">${esc(t.instructions)}</textarea></label>
      <label>Sections, one per line (optional)${err("sections")}<textarea class="field" name="sections" data-input="tpl-sections" rows="4" placeholder="Summary&#10;Budget and timeline&#10;Who decides&#10;Next steps" spellcheck="true">${esc(t.sections)}</textarea></label>
      ${t.error && !Object.keys(t.fields || {}).length ? `<p class="form-state err" role="status">${esc(t.error)}</p>` : ""}
      <span class="acts" style="margin:0"><button type="submit" class="btn pri">${t.editing ? "Save template" : "Add template"}</button><button type="button" class="btn" data-action="tpl-cancel">Cancel</button></span>
    </form>`);
  } else {
    rows.push(`<div class="fr" data-row="template-new"><span><b>Your own template</b><span class="s">A name, what the notes should cover, and their sections</span></span><button type="button" class="btn" data-action="tpl-new">New template</button></div>`);
  }
  return ["Write-up templates", rows, "Templates say what a write-up covers and how it’s laid out. Built-in ones can’t be changed; duplicate one to start from it.", true];
}

function templateDraft(tpl) {
  return {
    open: !tpl,
    editing: tpl?.id || "",
    name: tpl?.label || "",
    instructions: tpl?.instructions || "",
    sections: (tpl?.sections || []).join("\n"),
    error: "",
    fields: {},
  };
}

async function deleteTemplate(tpl) {
  if (!tpl) return;
  await changeTemplate({ action: "delete", id: tpl.id }, () => `Deleted ${tpl.label}`);
  if (S.template === tpl.id) S.template = "general";
}

async function changeTemplate(body, done) {
  const was = S.templates.find((one) => one.id === body.id);
  try {
    const response = await sendJson("/api/templates", "POST", body);
    S.templates = response.templates || S.templates;
    S.tpl = templateDraft(null);
    S.tpl.open = false;
    if (body.action === "duplicate" && response.template) {
      // Straight on to changing the copy: that's why it was made.
      S.tpl = templateDraft(response.template);
    }
    const made = response.template;
    const take = (answer) => {
      S.templates = answer.templates || S.templates;
    };
    const saved = (one, action = "save") => ({ action, id: one.id, name: one.label, instructions: one.instructions, sections: one.sections || [] });
    if (body.action === "delete") didSend(done(), `${was.label} is back`, "/api/templates", saved(was, "restore"), body, take);
    else if (body.action === "save" && was) didSend(done(made), `${was.label} is as it was`, "/api/templates", saved(was), saved(made), take);
    else didSend(done(made), `Deleted ${made.label}`, "/api/templates", { action: "delete", id: made.id }, saved(made, "restore"), take);
  } catch (error) {
    if (body.action === "save") {
      S.tpl.error = error.message;
      S.tpl.fields = error.body?.fields || {};
    } else {
      showToast(error.message, "error");
    }
  }
  updatePage();
}

/* Calendar: off by default. Names meetings after the event under way and offers who was invited
   as speaker names; the brief and the reminders need it. Read on this device; an address is
   fetched by Talkies. */
function calendarGroup(settings) {
  const calendar = settings.calendar;
  if (!calendar) return null; // an older service
  const status = S.calendar || {};
  const sw = (key, on, label, detail, more = "") => settingRow(key, label, detail, toggle("calendar-option", key, label, on), { more });
  const system = mac() ? "Calendar on this Mac" : "GNOME Calendar";
  const rows = [
    sw("calendar_names", calendar.names, "Names meetings from your calendar", "The next one is on Home with what was decided last time, each recording gets its event’s name, and Talkies offers to record as one starts", `Read on ${where()}; nothing is sent anywhere.`),
  ];
  // The source can be chosen before the switch is on, so choosing an address never shows
  // macOS's Calendar prompt first.
  {
    const sources = [
      ["system", mac() ? "Calendar (its accounts on this Mac)" : "GNOME Calendar (its accounts)"],
      ["ics", "A calendar address (iCal)"],
    ];
    rows.push(
      `<div class="fr" data-row="calendar_source"><span><b>Which calendar</b><span class="s">${calendar.source === "ics" ? "Talkies fetches this address itself, at most every 15 minutes, and keeps a copy here" : mac() ? "macOS asks once for access to your calendars" : "The calendars shown in GNOME Calendar"}</span></span><select class="pop" data-input="calendar-source" aria-label="Which calendar">${sources
        .map(([value, label]) => `<option value="${value}"${calendar.source === value ? " selected" : ""}>${esc(label)}</option>`)
        .join("")}</select></div>`,
    );
    if (calendar.source === "ics") {
      rows.push(
        `<form class="fr calform" data-row="calendar_ics" data-form="calendar-ics"><span><b>Calendar address</b><span class="s">${calendar.address ? `Using ${esc(calendar.address)}. ` : ""}An https:// address, or the full path of an .ics file. Google’s is its “secret address in iCal format”. Anyone who has it can read the calendar: Talkies keeps it on ${where()}</span></span><span class="acts"><input class="field" name="address" data-input="calendar-ics" value="${esc(S.calAddress)}" placeholder="https://…/basic.ics" aria-label="Calendar address" autocomplete="off" spellcheck="false"><button type="submit" class="btn">Save</button>${calendar.address ? `<button type="button" class="btn" data-action="calendar-remove">Remove</button>` : ""}</span></form>`,
      );
    }
  }
  if (calendar.names) {
    rows.push(calendarState(status, system));
    rows.push(sw("meeting_brief", calendar.brief, "Briefs you before meetings", "Five minutes before, and on the Meetings page: what was decided last time, and what is still to do", "From write-ups on this device, of earlier meetings with the same name or people."));
    if ("reminder" in calendar) {
      rows.push(sw("meeting_reminder", calendar.reminder, "Reminds you as meetings start", "A minute before one with a call link, Join opens the call and records it", "As a meeting in person starts, Talkies offers to record it. Nothing records without a click."));
    }
  }
  return ["Calendar", rows];
}

function calendarState(status, system) {
  const line = (text, action = "") => `<div class="fr"><span><span class="s">${esc(text)}</span></span>${action}</div>`;
  if (!status.state || status.state === "off") return line("Checking the calendar…");
  if (status.state === "ok") {
    const next = status.next ? ` Next: ${status.next.title}, ${timeLabel(status.next.start)}.` : "";
    const stale = status.refresh_error ? ` ${status.refresh_error}: using the copy from ${status.fetched_at ? whenLong(status.fetched_at) : "earlier"}.` : "";
    return line(`Reading ${status.source === "ics" ? "your calendar address" : system}: ${status.events} ${plural(status.events, "event")} today.${next}${stale}`);
  }
  if (status.state === "permission") {
    return line(status.message || "Talkies needs access to your calendars", `<button type="button" class="btn" data-action="calendar-allow">Allow access</button>`);
  }
  return line(status.message || "The calendar couldn’t be read");
}

async function loadCalendar() {
  try {
    S.calendar = await getJson("/api/calendar");
  } catch {
    S.calendar = null; /* an older service */
  }
  if (S.page === "settings") updatePage();
}

async function setCalendar(key, value) {
  try {
    const response = await sendJson("/api/options", "POST", { key, value });
    S.settings = response.settings || S.settings;
    if (key === "calendar_ics") S.calAddress = "";
    cannot("Undo leaves your calendar alone. Change it where you did");
  } catch (error) {
    showToast(error.message, "error");
    updatePage();
    return false;
  }
  updatePage();
  await loadCalendar();
  return true;
}

async function allowCalendar() {
  try {
    await sendJson("/api/calendar/allow", "POST", {});
    showToast("macOS asks for access to your calendars");
  } catch (error) {
    showToast(error.message, "error");
  }
  // The prompt stays up until answered: look again in a moment.
  window.setTimeout(loadCalendar, 4000);
}

const BACKGROUNDS = [
  ["rich", "Rich"],
  ["subtle", "Subtle"],
  ["off", "Off"],
];

async function loadPeople() {
  try {
    const response = await getJson("/api/people");
    S.people = response.people || [];
    S.yourVoice = response.your_voice || null;
    if (S.page === "settings") updatePage();
  } catch {
    S.people = null; /* an older service: no list */
    S.yourVoice = null;
  }
}

function peopleGroup() {
  if (!S.people?.length && !S.yourVoice) return null;
  const own = S.yourVoice ? [ownVoiceRow()] : [];
  return [
    "Saved voice profiles",
    [...own, ...(S.people || []).map(
      (person) => S.forgetting === person.name
        ? `<div class="fr" role="alertdialog" aria-label="Forget ${esc(person.name)}’s voice"><span><b>Forget ${esc(person.name)}’s voice?</b><span class="s">This deletes the saved recognition profile and can’t be undone. Existing meeting audio, speaker labels and names stay.</span></span><span class="acts" style="margin:0"><button type="button" class="btn del" data-action="forget-person-yes" data-name="${esc(person.name)}">Forget it</button><button type="button" class="btn" data-action="forget-person-no">Cancel</button></span></div>`
        : `<div class="fr" data-row="person-${esc(person.name)}"><span><b>${esc(person.name)}</b><span class="s">${person.meetings} ${plural(person.meetings, "meeting")}, ${esc(fmtSeconds(person.seconds))} heard</span></span><button type="button" class="btn" data-action="forget-person" data-name="${esc(person.name)}">Forget voice…</button></div>`,
    )],
  ];
}

function ownVoiceRow() {
  if (S.forgettingOwn) return `<div class="fr" role="alertdialog" aria-label="Forget your voice"><span><b>Forget your voice and turn off voice memory?</b><span class="s">Deletes your saved recognition profile and stops it being learned again from kept dictations. Other people’s profiles, recordings and names stay. You can enable voice memory again later.</span></span><span class="acts"><button type="button" class="btn del" data-action="forget-own-yes">Forget my voice</button><button type="button" class="btn" data-action="forget-own-no">Cancel</button></span></div>`;
  return `<div class="fr" data-row="your-voice"><span><b>Your voice profile</b><span class="s">${S.yourVoice.samples ? `${esc(fmtSeconds(S.yourVoice.seconds))} learned from saved dictations` : "No active profile saved. A discarded dictation may still hold an earlier profile."}</span></span><button type="button" class="btn" data-action="forget-own">Forget my voice…</button></div>`;
}

async function forgetOwnVoice() {
  try {
    const response = await sendJson("/api/people/forget-own", "POST", {});
    S.people = response.people || [];
    S.yourVoice = response.your_voice || null;
    await loadSettings();
    cannot("Your saved voice profile was deleted");
    showToast("Forgot your voice. Voice memory is off");
  } catch (error) {
    showToast(error.message, "error");
  }
  updatePage();
}

async function forgetPerson(name) {
  try {
    const response = await sendJson("/api/people/forget", "POST", { name });
    S.people = response.people || [];
    S.yourVoice = response.your_voice || null;
    cannot(`${name}’s voice was forgotten, which can’t be undone`);
    showToast(`Forgot ${name}’s voice; meetings keep the name`);
  } catch (error) {
    showToast(error.message, "error");
  }
  updatePage();
}

const STYLE_KINDS = [
  ["messages", "Messages", "Slack, WhatsApp, Messages, Discord, Teams"],
  ["email", "Email", "Mail, Outlook, Spark, Superhuman, Thunderbird"],
  ["code", "Code", "Terminals and editors"],
  ["other", "Everything else", "Browsers, documents and other apps"],
];
const STYLE_CHOICES = [
  ["as-said", "As said"],
  ["formal", "Formal"],
  ["casual", "Casual: no final full stop"],
  ["lowercase", "lowercase, no final full stop"],
];
