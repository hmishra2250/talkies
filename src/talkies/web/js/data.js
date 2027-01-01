"use strict";

/* ---------- data ---------- */

// Longer than a very busy computer needs to say that all is well.
const HEALTH_MS = 8000;

let healthAsked = 0;
async function loadHealth({ refreshSetup = true } = {}) {
  if (backendStopped) return;
  const asked = ++healthAsked;
  const previousDownload = S.service?.model_download?.state;
  const previousAnalysis = S.service?.meeting_analysis;
  try {
    const response = await getJson("/api/health", { within: HEALTH_MS });
    if (asked !== healthAsked) return;
    // "busy" is also true for the moment the service answers another request of this page: it is
    // a recording being written after one was made, or when it still is at the next look.
    const before = S.service;
    S.service = response.service || {};
    S.transcribing = Boolean(S.service.busy && (before?.busy || before?.state === "recording"));
    S.offline = false;
    noteStarting(S.service.starting_again);
    // Talkies was updated while this window stayed open: load the new page, unless the user
    // is typing (they'll get it on the next check after they stop).
    if (response.build) {
      if (!S.build) S.build = response.build;
      else if (response.build !== S.build && !hasUnsavedWork() && !document.activeElement?.matches?.("input, textarea, select")) {
        window.location.reload();
        return;
      }
    }
  } catch {
    if (asked !== healthAsked) return;
    if (!S.offline) S.awaySince = Date.now();
    S.offline = true;
  }
  renderStatus();
  // A short write-up may start and finish between polls, before writing_up was observed.
  const analysis = S.service?.meeting_analysis;
  const analyzed = analysis?.revision ?? analysis?.done ?? 0;
  const earlier = previousAnalysis?.revision ?? previousAnalysis?.done ?? 0;
  if (analyzed && analyzed !== earlier) {
    S.insights.clear();
    staleLists();
    // The revision survives separate one-meeting runs. Refresh an open meeting too, even
    // when writing_up was never observed, while keeping its title and notes drafts intact.
    const ids = !onList() ? [] : analysis.completed_id && analyzed - earlier === 1 ? [analysis.completed_id]
      : S.hist.items.filter((item) => item.mode === "meeting").map((item) => item.id);
    if (S.page === "meeting" && S.meeting?.id) ids.push(S.meeting.id);
    if (ids.length) await refreshWritten([...new Set(ids)]);
    S.meetings = null;
    if (["meetings", "insights", "home"].includes(S.page)) await load(S.page, { fresh: true });
  }
  if (S.page === "meetings") updateMeetingAnalysis();
  const writing = S.service?.writing_up || [];
  const finished = S.writing.filter((id) => !writing.includes(id));
  const started = writing.some((id) => !S.writing.includes(id));
  S.writing = writing;
  if (finished.length || started) refreshWritten(finished).then(() => rewrittenNotes(finished));
  // Whether the recording that is being saved now was a note, for the Voice notes page.
  if (S.service?.state === "recording") S.noteRecording = S.service.mode === "note";
  else if (!S.service?.busy) S.noteRecording = false;
  const learnedRevision = S.service?.learned_revision ?? S.service?.learned ?? 0;
  if (learnedRevision !== S.appLearnedRevision && !S.appLearnedLoading) loadAppLearned(learnedRevision);
  const projectsRevision = S.service?.projects_revision;
  if (projectsRevision !== undefined && projectsRevision !== S.projectsRevision && !S.projectsLoading) loadProjects(projectsRevision);
  const misspelledRevision = S.service?.misspelled_revision;
  if (["dictionary", "insights"].includes(S.page) && misspelledRevision !== undefined && misspelledRevision !== S.misspelled?.revision) loadMisspelled();
  noteUpdate(S.service?.update);
  const download = S.service?.model_download;
  const sig = JSON.stringify([
    S.offline, S.service?.state, S.service?.mode, S.service?.paused, S.service?.busy, S.service?.permissions, S.service?.needs_restart, S.service?.screen_recording,
    S.service?.model, S.service?.model_ready, S.service?.model_needed, S.service?.model_size, S.service?.model_also?.label, S.service?.model_upgrade,
    S.service?.model_download_for, download?.model, download?.state, download?.done, download?.total, download?.percent, download?.error, download?.load_failed, S.service?.meaning,
  ]);
  if (sig !== S.serviceSig) {
    S.serviceSig = sig;
    if (S.page === "home" || S.page === "settings" || S.page === "notes") updatePage();
    // A download finished, or a recording ended and the choice made during it now applies.
    const finishedDownload = previousDownload !== download?.state && (download?.state === "done" || download?.load_failed);
    if (S.speech && (S.page === "settings" || (finishedDownload && region("setup") && !S.setupSavingSpeech))) loadSpeech();
  }
  // Permission changes also matter while History or another working page stays open.
  if (refreshSetup && !S.offline && S.page !== "home" && Date.now() - (S.setupAt || 0) > SETUP_STATUS_MS) await loadSetup();
}

