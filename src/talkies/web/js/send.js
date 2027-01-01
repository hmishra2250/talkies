"use strict";

/* Send to other tools: a webhook (Zapier, Make, n8n), Slack or Notion, set up in Settings.
   Nothing goes until the user presses Send, after seeing exactly what will go; or by itself
   after a write-up, for a destination they set to. Private meetings never go. */

async function loadDestinations() {
  try {
    const response = await getJson("/api/destinations");
    S.destinations = response.destinations || [];
  } catch {
    S.destinations = []; /* an older service */
  }
}

const SEND_PARTS = [["notes", "Notes"], ["transcript", "Transcript"]];

function sendRecords(item) {
  const sends = item.metadata?.sends || {};
  return Object.entries(sends)
    .map(([id, record]) => {
      const dest = S.destinations.find((d) => d.id === id);
      const name = esc(dest?.name || record.name || "a destination");
      const when = esc(timeLabel(record.at));
      if (record.ok) return `<p class="why">${record.auto ? "Sent by itself" : "Sent"} to <b>${name}</b> at ${when}.</p>`;
      const retry = dest ? ` <button type="button" class="link" data-action="send-retry" data-dest="${esc(id)}" data-parts="${esc((record.parts || []).join(","))}">Try again</button>` : "";
      return `<p class="why err">Couldn’t send to <b>${name}</b> at ${when}: ${esc(record.error || "it failed")}.${retry}</p>`;
    })
    .join("");
}

// Private or discarded, and on a page published for others all the same (collections.py).
const pagesSaid = (pages) => (pages ? ` ${pages.said}` : "");

function pagesShown(item) {
  const pages = item.pages;
  return pages ? `<p class="why">${esc(pages.said)}${pages.do ? ` ${esc(pages.do)}` : ""} ${helpLink("more-collection", "About such pages")}</p>` : "";
}

function sendRow(item) {
  return sendButton(item) + sendShown(item);
}

function sendButton(item) {
  // Private stops what hasn't gone; a copy already sent stays where it was sent.
  // Any attempt, not only the latest success: a failed retry may follow a copy that arrived.
  const sentBefore = Object.keys(item.metadata?.sends || {}).length > 0;
  const kept = item.metadata?.private ? `<p class="why">Private: Talkies doesn’t send it anywhere.${sentBefore ? " Anything sent before stays where it was sent: Talkies can’t take it back." : ""}</p>` : "";
  const button = canShare(item) ? `<div class="acts send-row"><button type="button" class="btn" data-action="share-open">${svg("share")}Share…<kbd aria-hidden="true">S</kbd></button></div>` : "";
  return button + kept;
}

/* The IDs a meeting has in the user's CRM, which a webhook gets with it (crm.py). Talkies looks
   nothing up: they are typed here, or given by ``talkies crm``. S.crm: the form while it is open,
   { id, ids, busy, error }. */
const CRM_FIELDS = [["deal_id", "Deal"], ["contact_id", "Contact"], ["company_id", "Company"]];
const crmOf = (item) => item?.metadata?.crm || {};
const canCrm = (item) => item?.mode === "meeting" && item.status === "saved" && !item.metadata?.private;

function crmShown(item) {
  if (item.mode !== "meeting") return "";
  if (S.crm?.id === item.id && canCrm(item)) return crmForm();
  const has = CRM_FIELDS.filter(([key]) => crmOf(item)[key]).map(([key, name]) => `${name.toLowerCase()} <b>${esc(crmOf(item)[key])}</b>`);
  const button = (action, label) => `<button type="button" class="link" data-action="${action}" data-focus="${action}">${label}</button>`;
  if (has.length) return `<p class="why">In your CRM: ${has.join(", ")}. ${canCrm(item) ? `${button("crm-open", "Change")} ${button("crm-remove", "Remove")}` : ""}</p>`;
  // Only a webhook takes them.
  const to = S.send?.id === item.id && (S.destinations.find((one) => one.id === S.send.destination) || S.destinations[0]);
  return to?.kind === "webhook" && canCrm(item) ? `<p class="why">${button("crm-open", "Add its CRM IDs")}, and they go with it.</p>` : "";
}

function crmForm() {
  const { ids, busy, error } = S.crm;
  const fields = CRM_FIELDS.map(([key, name]) => `<label>${name} ID<input class="field" name="${key}" data-input="crm-id" data-key="${key}" data-focus="crm-${key}" maxlength="200" value="${esc(ids[key] || "")}" autocomplete="off" autocapitalize="off" spellcheck="false"></label>`).join("");
  return `<form class="side-note crm" data-form="crm"><div class="crm-ids">${fields}</div>
    ${error ? `<p class="why err" role="alert">${esc(error)}</p>` : ""}<p class="note">As your CRM has them. A webhook gets them with the meeting. Nothing is sent now.</p>
    <div class="acts"><button type="submit" class="btn pri"${busy ? " disabled" : ""}>Save</button><button type="button" class="btn" data-action="crm-close">Cancel</button></div></form>`;
}

