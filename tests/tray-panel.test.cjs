const { test } = require('node:test');
const assert = require('node:assert/strict');
const { panelBounds, liveSummary } = require('../electron/tray-panel.cjs');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');

test('panel stays within the display at either edge, including secondary displays', () => {
  for (const area of [{ x: 0, y: 25, width: 1440, height: 875 }, { x: -1440, y: -900, width: 1440, height: 875 }, { x: 0, y: 25, width: 320, height: 400 }]) {
    for (const x of [area.x, area.x + area.width - 20]) {
      const b = panelBounds({ x, y: area.y - 25, width: 20, height: 25 }, area);
      assert.ok(b.x >= area.x && b.x + b.width <= area.x + area.width);
      assert.ok(b.y >= area.y && b.y + b.height <= area.y + area.height);
    }
  }
});

test('service running is not evidence that an anchor is live', () => {
  const state = { status: { running: true }, anchors: [{ id: 'a', last_resolved_at: 99, last_live_status: 'offline' }] };
  assert.equal(liveSummary(state, 100).title, ' 播0');
  state.anchors[0].last_live_status = 'live';
  assert.equal(liveSummary(state, 100).title, ' 播1');
  state.anchors[0].enabled_recording = false;
  assert.equal(liveSummary(state, 100).title, ' 播0');
});

test('stale/error/disconnected status is unknown, active recording remains live', () => {
  assert.equal(liveSummary(null).title, ' 断连');
  const state = { status: { running: true, room_states: {} }, anchors: [{ id: 'a', last_resolved_at: 1, last_live_status: 'live' }] };
  assert.equal(liveSummary(state, 200).title, ' 播0?');
  state.anchors[0].last_resolved_at = 200;
  state.anchors[0].last_live_status = 'error';
  assert.equal(liveSummary(state, 200).title, ' 播0?');
  state.status.room_states.a = { state: 'recording' };
  assert.equal(liveSummary(state, 200).title, ' 播1');
  state.status.running = false;
  assert.equal(liveSummary(state, 200).title, ' 播0? · 录停');
});

test('favorite totals include non-recording favorites exactly once and retain uncertainty', () => {
  const state = { status: { running: true }, anchors: [
    { id:'a', favorite:true, enabled_recording:false, last_resolved_at:99, last_live_status:'live' },
    { id:'b', favorite:true, enabled_recording:true, last_resolved_at:99, last_live_status:'offline' },
    { id:'c', enabled_recording:true, last_resolved_at:99, last_live_status:'live' },
    { id:'d', enabled_recording:false, last_resolved_at:99, last_live_status:'live' }
  ] };
  assert.equal(liveSummary(state,100).title, ' ★1 · 播2');
  assert.equal(liveSummary(state,300).title, ' ★0? · 播0?');
  state.anchors[0].favorite=false;
  assert.equal(liveSummary(state,100).title, ' ★0 · 播1');
});

test('macOS panel opens expanded beneath tray, hides on blur, and reuses hidden window', async () => {
  const events = {};
  let created = 0;
  class Window {
    constructor(options) {
      created++; this.options = options;
      this.webContents = { setWindowOpenHandler() {}, on() {} };
    }
    on(name, fn) { events[name] = fn; }
    setAlwaysOnTop() {}
    setVisibleOnAllWorkspaces() {}
    isDestroyed() { return false; }
    async loadURL(url) { this.url = url; }
    setBounds(bounds) { this.bounds = bounds; }
    show() { this.visible = true; }
    focus() { this.focused = true; }
    hide() { this.visible = false; events.hide?.(); }
  }
  const source = fs.readFileSync(path.join(__dirname, '../electron/main.cjs'), 'utf8');
  const context = vm.createContext({ BrowserWindow: Window, process: { platform: 'darwin' }, path, __dirname,
    panelBounds, backendUrl: 'http://127.0.0.1/?token=fixture', miniWindow: null, miniOpening: false, miniHiddenAt: 0,
    tray: { getBounds: () => ({ x: 950, y: 0, width: 20, height: 25 }) },
    screen: { getDisplayMatching: () => ({ workArea: { x: 0, y: 25, width: 1000, height: 700 } }) },
    loadWindowState: () => { throw new Error('Tray panel must not load saved desktop position'); }
  });
  vm.runInContext(source.slice(source.indexOf('function miniBounds('), source.indexOf('function rebuildTrayMenu(')), context);
  await context.openMiniWindow();
  const win = context.miniWindow;
  assert.equal(win.options.height, 540);
  assert.equal(win.url, 'http://127.0.0.1/?token=fixture&mini=1&tray=1');
  assert.equal(win.visible, true);
  assert.equal(win.focused, true);
  assert.equal(win.bounds.x, 664);
  events.blur();
  assert.equal(win.visible, false);
  assert.ok(context.miniHiddenAt > 0);
  await context.openMiniWindow();
  assert.equal(created, 1);
  assert.equal(win.visible, true);
});
