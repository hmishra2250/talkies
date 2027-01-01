"use strict";

/* ---------- events ---------- */

async function onClick(event) {
  const link = event.target.closest("[data-page-link]");
  if (link) {
    S.set.land = link.dataset.setting || link.dataset.group || "";
    go(link.dataset.pageLink);
    return;
  }
  const target = event.target.closest("[data-action]");
  if (!target) return;
  const action = target.dataset.action;
  if (action.startsWith("meeting-analysis-")) return void await meetingAnalysisAction(action.slice("meeting-analysis-".length));
  if (action === "keys") return void talkiesCommand("keys");
  if (action.startsWith("move-")) {
    await moveAction(action, target);
    return;
  }
  if (action.startsWith("inbox-")) {
    await inboxAction(action, target);
    return;
  }
  if (action.startsWith("connect-")) {
    await connectAction(action, target);
    return;
  }
  if (PROOF_ACTIONS[action]) {
    await PROOF_ACTIONS[action](target);
    return;
  }
  if (SHAPE_ACTIONS[action]) {
    await shapeAction(action, target);
    return;
  }
  if (action.startsWith("set-")) {
    settingsAction(action, target);
    return;
  }
  const item = shownItem(); // beside History's list, or the meeting on its own page
  if (action === "meeting-review-open") {
    await openMeetingReview(item, (target.dataset.lines || "").split(",").filter(Boolean).map(Number));
    return;
  }
  if (listenAction(action, target) || (S.page === "meeting" && (await meetingAction(action, target, event)))) return;
  switch (action) {
    case "read-out":
      await readOut(item);
      break;
    case "look-over":
      if (item) await openLook(item.id, { copy: true });
      break;
    case "look-used":
      L.usedOpen = target.closest("details").open ? 0 : item?.id; // the browser folds it, as "thrown"
      break;
    case "look-copy":
      if (item) await copyItem(item, "looked");
      break;
    case "access-recheck":
      await refreshAccess({ report: true });
      break;
    case "reconnect":
      await refreshAll();
      break;
    case "trouble-seen": {
      let troubles;
      try {
        ({ troubles } = await sendJson("/api/troubles/seen", "POST", { short: target.dataset.short }));
      } catch (error) {
        showToast(error.message, "error"); // it stays, to be pressed again
        break;
      }
      S.service = { ...S.service, troubles };
      renderBanner();
      // The next one's OK, or, where there is none, the page's own link, or the button for the
      // sidebar where that is folded (focus() does nothing on what isn't shown).
      const next = nodes.banner.hidden ? nodes.nav.querySelector('[aria-current="page"]') : nodes.banner.querySelector("button");
      next?.focus();
      if (next && document.activeElement !== next) document.querySelector('[data-action="side"]')?.focus();
      break;
    }
    case "speech-retry":
      await loadSpeech();
      break;
    case "model-download":
      await downloadModel();
      break;
    case "meeting-model-download":
      await downloadModel({ for: "meetings" });
      await loadSpeech();
      break;
    case "meaning-ask":
      S.meaningAsked = !S.meaningAsked;
      updatePage();
      break;
    case "meaning-cancel":
      S.meaningAsked = false;
      if (S.settings?.switches?.search_by_meaning) await setOption(target, "search_by_meaning", false);
      updatePage();
      break;
    case "meaning-download":
      await downloadModel({ for: "meaning" });
      S.meaningAsked = false;
      await loadSettings();
      break;
    case "update":
      await updateStep(target.dataset.step);
      break;
    case "pill-reset":
      try {
        await sendJson("/api/pill/reset", "POST", {});
        showToast("The pill is back in its place");
      } catch (error) {
        showToast(error.message, "error");
      }
      break;
    case "side":
      showSide(!root.dataset.side);
      break;
    case "reading-back":
      goBack();
      break;
    case "todo-state":
      showTodos({ done: target.dataset.value === "done" });
      break;
    case "day-go":
      await openDay(target.dataset.first, S.day.days);
      break;
    case "day-span":
      await openDay("", Number(target.dataset.value));
      break;
    case "day-fold":
      flip(S.day.open, target.dataset.key);
      updateDay();
      break;
    case "day-add":
      flip(S.day.added, Number(target.dataset.id));
      updateDay();
      break;
    case "year-which":
      await turnYear(Number(target.dataset.value));
      break;
    case "year-look":
      S.year.look = target.dataset.value;
      updateYear();
      break;
    case "year-save":
      saveYear();
      break;
    case "day-copy":
      await copyDay();
      break;
    case "insight-range":
      await setRange(Number(target.dataset.value));
      break;
    case "write-up":
      await writeUp(target);
      break;
    case "private":
      await setPrivate(target);
      if (S.chat.key) await loadChat(); // who may answer its chat changed
      break;
    case "join-parts":
      await joinParts(Number(target.dataset.id), Number(target.dataset.first));
      break;
    case "sound-check-start":
      await startSoundCheck();
      break;
    case "sound-check-stop":
      stopSoundCheck();
      break;
    case "mtg-start":
      await openRecordConsent();
      break;
    case "lp-copy":
      await copyLive(target.dataset.minutes ? { minutes: Number(target.dataset.minutes) } : {});
      break;
    case "lp-copy-line":
      await copyLive({ start: Number(target.dataset.start), end: Number(target.dataset.end) });
      break;
    case "note-start":
      await noteCommand("start");
      break;
    case "note-stop":
      await noteCommand("stop");
      break;
    case "rec-pause":
      await pauseCommand("pause");
      break;
    case "rec-resume":
      await pauseCommand("resume");
      break;
    case "mtg-stop":
      // Save the last keystrokes before the meeting stops, not 600 ms after.
      await saveMeetingNotes();
      await meetingCommand("stop", {}, "Meeting saved");
      break;
    case "mtg-ask":
      await meetingCommand("ask", { assistant: S.askWith, preset: target.dataset.preset, ...meetingId(target) });
      break;
    case "chat-ask":
      await askChat({ preset: target.dataset.preset });
      break;
    case "chat-cancel":
      await chatCommand("cancel");
      break;
    case "chat-consent": {
      const asked = S.chat.pendingConsent;
      if (asked) await askChat({ ...asked, consent: S.chat.consentFor });
      break;
    }
    case "chat-consent-cancel":
      S.chat.pendingConsent = null;
      updateChat();
      break;
    case "chat-clear":
      S.chat.confirmClear = true;
      updateChat();
      break;
    case "chat-clear-no":
      S.chat.confirmClear = false;
      updateChat();
      break;
    case "chat-clear-yes":
      await clearChat();
      break;
    case "chat-copy":
      await copyChat(Number(target.dataset.index));
      break;
    case "mtg-older":
      await loadMeetings({ append: true }).catch((error) => showToast(error.message, "error"));
      updatePage();
      break;
    case "mtg-copy":
      await meetingCommand("copy", meetingId(target), "Transcript copied");
      break;
    case "ask-with":
      S.askWith = target.dataset.with;
      nodes.page.querySelectorAll('[data-action="ask-with"]').forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.with === S.askWith)));
      break;
    case "hist-day":
      await (notesOnly() ? lookFor : searchInHistory)(S.hist.day.typed);
      break;
    case "open-item":
      await openItem(Number(target.dataset.id));
      break;
    case "cite-open":
      await openCited(target.dataset.ref);
      break;
    case "play-at":
      if (item) await playFrom(item, Number(target.dataset.start));
      break;
    case "select":
      if ((event.metaKey || event.ctrlKey || event.shiftKey) && !narrow()) {
        selectMany(Number(target.dataset.id), event.shiftKey);
        break;
      }
      chooseRow(Number(target.dataset.id));
      break;
    case "help-open":
      await goHelp(target.dataset.id);
      break;
    case "help-ask":
      openQuestion(target.dataset.id);
      break;
    case "item-more":
      showMore(!S.more);
      break;
    case "hist-retry":
      await retryHistory();
      break;
    case "check-details":
      openCheck(item);
      break;
    case "save-as-snippet":
      saveAsSnippet(item);
      break;
    case "pin-toggle":
      if (canPin(item) && (!target.dataset.id || Number(target.dataset.id) === item.id)) await setPin(item.id, !isPinned(item.id));
      break;
    case "pin-remove":
      await setPin(Number(target.dataset.id), false);
      break;
    case "pin-copy":
      await copyPin(Number(target.dataset.id));
      break;
    case "pin-open":
      await openPin(Number(target.dataset.id));
      break;
    case "pin-expand":
      pinsExpanded = !pinsExpanded;
      paint("home-pins", homePins());
      region("home-pins")?.querySelector('[data-action="pin-expand"]')?.focus();
      break;
    case "hist-period":
      await setHistPeriod(target.dataset.value);
      break;
    case "hist-place-toggle":
      toggleHistPlace();
      break;
    case "hist-scope-clear":
      await resetHistScope();
      break;
    case "hist-kind":
      await setHistFilter(target.dataset.value);
      break;
    case "hist-all":
      await showEverything();
      break;
    case "hist-look":
      return lookFor(target.dataset.query);
    case "hist-more":
      {
        const list = S.hist;
        const shown = list.items.length;
        const byKey = document.activeElement === target;
        const loaded = await loadHistory({ append: true });
        if (S.hist !== list || !onList()) return;
        updateHistory();
        // By keyboard: on at the first of those that came, not after the last of them.
        const next = byKey && loaded && list.items[loaded.appended ? shown : 0];
        if (next) region("list").querySelector(`[data-action="select"][data-id="${next.id}"]`)?.focus({ preventScroll: true });
      }
      break;
    case "copy":
      if (item) await copyItem(item, shapeShown(item) ? `shape:${shapeShown(item)}` : "text");
      break;
    case "copy-notes":
      if (item) await copyItem(item, "notes");
      break;
    case "copy-shadow":
      if (item) await copyItem(item, "shadow");
      break;
    case "edit":
      startEditing(item);
      shaping.view = null; // what is corrected is what was said
      updateHistory();
      region("detail")?.querySelector("textarea")?.focus();
      break;
    case "edit-cancel":
      stopEditing(item);
      updateHistory();
      focusRow();
      break;
    case "edit-save":
      if (item) await saveEdit(item);
      break;
    case "learn-add": {
      const pair = S.learned?.pairs[Number(target.dataset.index)];
      if (pair && (await updateReplacement(pair.heard, pair.written, target.dataset.list))) {
        S.learned.pairs = S.learned.pairs.filter((p) => p !== pair);
      }
      updateHistory();
      break;
    }
    case "compare-open":
      if (!item) break;
      S.compare = { id: item.id, model: null, busy: false };
      updateHistory();
      if (!S.models) {
        try {
          S.models = await getJson("/api/models");
        } catch (error) {
          S.compare.error = error.message;
          S.models = { current: "", installed: [] };
        }
        updateHistory();
      }
      break;
    case "voices-again":
      if (item) {
        try {
          await sendJson(`/api/transcripts/${item.id}/voices`, "POST", { again: true });
          item.metadata = { ...(item.metadata || {}), voices_status: "working" };
        } catch (error) {
          showToast(error.message, "error");
        }
        updateHistory();
      }
      break;
    case "compare-run":
      if (item && S.compare && !S.compare.busy) await runCompare(item);
      break;
    case "compare-close":
      S.compare = null;
      updateHistory();
      break;
    case "retry-other":
      if (item) await retry(item, nodes.page.querySelector('[data-input="other-model"]')?.value || "");
      break;
    case "compare-use":
      if (item && S.compare?.model) await replaceText(item, action);
      break;
    case "put-back-version":
      if (item) await replaceText(item, "put-back", false, target.dataset.version || "");
      break;
    case "put-back":
    case "again":
    case "as-spoken":
      if (item) await replaceText(item, action, action === "as-spoken" && Boolean(S.spoken?.agreed));
      break;
    case "as-spoken-no":
      S.spoken = null;
      updateHistory();
      break;
    case "replace-confirm":
      if (item && S.replacing?.id === item.id) await replaceText(item, S.replacing.action, true, S.replacing.version || "");
      break;
    case "replace-cancel":
      S.replacing = null;
      updateHistory();
      break;
    case "app-learn-add":
    case "app-learn-dismiss":
      await answerAppLearned(Number(target.dataset.index), action === "app-learn-add", target.dataset.list);
      break;
    case "app-learn-never":
      await answerAppLearned(Number(target.dataset.index), false, "", true);
      break;
    case "app-learn-again":
      await offerAppLearnedAgain();
      break;
    case "learn-dismiss":
      S.learned = null;
      updateHistory();
      break;
    case "file-choose":
      nodes.filePick.click();
      break;
    case "file-cancel":
      await cancelFile(target.dataset.file);
      break;
    case "file-open":
      await openFile(target.dataset.file);
      break;
    case "save-as":
      target.closest("details")?.removeAttribute("open");
      if (item) await saveAs(item, target.dataset.format);
      break;
    case "further":
      if (S.page === "meetings") {
        S.further = S.further === Number(target.dataset.id) ? null : Number(target.dataset.id);
        mountMeetings();
        nodes.page.querySelector('[data-action="further"]')?.focus();
        break;
      }
      S.further = S.further === item?.id ? null : item?.id;
      updateHistory();
      break;
    case "thrown":
      S.thrownOpen = !target.closest("details").open; // the browser folds it; a redraw keeps it so
      break;
    case "discard":
    case "restore":
      S.deleting = null;
      // One without words comes back as what it was: a recording to try again.
      if (item) await setStatus(item, action === "discard" ? "cancelled" : item.text?.trim() || !item.audio_path ? "saved" : "failed");
      break;
    case "delete-ask":
      if (item) S.deleting = item.id;
      target.closest("details")?.removeAttribute("open");
      updateHistory();
      nodes.page.querySelector('[data-action="delete-confirm"]')?.focus();
      break;
    case "delete-cancel":
      S.deleting = null;
      updateHistory();
      break;
    case "delete-confirm":
      if (item && S.deleting === item.id) await deleteItem(item);
      if (onList()) focusRow(); // the button that had the keyboard is gone
      break;
    case "retry":
      if (item) await retry(item);
      break;
    case "play":
      if (item) togglePlay(item);
      break;
    case "seek":
      if (item) seek(item, event, target);
      break;
    case "option":
      await setOption(target);
      break;
    case "left-who":
      await showTrips(target.dataset.who);
      break;
    case "left-more":
      await loadTrips({ append: true });
      updatePage();
      break;
    case "left-clear":
    case "left-clear-cancel":
      S.clearing = action === "left-clear";
      updatePage();
      break;
    case "left-clear-confirm":
      if (S.clearing) await clearLeft();
      break;
    case "calendar-option":
      await setCalendar(target.dataset.key, target.getAttribute("aria-checked") !== "true");
      break;
    case "calendar-allow":
      await allowCalendar();
      break;
    case "calendar-remove":
      await setCalendar("calendar_ics", ""); // the service deletes its copy too
      break;
    case "speech-reuse":
      await reuseSpeechModel(target.dataset.model);
      break;
    case "speech-preview":
      chooseSpeech("model", target.dataset.model);
      break;
    case "speech-confirm":
      if (S.speechPending) await saveSpeech(S.speechPending.key, S.speechPending.value, { download: true });
      break;
    case "speech-cancel":
      S.speechPending = null;
      updatePage();
      break;
    case "notes-provider-confirm":
      if (S.notesPending) await saveNotesProvider(S.notesPending);
      break;
    case "notes-provider-cancel":
      S.notesPending = null;
      updatePage();
      break;
    case "edit-provider-confirm":
      if (S.editPending) await saveEditProvider(S.editPending);
      break;
    case "edit-provider-cancel":
      S.editPending = null;
      updatePage();
      break;
    case "shadow-provider-confirm":
      if (S.shadowPending) await saveShadowProvider(S.shadowPending);
      break;
    case "shadow-provider-cancel":
      S.shadowPending = null;
      updatePage();
      break;
    case "tx-edit": {
      const saved = savedTransform(target.dataset.name);
      if (saved) S.tx = { name: saved.name, text: saved.instruction, key: saved.key || "", editing: saved.name };
      S.txState = "";
      updatePage();
      break;
    }
    case "tx-cancel":
      S.tx = { name: "", text: "", key: "", editing: "" };
      S.txState = "";
      updatePage();
      break;
    case "tx-remove":
      S.tx = { name: "", text: "", key: "", editing: "" };
      await saveTransform(target.dataset.name, null, "");
      break;
    case "tx-capture":
      await captureTransformKey(target);
      break;
    case "mode-try":
      await tryModeSample();
      break;
    case "mode-sample-reset":
      S.modeExample = undefined;
      S.modePreview = null;
      updatePage();
      break;
    case "mode-open":
      openMode(target.dataset.name);
      break;
    case "mode-show":
      showMode(target.dataset.name);
      break;
    case "mode-guess":
      await changeMode({ name: target.dataset.name, fields: { writes: null } });
      break;
    case "mode-next":
      await nextMode(target.dataset.name);
      break;
    case "mode-new":
      await newMode();
      break;
    case "mode-copy":
      await copyMode(target.dataset.name);
      break;
    case "mode-remove":
      await removeMode(target.dataset.name);
      break;
    case "mode-app-remove":
      await moveModeApp(target.dataset.field, target.dataset.value, false);
      break;
    case "dictionary-save":
      await saveWordSet();
      break;
    case "dictionary-remove":
      await removeWordSet();
      break;
    case "dictionary-discard":
      discardWordSet();
      break;
    case "dictionary-open":
      S.wordsOpen = !S.wordsOpen; // as the mode's switches: a redraw keeps it open
      break;
    case "mode-personal-dictionary": {
      const mode = findMode(target.dataset.name);
      if (mode) await changeMode({name:mode.name,fields:{personal_dictionary:mode.personal_dictionary === false}});
      break;
    }
    case "mode-switches":
      S.modeSwitches = !S.modeSwitches; // the summary opens itself; a redraw keeps it open
      break;
    case "mode-switch": {
      const { name, key } = target.dataset;
      const value = target.getAttribute("aria-checked") !== "true";
      // Back to what its level has: nothing to say of it.
      await changeMode({ name, fields: { [key]: value === findMode(name)?.base[key] ? null : value } });
      break;
    }
    case "mode-capture":
      await captureModeKey(target);
      break;
    case "mode-exact-dismiss":
      dismissExactCode();
      break;
    case "mode-terminals":
      await useExactInTerminals();
      break;
    case "forget-own":
    case "forget-own-no":
      S.forgettingOwn = action === "forget-own";
      updatePage();
      nodes.page.querySelector(`[data-action="forget-own-${S.forgettingOwn ? "no" : "yes"}"]`)?.focus();
      break;
    case "forget-own-yes":
      S.forgettingOwn = false;
      await forgetOwnVoice();
      break;
    case "forget-person":
    case "forget-person-no":
      S.forgetting = action === "forget-person" ? target.dataset.name : "";
      updatePage();
      nodes.page.querySelector(`[data-action="forget-person-${S.forgetting ? "no" : "yes"}"]`)?.focus();
      break;
    case "forget-person-yes":
      S.forgetting = "";
      await forgetPerson(target.dataset.name);
      break;
    case "voice-accept":
      if (item) await nameVoice(item, target.dataset.voice, target.dataset.name);
      break;
    case "live-voice-accept":
      await nameLiveVoice(target.dataset.voice, target.dataset.name, target.dataset.startedAt);
      break;
    case "misspelled-refuse":
      await answerMisspelled({ do: "refuse", offered: target.dataset.offered }, "");
      break;
    case "project-folder":
      await changeProjects({ do: "folder", folder: target.dataset.folder, rule: target.dataset.rule ?? null }, {
        names: `Names from ${target.dataset.folder} are used from now on`,
        never: `Nothing in ${target.dataset.folder} is read`,
      }[target.dataset.rule]);
      break;
    case "project-word":
      await changeProjects(
        { do: "leave", heard: target.dataset.heard, written: target.dataset.written ?? null },
        target.dataset.written ? `“${target.dataset.heard}” is left as you say it from now on` : "",
      );
      break;
    case "project-clear":
      await changeProjects({ do: "clear" }, "Deleted. They are read again when you next dictate there");
      break;
    case "share-open":
      if (item) await openShare(item);
      break;
    case "crm-open":
      if (item) openCrm(item);
      break;
    case "crm-close":
      closeCrm();
      break;
    case "crm-remove":
      if (item) await saveCrm(item.id, {});
      break;
    case "send-close":
      S.send = null;
      updateHistory();
      break;
    case "send-part":
      if (S.send) {
        const part = target.dataset.part;
        S.send.parts = S.send.parts.includes(part) ? S.send.parts.filter((p) => p !== part) : SEND_PARTS.map(([key]) => key).filter((key) => key === part || S.send.parts.includes(key));
        await sendPreview();
      }
      break;
    case "send-go":
      if (item && S.send?.preview) await sendNow(item.id);
      break;
    case "send-retry":
      // Opens Send with what failed, showing what will go again before it goes.
      if (item) openSend(item, target.dataset.dest, String(target.dataset.parts || "").split(",").filter(Boolean), item.metadata?.sends?.[target.dataset.dest]?.paper);
      break;
    case "dest-new":
      S.dest = destDraft(null);
      updatePage();
      break;
    case "dest-edit":
      S.dest = destDraft(S.destinations.find((d) => d.id === target.dataset.id));
      updatePage();
      break;
    case "dest-cancel":
      S.dest = { ...destDraft(null), open: false };
      updatePage();
      break;
    case "dest-delete": {
      S.dest = { ...destDraft(null), open: false, removing: target.dataset.id };
      updatePage();
      nodes.page.querySelector('[data-action="dest-keep"]')?.focus();
      break;
    }
    case "dest-keep":
      S.dest = { ...destDraft(null), open: false };
      updatePage();
      break;
    case "dest-remove": {
      const name = S.destinations.find((d) => d.id === target.dataset.id)?.name || "it";
      S.dest = { ...destDraft(null), open: false };
      await changeDestination({ action: "delete", id: target.dataset.id }, () => `Removed ${name}`);
      break;
    }
    case "multi-clear":
      S.multi.clear();
      S.newFolder = null;
      S.wiping = null;
      updateHistory();
      break;
    case "new-folder-cancel":
      S.newFolder = null;
      updateHistory();
      break;
    case "title-edit":
      if (item) S.titleEdit = { id: item.id, text: String(item.metadata?.title || "") };
      updateHistory();
      break;
    case "title-cancel":
      S.titleEdit = null;
      updateHistory();
      break;
    case "fold-new":
      S.fold = { open: true, editing: null, name: "", rule: "", error: "" };
      updatePage();
      nodes.page.querySelector('[data-input="fold-name"]')?.focus();
      break;
    case "fold-edit": {
      const folder = S.folders.find((f) => f.id === Number(target.dataset.id));
      if (folder) S.fold = { open: false, editing: folder.id, name: folder.name, rule: folder.rule || "", error: "" };
      updatePage();
      break;
    }
    case "fold-cancel":
      S.fold = { open: false, editing: null, name: "", rule: "", error: "" };
      updatePage();
      break;
    case "fold-delete": {
      await deleteFolder(S.folders.find((f) => f.id === Number(target.dataset.id)));
      break;
    }
    case "tpl-new":
      S.tpl = templateDraft(null);
      updatePage();
      break;
    case "tpl-edit":
      S.tpl = templateDraft(S.templates.find((t) => t.id === target.dataset.id));
      updatePage();
      break;
    case "tpl-cancel":
      S.tpl = { ...templateDraft(null), open: false };
      updatePage();
      break;
    case "tpl-duplicate":
      await changeTemplate({ action: "duplicate", id: target.dataset.id }, (made) => `Made ${made?.label || "a copy"}: change it below`);
      break;
    case "tpl-delete": {
      await deleteTemplate(S.templates.find((t) => t.id === target.dataset.id));
      break;
    }
    case "style-remove":
      await saveAppStyle(target.dataset.app, null, `${target.dataset.app} reads like other apps of its kind`);
      break;
    case "xform-edit":
      S.xform = { app: target.dataset.app, text: savedInstruction(target.dataset.app), editing: target.dataset.app };
      updatePage();
      break;
    case "xform-cancel":
      S.xform = { app: "", text: "", editing: "" };
      updatePage();
      break;
    case "xform-remove":
      await saveRewrite(target.dataset.app, null);
      break;
    case "edit-undo":
      if (item) await transformItem(item, "undo_edit");
      break;
    case "xform-undo":
    case "xform-use":
    case "xform-retry":
      if (item) await transformItem(item, action.slice("xform-".length));
      break;
    case "capture":
      await startCapture(target);
      break;
    case "save-key":
      await saveKey(target);
      break;
    default:
      if ((await homeAction(action, target)) || (await insightAction(action, target)) || (await answererAction(action, target)) || (await discardAction(action))) break;
      if (!(await keepAction(action)) && !(await wordAction(action, target)) && !(await thingsAction(action, target))) await setupAction(action, target);
      break;
  }
}