function openCrm(item) {
  if (!canCrm(item)) return;
  S.crm = { id: item.id, ids: { ...crmOf(item) }, busy: false, error: "" };
  updateHistory();
  nodes.page.querySelector('[data-focus="crm-deal_id"]')?.focus();
}

function closeCrm() {
  S.crm = null;
  updateHistory();
  nodes.page.querySelector('[data-focus="crm-open"]')?.focus();
}

async function putCrm(id, crm) {
  const { item } = await sendJson(`/api/transcripts/${id}/crm`, "POST", { crm });
  replaceItem(item);
  if (S.send?.id === id) await sendPreview(); // they are part of what would go
  else if (showsItem()) updateHistory();
  return "";
}

async function saveCrm(id, typed) {
  const was = crmOf(knownItem(id));
  const now = Object.fromEntries(Object.entries(typed).map(([key, value]) => [key, String(value).trim()]).filter(([, value]) => value));
  const form = S.crm?.id === id ? S.crm : null;
  if (form?.busy) return;
  if (JSON.stringify(CRM_FIELDS.map(([key]) => was[key] || "")) === JSON.stringify(CRM_FIELDS.map(([key]) => now[key] || ""))) {
    if (form) closeCrm();
    return;
  }
  if (form) form.busy = true;
  try {
    await putCrm(id, now);
    if (form && S.crm === form) S.crm = null;
    did({ item: id, said: Object.keys(now).length ? "Saved its CRM IDs" : "Removed its CRM IDs", undone: "Its CRM IDs are as they were", back: () => putCrm(id, was), again: () => putCrm(id, now) });
  } catch (error) {
    if (form) Object.assign(form, { busy: false, error: error.message });
    else showToast(error.message, "error");
  }
  if (!showsItem()) return;
  updateHistory();
  if (form && !S.crm) nodes.page.querySelector('[data-focus="crm-open"]')?.focus(); // and not on Remove
}

// What was sent, or couldn't be, and what is about to go.
function sendShown(item) {
  return `${pagesShown(item)}${sendRecords(item)}${crmShown(item)}${S.send?.id === item.id && !item.metadata?.private ? sendPanel(item) : ""}`;
}

function sendPanel(item) {
  const x = S.send;
  const dest = S.destinations.find((d) => d.id === x.destination) || S.destinations[0];
  const options = S.destinations.map((d) => `<option value="${esc(d.id)}"${d.id === dest?.id ? " selected" : ""}>${esc(d.name)} (${esc(d.kind_label)})</option>`).join("");
  // From Share: what goes was chosen there, and is as it was shown.
  const parts = x.paper ? "" : SEND_PARTS.map(([key, label]) => `<button type="button" class="chip" data-action="send-part" data-part="${key}" aria-pressed="${x.parts.includes(key)}">${label}</button>`).join("");
  let shown = '<p class="note">Choose what to send.</p>';
  if (x.loading) shown = '<p class="note">Putting it together…</p>';
  else if (x.problem) shown = `<p class="note">${esc(x.problem)}</p>`;
  else if (x.preview) {
    const p = x.preview;
    const headers = Object.entries(p.headers || {}).map(([k, v]) => `${k}: ${v}`).join("\n");
    const later = (p.follow_on || []).map((r) => `<pre>${esc(`${r.method} ${r.address}\n${headers}\n\n${r.body}`)}</pre>`).join("");
    shown = `<details class="preview" open><summary>Exactly what will be sent</summary><pre>${esc(`${p.method} ${p.address}\n${headers}\n\n${p.body}`)}</pre>${p.more ? `<p class="note">${esc(p.more)}</p>` : ""}${later}</details>`;
  }
  const error = x.error ? `<p class="why err" role="alert">Couldn’t send: ${esc(x.error)}</p>` : "";
  const ready = x.preview && !x.loading && !x.busy;
  return `<div class="side-note send"><div class="acts"><span class="note">Send${x.paper ? " what Share showed" : ""}</span>${parts && `<span class="acts">${parts}</span>`}<span class="note">to</span><select class="field sel" data-input="send-dest" aria-label="Send to">${options}</select></div>
    ${shown}${error}
    <p class="note">Once sent, Talkies can’t take it back. Making it private or deleting it stops only what hasn’t gone yet.</p>
    <div class="acts"><button type="button" class="btn pri" data-action="send-go"${ready ? "" : " disabled"}>${x.busy ? "Sending…" : x.error ? "Try again" : `Send to ${esc(dest?.name || "")}`}</button><button type="button" class="btn" data-action="send-close">Cancel</button></div></div>`;
}

