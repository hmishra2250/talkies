// Production pages and API, invented saved words, and a file in place of the OS clipboard.
const fs = require('node:fs/promises');
const path = require('node:path');
const assert = require('node:assert/strict');
const [socket, url, output, demo, onlySkin] = process.argv.slice(2);
assert(['mac', 'gnome'].includes(onlySkin), 'Choose one skin with an isolated service profile');
const pending = new Map();
let next = 0;
const ws = new WebSocket(socket);
const opened = new Promise((resolve, reject) => { ws.onopen = resolve; ws.onerror = reject; });
ws.onmessage = ({ data }) => {
  const message = JSON.parse(data), request = pending.get(message.id);
  if (!request) return;
  pending.delete(message.id);
  message.error ? request.reject(new Error(JSON.stringify(message.error))) : request.resolve(message.result);
};
function call(method, params = {}, sessionId) {
  return new Promise((resolve, reject) => {
    const id = ++next;
    pending.set(id, { resolve, reject });
    ws.send(JSON.stringify({ id, method, params, ...(sessionId ? { sessionId } : {}) }));
  });
}
async function main() {
  await opened;
  const { targetId } = await call('Target.createTarget', { url: 'about:blank' });
  const { sessionId } = await call('Target.attachToTarget', { targetId, flatten: true });
  const send = (method, params = {}) => call(method, params, sessionId);
  const evaluate = async expression => {
    const response = await send('Runtime.evaluate', { expression, awaitPromise: true, returnByValue: true });
    if (response.exceptionDetails) throw new Error(JSON.stringify(response.exceptionDetails));
    return response.result.value;
  };
  const until = async expression => {
    const deadline = Date.now() + 10000;
    while (!await evaluate(expression)) {
      assert(Date.now() < deadline, 'Timed out waiting for ' + expression);
      await new Promise(resolve => setTimeout(resolve, 30));
    }
  };
  const click = selector => evaluate(`(() => {
    const button = document.querySelector(${JSON.stringify(selector)});
    if (!button || button.disabled) throw new Error('Unavailable control ' + ${JSON.stringify(selector)});
    button.focus(); button.click();
  })()`);
  const keyboard = async (key, code, modifiers = 0) => {
    const windowsVirtualKeyCode = { Tab: 9, Enter: 13, Escape: 27 }[key];
    for (const type of ['keyDown', 'keyUp']) await send('Input.dispatchKeyEvent', {
      type, key, code, modifiers, windowsVirtualKeyCode,
      ...(type === 'keyDown' && key === 'Enter' ? { text: '\r' } : {}),
    });
  };
  const results = [];
  const accessLayouts = [];
  const screenshot = async (skin, scene) => {
    const checks = await evaluate(`(() => {
      for (const animation of document.getAnimations())
        if (Number.isFinite(animation.effect?.getComputedTiming().endTime)) animation.finish();
      return { width: document.documentElement.scrollWidth, viewport: innerWidth,
        errors: acceptanceErrors, focus: document.activeElement?.getAttribute('aria-label') };
    })()`);
    assert.equal(checks.width, checks.viewport, scene + ' horizontal overflow');
    assert.deepEqual(checks.errors, [], scene + ' script failures');
    const filename = `everyday-${skin}-${scene}.png`;
    const shot = await send('Page.captureScreenshot', { format: 'png', captureBeyondViewport: false });
    await fs.writeFile(path.join(output, filename), Buffer.from(shot.data, 'base64'));
    results.push({ skin, scene, screenshot: filename, ...checks });
  };
  const checkAccessLayout = async skin => {
    // Mock reads in the production page; permission requests and microphone checks must stay idle.
    await evaluate(`(async () => {
      window.accessRequests = [];
      window.accessOriginalFetch = window.fetch;
      const access = ${JSON.stringify(skin)} === 'mac' ? [
        { key: 'accessibility', state: 'needed' },
        { key: 'input_monitoring', state: 'needed' },
        { key: 'microphone', state: 'unasked' },
      ] : [
        { key: 'keyboards', state: 'needed', command: 'sudo usermod -aG input $USER' },
        { key: 'paste', state: 'limited', detail: 'Clipboard sharing is unavailable. Allow Remote Interaction in the desktop request, then choose Share.' },
      ];
      const setup = { ...S.setup, state: 'done', starting_again: false, access,
        talk_key: { on: true, paste: true, works: false, needs_restart: false } };
      const service = { ...S.service, state: 'idle', busy: false, starting_again: false,
        needs_restart: false, permissions: {} };
      window.fetch = (input, options = {}) => {
        const pathname = new URL(typeof input === 'string' ? input : input.url, location.href).pathname;
        const method = (options.method || input.method || 'GET').toUpperCase();
        if (method === 'GET' && ['/api/setup', '/api/health'].includes(pathname)) {
          return Promise.resolve(new Response(JSON.stringify(pathname === '/api/setup' ? setup : { service }),
            { status: 200, headers: { 'Content-Type': 'application/json' } }));
        }
        if (method !== 'GET' && /^\\/api\\/setup\\/(access|live|paste|tones|prompts)/.test(pathname)) {
          accessRequests.push({ pathname, method });
          return Promise.reject(new Error('Layout check attempted a native permission or recording action'));
        }
        return accessOriginalFetch.call(window, input, options);
      };
      S.setupOpen = false;
      S.requestedAccess = new Set();
      go('history');
      await loadHealth({ refreshSetup: false }); await loadSetup();
    })()`);
    try {
      await until('Boolean(document.querySelector(".access-blocker"))');
      for (const theme of ['light', 'dark']) {
        await send('Emulation.setEmulatedMedia', { features: [{ name: 'prefers-color-scheme', value: theme }] });
        for (const [width, height] of [[1460, 900], [760, 520], [390, 640], [320, 420]]) {
          await send('Emulation.setDeviceMetricsOverride', { width, height, deviceScaleFactor: 1, mobile: false });
          await evaluate('document.querySelector(".access-blocker").focus()');
          await keyboard('Enter', 'Enter');
          await until('accessSheet.open && accessSheet.contains(document.activeElement) && !accessChecking');
          const measure = async () => evaluate(`(async () => {
            await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
            const rect = element => {
              const { x, y, width, height, right, bottom } = element.getBoundingClientRect();
              return { x, y, width, height, right, bottom };
            };
            return { sheet: rect(accessSheet), viewport: { width: innerWidth, height: innerHeight },
              pageWidth: document.documentElement.scrollWidth, sheetWidth: accessSheet.scrollWidth,
              sheetClientWidth: accessSheet.clientWidth,
              rows: [...accessSheet.querySelectorAll('.permit')].map(row => ({
                text: rect(row.querySelector('.permit-text')), action: rect(row.querySelector('.permit-action')),
                control: rect(row.querySelector('.permit-action .btn')),
              })), actions: [...accessSheet.querySelectorAll('.permit-action .btn')].map(control => control.dataset.action),
              errors: acceptanceErrors, requests: accessRequests };
          })()`);
          const label = `${skin} ${theme} ${width}x${height}`;
          const layout = await measure();
          assert.equal(layout.rows.length, skin === 'mac' ? 3 : 2, label + ' permission rows');
          assert.deepEqual(layout.actions, skin === 'mac' ? ['setup-access', 'setup-access', 'access-microphone']
            : ['setup-copy', 'setup-paste'], label + ' permission actions use the shared track');
          assert(layout.pageWidth <= width, label + ' page horizontal overflow');
          assert(layout.sheetWidth <= layout.sheetClientWidth + 1, label + ' dialog horizontal overflow');
          assert(layout.sheet.x >= 15 && layout.sheet.right <= width - 15, label + ' dialog side gutters');
          assert(layout.sheet.y >= 15 && layout.sheet.bottom <= height - 15, label + ' dialog vertical gutters');
          for (const row of layout.rows) {
            assert(row.text.width > 0 && row.control.width > 0, label + ' visible text and action');
            assert(row.control.x >= layout.sheet.x && row.control.right <= layout.sheet.right, label + ' action fits');
            assert(row.text.right <= row.action.x + 1 || row.text.bottom <= row.action.y + 1,
              label + ' text does not overlap its action');
          }
          if (width >= 760) {
            for (const row of layout.rows.slice(1)) {
              assert(Math.abs(row.text.x - layout.rows[0].text.x) <= 1, label + ' text columns align');
              assert(Math.abs(row.action.x - layout.rows[0].action.x) <= 1, label + ' action columns align');
              assert(Math.abs(row.action.width - layout.rows[0].action.width) <= 1, label + ' action track widths align');
              assert(Math.abs(row.control.width - layout.rows[0].control.width) <= 1, label + ' primary controls have equal widths');
            }
          }
          assert.deepEqual(layout.errors, [], label + ' script failures');
          assert.deepEqual(layout.requests, [], label + ' native permission actions');
          // Native detail panes have a sidebar and title bar outside their web viewport.
          await evaluate('accessInsets(222, 52)');
          const inset = await measure();
          const expectedX = Math.max(16, Math.min((width - 222 - inset.sheet.width) / 2, width - inset.sheet.width - 16));
          const expectedY = Math.max(16, Math.min((height - 52 - inset.sheet.height) / 2, height - inset.sheet.height - 16));
          assert(Math.abs(inset.sheet.x - expectedX) <= 1, label + ' native full-window horizontal center');
          assert(Math.abs(inset.sheet.y - expectedY) <= 1, label + ' native full-window vertical center');
          await evaluate('accessInsets(0, 0)');
          // The last control remains reachable even when the dialog needs to scroll.
          const lastVisible = await evaluate(`(() => {
            const control = accessSheet.querySelector('.access-tools button:last-child, [data-focus="check-access"]');
            control.scrollIntoView({ block: 'nearest' });
            const rect = control.getBoundingClientRect();
            return rect.top >= 16 && rect.bottom <= innerHeight - 16;
          })()`);
          assert(lastVisible, label + ' final action reachable by scrolling');
          await keyboard('Tab', 'Tab');
          assert.equal(await evaluate('accessSheet.contains(document.activeElement)'), true, label + ' dialog controls receive keyboard focus');
          await keyboard('Escape', 'Escape');
          await until('!accessSheet.open');
          assert.equal(await evaluate('document.activeElement?.matches(".access-blocker")'), true, label + ' Escape restores opener focus');
          accessLayouts.push({ skin, theme, width, height, rows: layout.rows, sheet: layout.sheet, nativeInset: inset.sheet });
        }
      }
    } finally {
      await evaluate('window.fetch = accessOriginalFetch; delete window.accessOriginalFetch');
    }
  };
  await send('Runtime.enable');
  await send('Page.enable');
  await send('Page.addScriptToEvaluateOnNewDocument', { source: `
    window.acceptanceErrors = [];
    addEventListener('error', event => acceptanceErrors.push(event.message));
    addEventListener('unhandledrejection', event => acceptanceErrors.push(String(event.reason)));
  ` });
  for (const [skin, theme, width] of [['mac', 'light', 1100], ['gnome', 'dark', 760]]) {
    if (skin !== onlySkin) continue;
    await send('Emulation.setEmulatedMedia', { features: [{ name: 'prefers-color-scheme', value: theme }] });
    await send('Emulation.setDeviceMetricsOverride', { width, height: 850, deviceScaleFactor: 1, mobile: false });
    await send('Page.navigate', { url });
    await until('typeof S !== "undefined" && S.setup && S.count !== null');
    await evaluate(`(async () => {
      await sendJson('/api/setup', 'POST', { state: 'done' });
      root.dataset.skin = ${JSON.stringify(skin)};
      S.setupOpen = false;
      await loadSetup(); await refreshAll();
      const history = await getJson('/api/history?limit=20');
      window.exampleNote = history.items.find(item => item.mode === "note");
      window.examples = history.items.filter(item => item.app_name === 'Everyday demo');
      window.recovered = examples.find(item => item.metadata?.delivery?.state === 'failed');
      window.checkable = examples.find(item => item.status === 'pasted');
      if (!recovered || !checkable) throw new Error('Missing invented acceptance recordings');
      go('home'); await loadRecall();
      if (S.recall?.to_copy?.id !== recovered.id) throw new Error('Missing failed-paste reminder');
      updateHome();
    })()`);
    await screenshot(skin, 'recovery');
    await click('[data-region="home-top"] [data-action="open-item"]');
    await until(`S.sel === recovered.id && Boolean(document.querySelector('.it-bar [data-action="copy"]'))`);
    await click('.it-bar [data-action="copy"]');
    await until('!S.recall?.to_copy');
    assert.equal(await fs.readFile(path.join(demo, 'clipboard.txt'), 'utf8'), 'Keep this complete dictation until it can be copied.');
    await evaluate('openItem(checkable.id)');
    await until(`S.sel === checkable.id && Boolean(document.querySelector('[data-action="check-details"]'))`);
    await click('[data-action="check-details"]');
    await until('checkSheet.open');
    await screenshot(skin, 'details');
    await evaluate(`(() => {
      const email = checking.matches.findIndex(span => span.kind === 'Email address');
      if (email < 0) throw new Error('Email missing from detail review');
      window.emailDetail = email;
      checkSheet.querySelector('[data-check="copy"][data-index="' + email + '"]').click();
    })()`);
    await until(`checkSheet.querySelector('[data-part="check-status"]').textContent === "Detail copied"`);
    assert.equal(await fs.readFile(path.join(demo, 'clipboard.txt'), 'utf8'), 'test@example.org');
    await keyboard('Tab', 'Tab');
    await keyboard('Tab', 'Tab');
    assert.equal(await evaluate("document.activeElement?.dataset.check"), 'written');
    await keyboard('Enter', 'Enter');
    await until('Boolean(checking?.preview)');
    assert.equal(await evaluate('checking.preview'), 'Do not deploy. Email test@example.org. Use port 8080. Run with --log-level=info.');
    await screenshot(skin, 'written');
    await click('[data-check="copy-written"]');
    await until(`checkSheet.querySelector('[data-part="check-status"]').textContent === "Text copied"`);
    assert.equal(await fs.readFile(path.join(demo, 'clipboard.txt'), 'utf8'), await evaluate('checking.preview'));
    await click('[data-check="list"]');
    await evaluate(`checkSheet.querySelector('[data-check="fix"][data-index="' + emailDetail + '"]').click()`);
    await until(`Boolean(document.querySelector('[data-input="draft"]'))`);
    assert.equal(await evaluate(`(() => { const field = document.querySelector('[data-input="draft"]');
      return field.value.slice(field.selectionStart, field.selectionEnd); })()`), 'test@example.org');
    await screenshot(skin, 'correction');
    await keyboard('Escape', 'Escape');
    await until('!S.editing');
    await click('[data-action="item-more"]');
    await click('[data-action="save-as-snippet"]');
    await until('S.page === "dictionary" && Boolean(S.words.snipDraft)');
    assert.equal(await evaluate('document.activeElement?.name'), 'trigger');
    assert.equal(await evaluate(`(() => {
      const rect = document.activeElement.getBoundingClientRect();
      return rect.top >= 0 && rect.bottom <= innerHeight && rect.left >= 0 && rect.right <= innerWidth;
    })()`), true, 'New snippet trigger must be visible without manual scroll');
    assert.equal(await evaluate('S.words.snipDraft.expansion'), await evaluate('checkable.text'));
    await screenshot(skin, 'snippet');
    await keyboard('Escape', 'Escape');
    await until('!S.words.snipDraft');
    await evaluate(`(async () => {
      await sendJson('/api/snippets', 'POST', {trigger: 'demo exact indentation', expansion: '    return value\\n    # preserve indentation'});
      await loadSettings(); updateDictionary();
    })()`);
    await evaluate('nodes.toast.textContent = ""');
    await click('[data-action="snip-copy"][data-trigger="demo exact indentation"]');
    await until('nodes.toast.textContent.includes("Copied")');
    assert.equal(await fs.readFile(path.join(demo, 'clipboard.txt'), 'utf8'), '    return value\n    # preserve indentation');
    await screenshot(skin, 'reuse');
    // A variation is reviewed and copied without turning into the next voice expansion.
    await evaluate(`(async () => {
      await sendJson('/api/snippets', 'POST', {trigger: 'project update', expansion: 'Hi {{name}},\\nThe review is ready. I’ll send the notes on {{day}}.'});
      await loadSettings(); updateDictionary();
    })()`);
    await click('[data-action="snip-adapt"][data-trigger="project update"]');
    await until(`document.activeElement?.dataset.slot === "0"`);
    await send('Input.insertText', { text: 'Sam' });
    await keyboard('Tab', 'Tab');
    await send('Input.insertText', { text: 'Thursday' });
    await click('[data-action="snip-adapt-fill"]');
    const draft = 'Hi Sam,\nThe review is ready. I’ll send the notes on Thursday.';
    assert.equal(await evaluate('S.words.snipAdapt.text'), draft);
    await until('nodes.toast.hidden');
    assert.equal(await evaluate(`document.querySelector('[data-slot="0"]').disabled && document.querySelector('.snip-adapt-fields').hidden && region('snip-add').hidden`), true);
    await screenshot(skin, 'adapt');
    await click('[data-form="snip-adapt"] [type="submit"]');
    await until('!S.words.snipAdapt');
    assert.equal(await fs.readFile(path.join(demo, 'clipboard.txt'), 'utf8'), draft);
    await evaluate("loadSettings()");
    assert.equal(await evaluate("snippets().find(x => x.trigger === 'project update').expansion.includes('{{name}}')"), true);
    // Both quick filters run against the service, including the empty state.
    await evaluate("go('history')");
    await until(`S.page === 'history' && document.querySelector('[data-action="hist-period"]') && S.hist.loaded`);
    await click('[data-action="hist-period"][data-value="yesterday"]');
    await until('S.hist.loaded && S.hist.period === "yesterday" && !S.hist.items.some(i => i.id === checkable.id)');
    await click('[data-action="hist-period"][data-value="week"]');
    await until('S.hist.loaded && S.hist.period === "week" && S.hist.items.length >= 3');
    await click('[data-action="hist-place-toggle"]');
    await until('document.activeElement?.dataset.input === "hist-place"');
    await send('Input.insertText', { text: 'Everyday demo' });
    await until('S.hist.items.length === 2 && S.hist.items.every(item => item.app_name === "Everyday demo")');
    assert.equal(await evaluate(`region("list").querySelectorAll('[data-action="select"]').length`), 2);
    assert.equal(await evaluate('document.activeElement?.dataset.input'), 'hist-place');
    await until('nodes.toast.hidden');
    await screenshot(skin, 'filters');
    await click('[data-action="select"][data-id="' + await evaluate('checkable.id') + '"]');
    await until(`shownItem()?.id === checkable.id && Boolean(document.querySelector('.pin-toggle'))`);
    await click('.pin-toggle');
    await until('isPinned(checkable.id)');
    await evaluate("go('home')");
    await until(`S.page === "home" && document.querySelector('[data-action="pin-open"]')`);
    await until('nodes.toast.hidden');
    await screenshot(skin, 'pinned');
    await click('[data-action="pin-copy"]');
    await until('nodes.toast.textContent.includes("Full text copied")');
    assert.equal(await fs.readFile(path.join(demo, 'clipboard.txt'), 'utf8'), await evaluate('checkable.text'));
    await click('[data-action="pin-open"]');
    await until(`S.page === 'history' && shownItem()?.id === checkable.id && document.querySelector('.pin-toggle[aria-pressed="true"]')`);
    assert.equal(await evaluate('historySearch()'), '');
    await click('.pin-toggle');
    await until('!isPinned(checkable.id)');
    // Play a silent fixture, leave, and return. Opening it must never start playback.
    await evaluate('openItem(exampleNote.id)');
    await until(`S.page === "notes" && Boolean(document.querySelector('[data-listen] [data-action="play"]'))`);
    await evaluate('nodes.player.muted = true');
    await click('[data-listen] [data-action="play"]');
    await until('S.playing === exampleNote.id && nodes.player.readyState >= 2');
    await evaluate('nodes.player.currentTime = 72');
    await until('!nodes.player.seeking && nodes.player.currentTime >= 72');
    await click('[data-listen] [data-action="play"]');
    await until('nodes.player.paused && listeningPlace(exampleNote) >= 72');
    await evaluate("go('home')");
    await until('S.page === "home"');
    await evaluate('openItem(exampleNote.id)');
    await until(`S.page === "notes" && Boolean(document.querySelector('[data-action="listen-resume"]'))`);
    assert.equal(await evaluate('nodes.player.paused'), true);
    await until('nodes.toast.hidden');
    await screenshot(skin, 'resume');
    await click('[data-action="listen-resume"]');
    await until('S.playing === exampleNote.id && !nodes.player.paused && nodes.player.currentTime >= 72');
    await evaluate('stopAudio()');
    assert.equal(await evaluate('(async () => (await getJson("/api/transcripts/" + checkable.id)).item.text)()'), await evaluate('checkable.text'));
    await assert.rejects(fs.access(path.join(demo, 'pasted.txt')), 'A clipboard action attempted automatic paste');
    await checkAccessLayout(skin);
  }
  await fs.writeFile(path.join(output, `everyday-${onlySkin}-summary.json`), JSON.stringify({
    scope: 'Production dashboard and local API with invented recordings and a file-backed clipboard. Recording, native permission and recognition quality are separate checks.',
    passed: results.length, results, accessLayouts,
  }, null, 2));
  console.log(results.length + ' everyday-' + onlySkin + ' screenshots checked');
  await call('Target.closeTarget', { targetId });
}
main().then(() => ws.close(), error => { console.error(error); ws.close(); process.exitCode = 1; });