const searchHistory = debounce(async () => {
  await loadHistory({ reset: true });
  updateHistory();
}, 220);

function onInput(event) {
  const kind = event.target.dataset.input;
  if (kind === "hist-query") {
    S.reading = false;
    S.hist.query = event.target.value.trim();
    searchHistory();
  } else if (kind === "hist-place") {
    setHistPlace(event.target.value);
  } else if (kind === "set-query") {
    searchSettings(event.target.value);
  } else if (kind === "mtg-notes") {
    typeMeetingNotes(event.target.value);
  } else if (kind === "ask-meetings") {
    S.askMtg.question = event.target.value;
    askReady();
  } else if (kind === "setup-try") {
    S.trial.text = event.target.value;
    grow(event.target);
  } else if (kind === "setup-pace") {
    typePace(event.target);
  } else if (kind === "chat-q") {
    S.chat.draft = event.target.value;
  } else if (kind === "xform-text") {
    S.xform.text = event.target.value;
  } else if (kind === "tx-name") {
    S.tx.name = event.target.value;
  } else if (kind === "tx-text") {
    S.tx.text = event.target.value;
  } else if (kind === "tx-key") {
    S.tx.key = event.target.value;
  } else if (kind === "crm-id") {
    if (S.crm) S.crm.ids[event.target.dataset.key] = event.target.value;
  } else if (kind?.startsWith("dest-") && kind !== "dest-auto" && kind !== "dest-kind" && kind !== "dest-parent-kind") {
    const key = { "dest-name": "name", "dest-url": "url", "dest-token": "token", "dest-parent-id": "parent_id", "dest-title-property": "title_property" }[kind];
    if (key) S.dest[key] = event.target.value;
  } else if (kind === "fold-name" || kind === "fold-rule") {
    S.fold[kind.slice(5)] = event.target.value;
  } else if (kind === "new-folder-name") {
    if (S.newFolder) S.newFolder.name = event.target.value;
  } else if (kind === "title-text") {
    if (S.titleEdit) S.titleEdit.text = event.target.value;
  } else if (kind === "tpl-name" || kind === "tpl-instructions" || kind === "tpl-sections") {
    S.tpl[kind.slice(4)] = event.target.value;
  } else if (kind === "mode-example") {
    S.modeExample = event.target.value;
  } else if (kind === "mode-text") {
    S.modeDraft[event.target.dataset.key] = event.target.value;
  } else if (kind === "word-set") {
    keepWordSet();
  } else if (kind === "calendar-ics") {
    S.calAddress = event.target.value;
  } else if (kind === "inbox-folder") {
    S.inbox.typed = event.target.value;
  } else if (kind === "option-text") {
    S.optDraft[event.target.dataset.key] = event.target.value;
  } else if (kind === "dict-query") {
    S.dictQuery = event.target.value;
    updateDictionary();
  } else if (kind === "due-day") {
    sayDay(event.target);
  } else if (kind === "misspelled-name") {
    event.target.form.querySelector('[type="submit"]').innerHTML = alwaysWrite(event.target.value);
  } else if (kind === "mt-find") {
    findSoon(event.target.value);
  } else if (kind === "things-folder") {
    S.things.out.folder = event.target.value;
  } else if (wordInput(event.target)) {
    return;
  } else if (kind === "draft") {
    // Redraws (crossing the phone width, a failed save) rebuild the textarea from this.
    keepDraft(shownItem(), event.target.value);
  }
}