async function sendPreview() {
  const x = S.send;
  if (!x) return;
  x.preview = null;
  x.problem = "";
  x.error = "";
  if (!x.parts.length) {
    updateHistory();
    return;
  }
  x.loading = true;
  updateHistory();
  const asked = JSON.stringify([x.destination, x.parts]);
  try {
    const response = await sendJson(`/api/transcripts/${x.id}/send`, "POST", { destination: x.destination, parts: x.parts, preview: true, ...(x.paper ? { paper: x.paper } : {}) });
    if (S.send === x && asked === JSON.stringify([x.destination, x.parts])) x.preview = response.preview;
  } catch (error) {
    if (S.send === x) x.problem = error.message;
  }
  if (S.send === x) x.loading = false;
  if (showsItem()) updateHistory();
}

async function sendNow(id) {
  const x = S.send?.id === id ? S.send : null;
  if (!x?.preview) return;
  x.busy = true;
  x.error = "";
  updateHistory();
  try {
    // The preview's fingerprint: what was shown is what goes, or nothing does.
    const response = await sendJson(`/api/transcripts/${id}/send`, "POST", { destination: x.destination, parts: x.parts, fingerprint: x.preview.fingerprint, ...(x.paper ? { paper: x.paper } : {}) });
    if (response.item) replaceItem(response.item);
    if (S.send === x) S.send = null;
    cannot("What was sent can’t be taken back");
    showToast(response.message || "Sent");
  } catch (error) {
    x.busy = false;
    if (error.body?.changed) {
      await sendPreview();
      x.problem = "";
      x.error = "";
      showToast(error.message, "error");
    } else x.error = error.message;
    // The pane says how it went: read the item again for the failure it kept.
    try {
      replaceItem((await getJson(`/api/transcripts/${id}`)).item);
    } catch {
      /* deleted meanwhile */
    }
  }
  if (showsItem()) updateHistory();
}

function openSend(item, destination = "", parts = null, paper = null) {
  const hasNotes = Boolean(item.metadata?.summary || item.metadata?.notes);
  const known = S.destinations.some((d) => d.id === destination);
  S.send = { id: item.id, destination: known ? destination : S.destinations[0]?.id || "", parts: parts?.length ? parts : hasNotes ? ["notes"] : ["transcript"], paper, preview: null, loading: false, busy: false, error: "", problem: "" };
  sendPreview();
}

/* Settings: the destinations, each with what it sends by itself after a write-up. */
const DEST_KINDS = [
  ["webhook", "Webhook (Zapier, Make, n8n)"],
  ["slack", "Slack"],
  ["notion", "Notion"],
];
const DEST_AUTO = [
  ["", "Only when you press Send"],
  ["notes", "The notes, after a write-up you ask for"],
  ["notes,transcript", "Notes and transcript, after a write-up you ask for"],
];
const DEST_HELP = {
  webhook: "Talkies posts JSON to this address: the title, date, length and folder, with the notes and transcript you choose. Zapier’s Catch Hook, Make’s custom webhook and n8n’s Webhook node take it.",
  slack: "In Slack, add an incoming webhook for the channel (Apps, Incoming WebHooks), and paste its address here. Talkies posts one message.",
  notion: "Make an internal integration at notion.so/my-integrations, connect it to the page (its ••• menu, Connections), and paste the integration’s key and the page’s link. Talkies adds a page under it. For a database with several data sources, choose A data source and paste that source’s id.",
};

