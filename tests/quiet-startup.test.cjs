const { test } = require('node:test');
const assert = require('node:assert/strict');
const { EventEmitter } = require('node:events');
const { createQuietStartup } = require('../electron/quiet-startup.cjs');

function windowStub() {
  const window = new EventEmitter();
  window.calls = [];
  for (const method of ['show', 'showInactive', 'focus', 'restore', 'hide']) window[method] = () => window.calls.push(method);
  return window;
}

test('quiet startup blocks direct show/focus/restore and delayed automatic activation until explicit user open', () => {
  const guard = createQuietStartup(true);
  const window = windowStub(); guard.protect(window);
  for (const method of ['show', 'showInactive', 'focus', 'restore']) window[method]();
  assert.deepEqual(window.calls, []);
  assert.equal(guard.shouldIgnoreActivation(), true);
  assert.equal(guard.shouldIgnoreActivation(), true);
  assert.equal(guard.snapshot().ignoredActivations, 2);
  assert.equal(guard.snapshot().blockedRequests, 4);
  guard.requestUserOpen();
  assert.equal(guard.shouldIgnoreActivation(), false);
  window.show(); window.focus();
  assert.deepEqual(window.calls, ['show', 'focus']);
});

test('unexpected native show is counted, not silently reported as a successful hidden launch', () => {
  const guard = createQuietStartup(true);
  const window = windowStub(); guard.protect(window);
  window.emit('show');
  assert.equal(guard.snapshot().unexpectedShows, 1);
  assert.deepEqual(window.calls, ['hide']);
});

test('ordinary manual startup remains unchanged', () => {
  const guard = createQuietStartup(false);
  const window = windowStub(); guard.protect(window);
  assert.equal(guard.shouldIgnoreActivation(), false);
  window.show(); window.focus(); window.emit('show');
  assert.deepEqual(window.calls, ['show', 'focus']);
  assert.equal(guard.snapshot().unexpectedShows, 0);
});