// Nobody answers for some seconds while Talkies starts again, and that is no fault: after an update,
// or by itself, to use a permission it was given while it ran. That one it says beforehand, but this
// window may have been covered by System Settings then, and asked nothing.
const AWAY_MS = 20000; // silence is taken for that at first (12 s went by on a very busy Mac)
const TOLD_MS = 60000; // and for longer when it was said

function noteStarting(says) {
  const now = Date.now();
  S.starting = says ? { since: S.starting.since || now, at: now } : { since: 0, at: 0 };
}

// What to say meanwhile, or null. ``waits``: something is under way, which it finishes first.
function startingAgain() {
  const now = Date.now();
  const told = S.starting.at > 0 && now - S.starting.at < TOLD_MS;
  const busy = S.service?.state === "recording" || S.transcribing || now - S.starting.since > AWAY_MS;
  if (told && busy && !S.offline) {
    return { waits: true, line: "Talkies will restart to apply the permission change when the current task finishes." };
  }
  if (told) return { title: "Talkies is starting again", detail: "It takes a few seconds", line: "Talkies is starting again to apply the permission change, which takes a few seconds." };
  if (S.offline && now - S.awaySince < AWAY_MS) return { title: "Talkies isn’t answering", detail: "It may be starting again", line: "Talkies isn’t answering. It may be starting again, which takes a few seconds." };
  return null;
}

// Work that lives only in this page and a reload would lose: a transcript being corrected,
// notes not yet saved, or a form filled in and not yet added (a snippet's expansion with the
// focus already on its button). Also asked by the native window before it quits.
function hasUnsavedWork() {
  if ((lookOpen() && L.before.length) || (panelView && panelField()?.value?.trim())) return true;
  if (S.editing || S.drafts.size || notesDraft || S.addingFiles) return true;
  if ([...S.lineDrafts.values()].some(lineChanged) || mineWaits()) return true;
  if (S.xform.text.trim() && S.xform.text.trim() !== savedInstruction(S.xform.app)) return true;
  if (S.tx.text.trim() && S.tx.text.trim() !== savedTransform(S.tx.editing)?.instruction) return true;
  if (S.tpl.open && (S.tpl.name.trim() || S.tpl.instructions.trim() || S.tpl.sections.trim())) return true;
  if (S.tpl.editing) return true;
  if ((S.fold.open || S.fold.editing != null) && S.fold.name.trim()) return true;
  if (S.newFolder?.name.trim() || S.titleEdit || S.calAddress.trim() || S.inbox.typed.trim()) return true;
  if (S.words.text.trim() || S.words.parts || S.words.snipDraft || S.words.snipAdapt || S.wordDrafts.size || S.things.file?.ticked) return true; // a word half typed, a file looked at
  if ((S.dest.open || S.dest.editing) && (S.dest.name.trim() || S.dest.url || S.dest.token)) return true;
  // A question about past meetings is not work: asking it again costs nothing.
  const fields = nodes.page.querySelectorAll('form[data-form]:not([data-form="ask-meetings"]):not([data-form="chat"]) input, form[data-form] textarea');
  return [...fields].some((field) => field.value !== field.defaultValue);
}

async function loadStats() {
  try {
    const response = await getJson("/api/stats");
    S.stats = response.stats || {};
    S.count = Number(S.stats.count || 0);
    renderNav();
    renderHeader();
  } catch {
    /* the health check reports the outage */
  }
}