function onChange(event) {
  if (keepChange(event.target)) return;
  if (event.target.dataset.input === "move-file") {
    moveFile(event.target);
    return;
  }
  if (event.target.dataset.input?.startsWith("things-")) {
    thingsChange(event.target);
    return;
  }
  if (event.target.dataset.input === "home-tick") {
    tickAction(event.target);
    return;
  } else if (event.target.dataset.input === "note-tick") {
    tickNote(event.target);
    return;
  } else if (event.target.dataset.input === "day-line") {
    const { key, id } = event.target.dataset;
    if (id) S.day.added.delete(Number(id)); // one added by hand is simply no longer there
    else flip(S.day.out, key);
    updateDay();
  } else if (event.target.dataset.input === "year-fact") {
    S.year.facts[event.target.dataset.key] = event.target.checked;
    updateYear();
  }
  if (event.target.dataset.input === "folder-tick") {
    tickTodo(S.mtgIn.page?.todos[Number(event.target.dataset.index)], Boolean(event.target.checked));
    return;
  }
  if (event.target.dataset.input === "todo-tick") {
    tickTodo(S.todos.items?.[Number(event.target.dataset.index)], Boolean(event.target.checked));
    return;
  }
  if (event.target.dataset.input === "setup-key") {
    setTalkKey(event.target.value);
    return;
  }
  if (event.target.dataset.input === "hist-filter") {
    setHistFilter(event.target.value);
    return;
  }
  if (event.target.dataset.input === "left-who") {
    showTrips(event.target.value);
    return;
  }
  if (event.target.dataset.input === "set-pick") {
    openPane(event.target.value);
    return;
  }
  if (event.target.dataset.input === "background") {
    setBackground(event.target);
    return;
  }
  if (event.target.dataset.input === "notes-provider") {
    chooseNotesProvider(event.target.value);
    return;
  }
  if (event.target.dataset.input === "edit-provider") {
    chooseEditProvider(event.target.value);
    return;
  }
  if (event.target.dataset.input === "shadow-provider") {
    chooseShadowProvider(event.target.value);
    return;
  }
  if (event.target.dataset.input === "again-mode") {
    if (S.again) S.again.mode = event.target.value;
    updateHistory(); // who would get the words in this one
    nodes.page.querySelector('[data-input="again-mode"]')?.focus();
    return;
  }
  if (event.target.dataset.input === "mode-default") {
    setDefaultMode(event.target.value);
    return;
  }
  if (event.target.dataset.input === "mode-app") {
    const [field, ...name] = event.target.value.split(":");
    moveModeApp(field, name.join(":"), true);
    return;
  }
  if (event.target.dataset.input === "dictionary-choose") {
    Object.assign(S, { wordSet: event.target.value, wordState: "", wordsOpen: true });
    updatePage();
    return;
  }
  if (event.target.dataset.input === "mode-dictionaries") {
    changeMode({name:event.target.dataset.name,fields:{dictionaries:[...event.target.selectedOptions].map(o => o.value)}});
    return;
  }
  if (event.target.dataset.input === "mode-field" && S.modeOpen) {
    changeMode({ name: S.modeOpen, fields: { [event.target.dataset.key]: event.target.value } });
    return;
  }
  if (event.target.dataset.input === "mode-text") {
    setModeText(event.target.dataset.key, event.target.value.trim());
    return;
  }
  if (event.target.dataset.input === "cleanup-level") {
    setCleanupLevel(event.target.value);
    return;
  }
  if (event.target.dataset.input === "project-rule") {
    changeProjects({ do: "folder", folder: event.target.dataset.folder, rule: event.target.value });
    return;
  }
  if (event.target.dataset.input === "inbox-rule") {
    chooseInbox(event.target.dataset.folder, event.target.value);
    return;
  }
  if (event.target.dataset.input === "calendar-source") {
    setCalendar("calendar_source", event.target.value);
    return;
  }
  if (event.target.dataset.input === "option") {
    const { key, number } = event.target.dataset;
    setValue(key, number === "true" ? Number(event.target.value) : event.target.value);
    return;
  }
  if (event.target.dataset.input === "sound-app") {
    pickSoundApp(event.target.value);
    return;
  }
  if (event.target.dataset.input === "option-text") {
    if (event.target.dataset.key === "system_audio_app" && S.soundApps) {
      typeSoundApp(event.target.value.trim());
      return;
    }
    setValue(event.target.dataset.key, event.target.value.trim());
    return;
  }
  const speechKey = { "speech-language": "language", "speech-model": "model", "speech-microphone": "microphone", "meeting-model": "meeting_model" }[event.target.dataset.input];
  if (speechKey) {
    chooseSpeech(speechKey, event.target.value);
    return;
  }
  if (event.target.dataset.input === "voice-name") {
    const item = shownItem();
    if (item) nameVoice(item, event.target.dataset.voice, event.target.value);
    return;
  }
  if (event.target.dataset.input === "live-voice-name") {
    nameLiveVoice(event.target.dataset.voice, event.target.value, event.target.dataset.startedAt);
    return;
  }
  if (event.target.dataset.input === "style") {
    setStyle(event.target);
    return;
  }
  if (event.target.dataset.input === "send-dest" && S.send) {
    S.send.destination = event.target.value;
    sendPreview();
    return;
  }
  if (event.target.dataset.input === "dest-kind" || event.target.dataset.input === "dest-parent-kind") {
    S.dest[event.target.dataset.input === "dest-kind" ? "kind" : "parent_kind"] = event.target.value;
    S.dest.fields = {};
    updatePage();
    return;
  }
  if (event.target.dataset.input === "dest-auto") {
    const value = event.target.value;
    const name = S.destinations.find((d) => d.id === event.target.dataset.id)?.name || "It";
    changeDestination({ action: "auto", id: event.target.dataset.id, on: Boolean(value), parts: value ? value.split(",") : undefined }, () =>
      value ? `${name} gets ${value === "notes" ? "the notes" : "the notes and transcript"} after a write-up you ask for` : `${name} gets meetings only when you press Send`,
    );
    return;
  }
  if (event.target.dataset.input === "item-folder" && shownItem()) {
    chooseFolder(event.target, [shownItem().id]);
    return;
  }
  if (event.target.dataset.input === "bulk-folder") {
    chooseFolder(event.target, [...S.multi]);
    return;
  }
  if (event.target.dataset.input === "style-app") {
    S.ownStyle.app = event.target.value;
    return;
  }
  if (event.target.dataset.input === "style-new") {
    S.ownStyle.style = event.target.value;
    return;
  }
  if (event.target.dataset.input === "xform-app") {
    S.xform.app = event.target.value;
    return;
  }
  if (event.target.dataset.input === "wu-template") {
    S.template = event.target.value;
    nodes.page.querySelectorAll('[data-input="wu-template"]').forEach((select) => {
      select.value = S.template;
    });
    return;
  }
  if (event.target.dataset.input === "preset" && event.target.value) {
    const input = nodes.page.querySelector('[data-input="binding"]');
    if (input) input.value = event.target.value;
  }
}

