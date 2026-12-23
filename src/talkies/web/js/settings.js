"use strict";

/* Settings */

function settingsPage() {
  const settings = S.settings || {};
  const service = S.service || {};
  const byStatus = S.stats?.by_status || {};
  const row = (label, value, tone = "", detail = "") =>
    `<div class="fr"><span><b>${esc(label)}</b>${detail ? `<span class="s">${esc(detail)}</span>` : ""}</span><span class="v ${tone}">${value}</span></div>`;
  const model = settings.model === "auto" && service.model ? `${service.model}, chosen automatically` : settings.model || service.model || "–";
  const loaded = service.model_loaded ? `Loaded${service.backend ? ` on ${service.backend}` : ""}` : "Loads when you first dictate";
  const groups = [
    // An older service has no pickers: the model as text, as before.
    ["Transcription", S.speech ? speechRows(S.speech, service, loaded) : [row("Speech model", esc(modelName(model)), "", loaded)]],
  ];
  const switches = settings.switches || {};
  const options = settings.options || {};
  const cleanupGroup = cleanupSettings(settings);
  if (cleanupGroup) groups.push(cleanupGroup);
  const shadowing = shadowGroup(settings);
  if (shadowing) groups.push(shadowing);
  // With a cleanup level, its switches are under Cleanup (shown when it is Custom).
  const underCleanup = new Set(cleanupGroup ? settings.cleanup_switches || [] : []);
  const landing = landingRows(switches, options);
  if (landing.length) groups.push(["Where your words go", landing]);
  const dictating = [...switchRows(switches, "dictate", { skip: underCleanup }), ...optionRows(options, ["dictation_text", "other_sound", "max_dictation_minutes", "typing_wpm"], settings.choices)];
  if (dictating.length) groups.push(["While you dictate", dictating]);
  const styling = styleGroup(settings);
  if (styling) groups.push(styling);
  const rewrites = rewriteGroup(settings);
  if (rewrites) groups.push(rewrites);
  const transforms = transformsGroup(settings);
  if (transforms) groups.push(transforms);
  const editing = editGroup(settings);
  if (editing) groups.push(editing);
  const binding = S.hotkey?.binding || service.hold_key || (mac() ? "Fn" : "Control_R");
  groups.push([
    "Keys",
    [
      `<div class="fr"><span><b>Dictate</b><span class="s">${
        mac() ? `Hold to dictate; ${esc(describeBinding(binding.split("+")[0]))} + Space for hands-free` : "Hold to dictate; press twice for hands-free"
      }</span></span><span class="keys">${caps(binding)}</span></div>`,
      `<div class="fr"><span><b>Every shortcut</b><span class="s">Change the talk key, or see the others</span></span><button type="button" class="link" data-page-link="shortcuts">Shortcuts</button></div>`,
    ],
  ]);
  const keys = groups[groups.length - 1][1];
  keys.push(...switchRows(switches, "keys"), ...optionRows(options, mac() ? ["correct_key", "note_key", "talk_button"] : ["correct_key", "talk_button"]));
  const reading = readAloudGroup(options);
  if (reading) groups.push(reading);
  // Each kind of audio that is kept says for how long, under its own switch.
  const recordings = switchRows(switches, "recordings").flatMap((row) => {
    const kind = row.match(/data-key="keep_(dictation|note|meeting)_audio"/)?.[1];
    return kind && switches[`keep_${kind}_audio`] ? [row, ...optionRows(options, [`${kind}_audio_retention_days`])] : [row];
  });
  if (recordings.length) groups.push(["Recordings", [...keepRow(), ...recordings], `${keepNote(settings.retention)} Discard or delete a failed recording when you no longer need it.`]);
  // Labelling the speakers during the call is part of telling them apart: shown with it.
  const meetings = [...meetingModelRows(S.speech, service), ...optionRows(options, ["meeting_detection"]), ...calendarDetectionNote(settings, options), ...optionRows(options, ["always_record"]), ...recentCallRows(settings), ...switchRows(switches, "meetings", { skip: switches.separate_speakers ? null : new Set(["live_speakers"]) })];
  if (switches.separate_speakers) {
    const at = meetings.findIndex((row) => row.includes('data-key="separate_speakers"'));
    meetings.splice(at + 1, 0, ...optionRows(options, ["speaker_separation"]));
  }
  if (meetings.length) groups.push(["Meetings", meetings]);
  const notes = notesGroup(settings);
  if (notes) groups.push(notes);
  const tpls = templateGroup();
  if (tpls) groups.push(tpls);
  groups.push(folderGroup());
  groups.push(destinationGroup());
  const calendar = calendarGroup(settings);
  if (calendar) groups.push(calendar);
  const privacy = privacyGroup(switches);
  if (privacy) groups.push(privacy);
  groups.push([
    "Setup",
    [
      `<div class="fr"><span><b>Go through setup again</b><span class="s">The speech model, ${mac() ? "permissions" : "what your desktop allows"}, microphone, talk key and what to keep. Nothing changes until you change it.</span></span><button type="button" class="btn" data-action="setup-open">Open</button></div>`,
    ],
  ]);
  groups.push([
    "Pill",
    [
      `<div class="fr"><span><b>Position</b><span class="s">Drag the pill to move it. Reset, or double-click the pill, puts it back in its own place.</span></span><button type="button" class="btn" data-action="pill-reset">Reset</button></div>`,
    ],
  ]);
  const background = settings.background || "rich";
  groups.push([
    "Window",
    [
      `<div class="fr"><span><b>Background</b><span class="s">The colour behind the sidebar and pages. Reduce Transparency turns it off.</span></span><select class="pop" data-input="background" aria-label="Background">${BACKGROUNDS.map(
        ([value, name]) => `<option value="${value}"${background === value ? " selected" : ""}>${name}</option>`,
      ).join("")}</select></div>`,
    ],
  ]);
  const people = peopleGroup();
  if (people) groups.push(people);
  // Then how it records (from the next recording) and how the speech model runs (reloaded
  // between recordings), each only where this computer has a choice (settings.choices).
  const advanced = [
    ...switchRows(switches, "advanced"),
    ...optionRows(options, ["clipboard_restore_delay_ms", "model_idle_timeout_seconds", "recorder", "sample_rate", "channels", "device", "compute_type", "cpu_threads", "beam_size"], settings.choices),
    ...switchRows(switches, "speech"),
    ...optionRows(options, ["initial_prompt"]),
  ];
  if (advanced.length) groups.push(["Advanced", advanced, "Recording settings apply from the next recording, and speech model settings reload the model between recordings, never during one."]);
  if (service.permissions) {
    groups.push([
      "Permissions",
      Object.entries(service.permissions).map(([key, granted]) =>
        row(PERMISSION_LABELS[key]?.[0] || key, granted ? "Allowed" : "Needed", granted ? "ok" : "warn", PERMISSION_LABELS[key]?.[1] || ""),
      ),
    ]);
  }
  if (S.update || "check_for_updates" in switches) groups.push(updatesGroup(switches));
  groups.push(moveGroup());
  groups.push([
    "History",
    [
      row("Transcripts", fmt(S.count || 0)),
      ...Object.entries(byStatus)
        .sort((a, b) => b[1] - a[1])
        .map(([status, n]) => row(STATUS_LABELS[status] || status, fmt(n))),
    ],
  ]);
  return `<div class="form">
    ${groups.map(([title, rows, note]) => `<div class="sh" data-region="group ${title}"><h2>${title}</h2></div><div class="grp">${rows.join("")}</div>${note ? `<p class="note">${note}</p>` : ""}`).join("")}
    <p class="note">${privacyNote(settings)} Changes here apply at once, or at the next recording where ${pageLabel("settings")} says so: a recording under way keeps the recorder, sample rate and speech model it started with.</p></div>`;
}

// A link to one group (data-group beside data-page-link) opens Settings there, not at the top.
function showGroup() {
  if (S.group) region(`group ${S.group}`)?.scrollIntoView?.({ block: "start" });
}