async function loadSettings() {
  try {
    const response = await getJson("/api/settings");
    const typing = S.settings?.options?.typing_wpm;
    S.settings = response.settings || {};
    // The typing speed changed elsewhere (another window, config.toml): time saved is recounted.
    if (typing !== undefined && S.settings.options?.typing_wpm !== typing) S.insights.clear();
    applyBackground();
    renderNav();
    if (S.page === "dictionary" || S.page === "settings" || S.page === "home") updatePage();
  } catch {
    /* shown as empty */
  }
  loadPeople();
}

async function loadHotkey() {
  try {
    const response = await getJson("/api/hotkey");
    S.hotkey = response.hotkey || {};
    if (S.page === "shortcuts" || S.page === "home" || (S.page === "settings" && onWayland())) updatePage();
  } catch {
    S.hotkey = null;
  }
}

async function loadInsights(days) {
  const kept = S.insights.get(days);
  const typing = S.settings?.options?.typing_wpm;
  // Kept unless counted at another typing speed than the one set now.
  if (kept && (typing === undefined || kept.typing_wpm === undefined || kept.typing_wpm === typing)) return kept;
  if (kept) S.insights.delete(days);
  const pending = S.insights.pending;
  const waiting = pending.get(days);
  if (waiting && (waiting.typing === undefined || waiting.typing === typing)) return waiting.promise;
  const request = { typing, promise: null };
  const current = () => pending.get(days) === request &&
    (request.typing === undefined || S.settings?.options?.typing_wpm === request.typing);
  S.insightErrors.delete(days);
  request.promise = (async () => {
    try {
      const url = `/api/insights?days=${days}`;
      let { insights } = await getJson(url);
      if (!current()) return;
      const matches = () => insights?.typing_wpm === undefined || S.settings?.options?.typing_wpm === undefined ||
        insights.typing_wpm === S.settings.options.typing_wpm;
      if (!matches() && request.typing !== undefined) {
        // A different window may have changed the speed. Confirm just that setting.
        const previous = request.typing;
        const { settings } = await getJson("/api/settings");
        if (!current()) return;
        const speed = settings?.options?.typing_wpm;
        // Another range may already have confirmed a new speed during this check.
        if (request.typing === previous && speed !== undefined && speed !== previous) {
          S.settings.options.typing_wpm = speed;
          S.insights.changeSpeed(speed);
        }
      }
      if (!matches()) {
        // Settings may have arrived during the first read. Recount at most once.
        request.typing = S.settings.options.typing_wpm;
        ({ insights } = await getJson(url));
        if (!current()) return;
        if (!matches()) throw new Error("The figures don’t match your current typing speed.");
      }
      // A partial response should offer a retry in Insights without interrupting Home.
      if (!insights) {
        S.insightErrors.set(days, "No figures were returned.");
        return;
      }
      S.insights.set(days, insights);
      return insights;
    } catch (error) {
      if (!current()) return;
      S.insightErrors.set(days, error.message);
      throw error;
    } finally {
      // An obsolete completion must leave a newer request for this range alone.
      if (pending.get(days) === request) pending.delete(days);
    }
  })();
  pending.set(days, request);
  return request.promise;
}

let recentAsked = 0;
async function loadRecent() {
  const asked = ++recentAsked;
  const response = await getJson("/api/history?mode=dictation&limit=8");
  if (asked === recentAsked) S.recent = (response.items || []).filter(canPin);
}

function refreshRecent(item) {
  if (item.mode !== "dictation" && !S.recent?.some((one) => one.id === item.id)) return;
  recentAsked++;
  if (S.recent) S.recent = S.recent.map((one) => one.id === item.id ? item : one).filter(canPin);
}