function destinationGroup() {
  const d = S.dest;
  const rows = S.destinations
    .filter((dest) => dest.id !== d.editing)
    .map((dest) => {
      if (d.removing === dest.id) {
        const what = dest.kind === "notion" ? "key" : "address";
        return `<div class="fr" role="alertdialog" aria-label="Remove ${esc(dest.name)}"><span><b>Remove ${esc(dest.name)}?</b><span class="s">Its ${what} is deleted at once, and this can’t be undone. What was sent there stays there</span></span><span class="acts" style="margin:0"><button type="button" class="btn del" data-action="dest-remove" data-id="${esc(dest.id)}">Remove</button><button type="button" class="btn" data-action="dest-keep">Cancel</button></span></div>`;
      }
      const auto = dest.auto_send ? dest.auto_parts.join(",") : "";
      const select = `<select class="pop" data-input="dest-auto" data-id="${esc(dest.id)}" aria-label="When ${esc(dest.name)} gets meetings">${DEST_AUTO.map(([value, label]) => `<option value="${value}"${value === auto ? " selected" : ""}>${label}</option>`).join("")}</select>`;
      return `<div class="fr" data-row="destination-${esc(dest.id)}"><span><b>${esc(dest.name)} <span class="tag">${esc(dest.kind_label)}</span></b><span class="s">Sends to ${esc(dest.where)}</span></span><span class="acts" style="margin:0">${select}<button type="button" class="btn" data-action="dest-edit" data-id="${esc(dest.id)}">Edit</button><button type="button" class="icon-btn" data-action="dest-delete" data-id="${esc(dest.id)}" aria-label="Remove ${esc(dest.name)}" title="Remove">${svg("x")}</button></span></div>`;
    });
  if (d.open || d.editing) {
    const err = (key) => (d.fields?.[key] ? `<span class="s err">${esc(d.fields[key])}</span>` : "");
    const kept = d.editing ? "Saved. Paste a new one to change it" : "";
    const kind = d.editing
      ? ""
      : `<label>Send to${err("kind")}<select class="pop" name="kind" data-input="dest-kind" aria-label="Kind">${DEST_KINDS.map(([value, label]) => `<option value="${value}"${value === d.kind ? " selected" : ""}>${label}</option>`).join("")}</select></label>`;
    const fields = d.kind === "notion"
      ? `<label>Integration key${err("token")}<input class="field" type="password" name="token" data-input="dest-token" maxlength="300" value="${esc(d.token)}" placeholder="${esc(kept || "ntn_…")}" autocomplete="off" spellcheck="false"></label>
        <label>Add pages under${err("parent")}<select class="pop" name="parent_kind" data-input="dest-parent-kind" aria-label="Add pages under"><option value="page"${d.parent_kind !== "database" ? " selected" : ""}>A page</option><option value="database"${d.parent_kind === "database" ? " selected" : ""}>A database</option><option value="data_source"${d.parent_kind === "data_source" ? " selected" : ""}>A data source of a database</option></select></label>
        <label>Its link or id<input class="field" name="parent_id" data-input="dest-parent-id" maxlength="400" value="${esc(d.parent_id)}" placeholder="${esc(kept ? "Saved. Paste another to change it" : "https://www.notion.so/…")}" autocomplete="off" spellcheck="false"></label>
        ${d.parent_kind !== "page" ? `<label>The database’s title column<input class="field" name="title_property" data-input="dest-title-property" maxlength="100" value="${esc(d.title_property)}" placeholder="Name" autocomplete="off" spellcheck="false"></label>` : ""}`
      : `<label>Address${err("url")}<input class="field" type="password" name="url" data-input="dest-url" maxlength="2000" value="${esc(d.url)}" placeholder="${esc(kept || (d.kind === "slack" ? "https://hooks.slack.com/services/…" : "https://hooks.zapier.com/…"))}" autocomplete="off" spellcheck="false"></label>`;
    rows.push(`<form class="addform stack" data-row="destination-new" data-form="dest">${kind}
      <label>Name${err("name")}<input class="field" name="name" data-input="dest-name" maxlength="40" required value="${esc(d.name)}" placeholder="${d.kind === "slack" ? "Team channel" : d.kind === "notion" ? "Meeting notes" : "Zapier"}" autocomplete="off" spellcheck="true"></label>
      ${fields}
      <p class="note">${esc(DEST_HELP[d.kind])}</p>
      ${d.error && !Object.keys(d.fields || {}).length ? `<p class="form-state err" role="status">${esc(d.error)}</p>` : ""}
      <span class="acts" style="margin:0"><button type="submit" class="btn pri">${d.editing ? "Save" : "Add"}</button><button type="button" class="btn" data-action="dest-cancel">Cancel</button></span>
    </form>`);
  } else {
    rows.push(`<div class="fr" data-row="destination-new"><span><b>${S.destinations.length ? "Another destination" : "No destinations yet"}</b><span class="s">A webhook for Zapier, Make or n8n, a Slack channel, or a Notion page</span></span><button type="button" class="btn" data-action="dest-new">Add destination</button></div>`);
  }
  return ["Send to other tools", rows, `Nothing is sent until you press Share on a meeting or voice note and choose one of these there, or choose here to send after a write-up you ask for. Notes that are written automatically are not sent. Private meetings are never sent. Addresses and keys are kept in <code>~/.config/talkies/destinations.json</code>, which only you can read.`, true];
}

function destDraft(dest) {
  return { open: !dest, editing: dest?.id || "", kind: dest?.kind || "webhook", name: dest?.name || "", url: "", token: "", parent_kind: dest?.parent_kind || "page", parent_id: "", title_property: dest?.title_property || "Name", error: "", fields: {} };
}

async function changeDestination(body, done) {
  try {
    const response = await sendJson("/api/destinations", "POST", body);
    S.destinations = response.destinations || S.destinations;
    if (body.action === "save") S.dest = { ...destDraft(null), open: false };
    cannot(SENDING);
    showToast(done(response.destination));
  } catch (error) {
    if (body.action === "save") {
      S.dest.error = error.message;
      S.dest.fields = error.body?.fields || {};
    } else showToast(error.message, "error");
  }
  updatePage();
}