async function onSubmit(event) {
  const words = event.target.closest(WORD_FORMS);
  if (words) {
    event.preventDefault();
    await wordSubmit(words);
    return;
  }
  const things = event.target.closest('[data-form="things-out"], [data-form="things-in"]');
  if (things) {
    event.preventDefault();
    await (things.dataset.form === "things-out" ? startTakeOut() : bringIn());
    return;
  }
  if (event.target.closest('[data-form="home-ask"]')) {
    event.preventDefault();
    await askFromHome();
    return;
  }
  if (event.target.closest('[data-form="ask-meetings"]')) {
    event.preventDefault();
    await askMeetings();
    return;
  }
  if (event.target.closest('[data-form="chat"]')) {
    event.preventDefault();
    await askChat({ question: S.chat.draft });
    return;
  }
  const voiceForm = event.target.closest('[data-form="voice"], [data-form="live-voice"]');
  if (voiceForm) {
    event.preventDefault();
    if (S.page === "meeting" && nextVoice(voiceForm)) return;
    voiceForm.querySelector("input")?.blur(); // the change event saves it
    return;
  }
  if (event.target.closest('[data-form="crm"]')) {
    event.preventDefault();
    if (S.crm) await saveCrm(S.crm.id, S.crm.ids);
    return;
  }
  const destForm = event.target.closest('[data-form="dest"]');
  if (destForm) {
    event.preventDefault();
    const data = new FormData(destForm);
    const body = { action: "save", kind: S.dest.kind, name: String(data.get("name") || "") };
    for (const key of ["url", "token", "parent_id", "title_property", "parent_kind"]) {
      const value = data.get(key);
      if (value !== null && value !== undefined) body[key] = String(value);
    }
    if (S.dest.editing) body.id = S.dest.editing;
    // Editing, a field left blank keeps what is saved (the page never has the secret).
    if (S.dest.editing && !body.parent_id) delete body.parent_id;
    await changeDestination(body, (made) => (S.dest.editing ? `Saved ${made.name}` : `Added ${made.name}: send a meeting there from its pane in History`));
    return;
  }
  const folderForm = event.target.closest('[data-form="folder"]');
  if (folderForm) {
    event.preventDefault();
    const data = new FormData(folderForm);
    const body = { name: String(data.get("name") || ""), rule: String(data.get("rule") || "") };
    if (S.fold.editing != null) await changeFolder({ action: "update", id: S.fold.editing, ...body });
    else await changeFolder({ action: "create", ...body });
    return;
  }
  const newFolder = event.target.closest('[data-form="new-folder"]');
  if (newFolder) {
    event.preventDefault();
    const name = String(new FormData(newFolder).get("name") || "").trim();
    if (name) await makeFolder(name);
    return;
  }
  const titleForm = event.target.closest('[data-form="title"]');
  if (titleForm) {
    event.preventDefault();
    if (S.titleEdit) await saveTitle(S.titleEdit.id, String(new FormData(titleForm).get("title") || ""));
    return;
  }
  const tplForm = event.target.closest('[data-form="tpl"]');
  if (tplForm) {
    event.preventDefault();
    const data = new FormData(tplForm);
    const body = {
      action: "save",
      name: String(data.get("name") || ""),
      instructions: String(data.get("instructions") || ""),
      sections: String(data.get("sections") || "").split("\n"),
    };
    if (S.tpl.editing) body.id = S.tpl.editing;
    await changeTemplate(body, (made) => (S.tpl.editing ? `Saved ${made.label}` : `Added ${made.label}: choose it when you write up a meeting`));
    return;
  }
  const ownStyle = event.target.closest('[data-form="style"]');
  if (ownStyle) {
    event.preventDefault();
    const data = new FormData(ownStyle);
    const app = String(data.get("app") || "");
    if (app) await saveAppStyle(app, String(data.get("style") || ""), `${app} has its own style`);
    return;
  }
  const rewrite = event.target.closest('[data-form="xform"]');
  if (rewrite) {
    event.preventDefault();
    const data = new FormData(rewrite);
    const app = String(data.get("app") || "").trim();
    const instruction = String(data.get("instruction") || "").trim();
    if (app && instruction) await saveRewrite(app, instruction);
    return;
  }
  const tx = event.target.closest('[data-form="tx"]');
  if (tx) {
    event.preventDefault();
    const data = new FormData(tx);
    const name = String(data.get("name") || "").trim();
    const instruction = String(data.get("instruction") || "").trim();
    if (name && instruction) await saveTransform(name, instruction, String(data.get("key") || "").trim());
    return;
  }
  const calendarForm = event.target.closest('[data-form="calendar-ics"]');
  if (calendarForm) {
    event.preventDefault();
    const address = String(new FormData(calendarForm).get("address") || "").trim();
    if (address) await setCalendar("calendar_ics", address);
    return;
  }
  const inboxForm = event.target.closest('[data-form="inbox-folder"]');
  if (inboxForm) {
    event.preventDefault();
    const folder = String(new FormData(inboxForm).get("folder") || "").trim();
    if (folder) await lookInFolder(folder);
    return;
  }
  const misspelled = event.target.closest('[data-form="misspelled"]');
  if (misspelled) {
    event.preventDefault();
    const data = new FormData(misspelled);
    const name = String(data.get("name") || "").trim();
    if (name) await answerMisspelled({ do: "add", offered: misspelled.dataset.offered, name, forms: data.getAll("form").map(String) }, `Added ${name} to your dictionary`);
    return;
  }
  const projectForm = event.target.closest('[data-form="project-folder"]');
  if (projectForm) {
    event.preventDefault();
    const folder = String(new FormData(projectForm).get("folder") || "").trim();
    if (folder && (await changeProjects({ do: "folder", folder, rule: "names" }, `Names from ${folder} are used from now on`))) projectForm.reset();
    return;
  }
}

function onKey(event) {
  if (proofKey(event) || rowKey(event) || seekKey(event) || wordKey(event) || thingsKey(event)) return;
  if (event.key === "Enter" && (event.metaKey || event.ctrlKey) && event.target.dataset.input === "mode-text") {
    event.preventDefault();
    keepModeText();
    return;
  }
  if (event.target.dataset.input !== "draft") return;
  const item = shownItem();
  if (event.key === "Enter" && (event.metaKey || event.ctrlKey)) {
    event.preventDefault();
    if (item) saveEdit(item);
  } else if (event.key === "Escape") {
    event.preventDefault();
    stopEditing(item);
    updateHistory();
    focusRow(); // and the keys go on from the item
  }
}