// Quick filters use the same server-side query language as typed searches, across all pages.
// Explicit local dates keep a request's meaning fixed; an older cursor is reset after midnight.
function historySearch(list = S.hist, today = isoDay(new Date())) {
  const parts = [list.query];
  const period = list.period || "all";
  if (period === "today") parts.push(`after:${shiftDay(today, -1)} before:${shiftDay(today, 1)}`);
  else if (period === "yesterday") parts.push(`after:${shiftDay(today, -2)} before:${today}`);
  else if (period === "week") parts.push(`after:${shiftDay(today, -7)} before:${shiftDay(today, 1)}`);
  // Quotes in an app's name are spacing, never another search qualifier.
  const place = String(list.place || "").replace(/"/g, " ").replace(/\s+/g, " ").trim();
  if (place) parts.push(`in:"${place}"`);
  return parts.filter(Boolean).join(" ");
}

function historyQuery(extra = {}) {
  const query = new URLSearchParams({ limit: notesOnly() ? "100" : "40", ...extra });
  const search = historySearch();
  if (search) query.set("query", search);
  if (S.hist.filter.startsWith("folder:")) query.set("folder", S.hist.filter.slice(7));
  if (["dictation", "note", "meeting"].includes(S.hist.filter)) query.set("mode", S.hist.filter);
  if (S.hist.filter === "failed") query.set("recovery", "all");
  if (S.hist.filter.startsWith("recovery:")) query.set("recovery", S.hist.filter.slice(9));
  if (S.hist.filter === "failed:dictation") {
    query.set("mode", "dictation");
    query.set("status", "failed");
  } else if (S.hist.filter.startsWith("status:")) query.set("status", S.hist.filter.slice(7));
  else if (!notesOnly()) query.set("discarded", "no"); // counted, and listed under their own filter (discard.js)
  return query;
}

// Every list keeps the latest request only. A slower response may belong to an earlier
// search, filter or page of results, even while the same list is still open.
const historyRequests = new WeakMap();

async function loadHistory({ append = false } = {}) {
  const list = S.hist;
  const asked = list.query;
  const filter = list.filter;
  const criteria = historyQuery().toString();
  // A typed search can change before its debounce fires. Its older-page button must
  // start a fresh search, instead of joining unrelated rows to the old results.
  if (append && (list.shownFor !== asked || list.loadedFilter !== filter || list.loadedCriteria !== criteria)) append = false;
  const before = list.items.slice();
  const revision = savedContentRevision;
  const request = {};
  historyRequests.set(list, request);
  list.loading = true;
  const current = () => {
    if (historyRequests.get(list) !== request) return false;
    if (S.hist !== list || list.query !== asked || list.filter !== filter || historyQuery().toString() !== criteria
      || revision !== savedContentRevision || before.length !== list.items.length
      || before.some((item, index) => item !== list.items[index])) {
      list.stale = true;
      return false;
    }
    return true;
  };
  // The last item's id and date: the next page starts after it, by date, even once it's deleted.
  const query = historyQuery(append && list.next ? { before_id: String(list.next), ...(list.nextAt ? { before_at: list.nextAt } : {}) } : {});
  try {
    const response = await getJson(`/api/history?${query}`);
    if (!current()) return;
    const items = response.items || [];
    list.items = append ? [...list.items, ...items.filter((item) => !list.items.some((old) => old.id === item.id))] : items;
    list.shownFor = asked;
    list.loadedFilter = filter;
    list.loadedCriteria = criteria;
    if (!append) Object.assign(list, { total: response.total ?? null, gone: response.discarded || 0, held: response.held || null, day: response.day || null, forms: Boolean(response.forms) });
    list.hasMore = Boolean(response.has_more);
    list.next = response.next_before_id;
    list.nextAt = response.next_before_at || "";
    list.recoveryCounts = response.recovery_counts || null;
    list.error = "";
    list.appendError = "";
    list.stale = false;
  } catch (error) {
    if (!current()) return;
    if (append && !list.error) {
      // Already loaded rows stay usable. Retry uses the same cursor, without losing them.
      list.appendError = error.message;
    } else {
      list.error = error.message;
      list.appendError = "";
      list.stale = true;
      // Keep the selected ID for a successful retry, but no stale text or actions while
      // the service cannot verify it. The selection is reconciled only on success.
      list.items = [];
    }
    list.loaded = true;
    return;
  } finally {
    if (historyRequests.get(list) === request) list.loading = false;
  }
  list.loaded = true;
  if (!append) {
    // Items chosen for a move that the filter or search now hides are no longer chosen.
    const shown = new Set(list.items.map((item) => item.id));
    for (const id of [...S.multi]) if (!shown.has(id)) S.multi.delete(id);
    if (S.newFolder?.ids.some((id) => !shown.has(id))) S.newFolder = null;
    if (S.multi.size === 1) S.sel = [...S.multi][0];
    if (S.multi.size <= 1) S.multi.clear();
  }
  if (!inSight().some((item) => item.id === S.sel)) {
    S.sel = inSight()[0]?.id ?? null;
    leaveEditing();
  }
  showFound(list.items.find((item) => item.id === S.sel));
  return { appended: append };
}

async function retryHistory() {
  const list = S.hist;
  if (list.loading) return;
  const append = Boolean(list.appendError && !list.error);
  const pending = loadHistory({ append });
  if (onList()) updateHistory();
  await pending;
  if (S.hist === list && onList()) {
    updateHistory();
    if (!list.error && !list.appendError) focusRow();
  }
}

async function loadFolders() {
  try {
    const response = await getJson("/api/folders");
    S.folders = response.folders || [];
  } catch {
    /* as they were: not read isn't gone, and a question asked in one stays in it */
  }
  // A folder chosen as History's filter and deleted since (elsewhere): show everything.
  const { history } = S.lists;
  if (history.filter.startsWith("folder:") && history.filter !== "folder:none" && !S.folders.some((f) => `folder:${f.id}` === history.filter)) {
    Object.assign(history, { filter: "all", stale: true });
  }
}

let liveRequest = null;
function loadLive() {
  // The general refresh and live timer share one request: a slow response cannot overlap a
  // newer one and put an earlier draft back on screen.
  if (!liveRequest) {
    liveRequest = getJson("/api/live")
      .then((live) => { S.live = live; })
      .catch(() => { S.live = null; })
      .finally(() => { liveRequest = null; });
  }
  return liveRequest;
}

async function loadMeetings({ append = false } = {}) {
  const after = append ? S.olderMeetings : null;
  let response;
  try {
    response = await getJson(`/api/history?${new URLSearchParams({ mode: "meeting", limit: "30", ...(after || {}) })}`);
  } catch (error) {
    if (!append) S.mtgError = error.message; // not the same as having none
    throw error;
  }
  S.mtgError = "";
  S.meetings = [...(after ? S.meetings || [] : []), ...(response.items || [])];
  S.olderMeetings = response.has_more && response.next_before_id
    ? { before_id: String(response.next_before_id), ...(response.next_before_at ? { before_at: response.next_before_at } : {}) }
    : null;
}

// Who writes notes and answers. Nobody (null) is looked for again each time: Ollama may have been
// started since.
async function loadNotesModel({ fresh = false } = {}) {
  if (S.notesModel && !fresh) return;
  try {
    const response = await getJson("/api/notes-model");
    S.notesModel = response.model || null;
    S.templates = response.templates || [];
  } catch {
    S.notesModel = undefined; // not known, which isn't nobody (nobodyAnswers)
  }
  // Nobody can write: whether a model is on its way, asked for before this page was opened.
  if (!S.notesModel && !S.notesHere) await loadNotesHere();
}

async function refreshWritten(ids) {
  // Notes and privacy can change without adding a History row. Retire earlier counts
  // before fetching the changed items, even when one of those reads fails.
  if (ids.length) S.insights.clear();
  for (const id of ids) {
    try {
      const { item } = await getJson(`/api/transcripts/${id}`);
      replaceItem(item);
    } catch {
      /* it was deleted meanwhile */
    }
  }
  if (S.page === "insights" && ids.length) {
    await loadInsights(S.insightDays).catch(() => {});
    if (S.page === "insights") updatePage();
  }
  if (S.page === "home" && ids.length) await loadRecall(); // its decisions and action items
  if (S.page === "todos" && ids.length) await loadTodos().catch(() => {}); // the list stays as it was
  if (["history", "notes", "meetings", "meeting", "home", "todos"].includes(S.page)) {
    updatePage();
    renderHeader();
  }
}
