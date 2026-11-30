const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const { assertIdle, launchHidden } = require('../scripts/update_local.cjs');

test('installer launches without activation, with explicit hidden startup flags', async () => {
  let command;
  await launchHidden(async (...args) => { command = args; });
  assert.deepEqual(command, ['open', ['-g', '-j', '/Applications/Live Studio.app', '--args', '--background', '--quiet-update']]);
});

test('updater refuses active recordings and uploads, permits monitoring only', () => {
  assert.doesNotThrow(() => assertIdle({ status: { running: true, room_states: { a: { state: 'waiting' } } } }));
  for (const state of ['recording', 'finalizing', 'live', 'reconnecting']) {
    assert.throws(() => assertIdle({ status: { room_states: { a: { state } } } }), /活跃录制/);
  }
  for (const status of ['pending', 'uploading']) assert.throws(() => assertIdle({ baidupan: { queue: [{ status }] } }), /上传任务/);
  assert.throws(() => assertIdle({ baidupan: { progresses: [{}] } }), /上传任务/);
});

test('explicit background flag overrides disabled login preference', () => {
  const source = fs.readFileSync(path.join(__dirname, '../electron/main.cjs'), 'utf8');
  const code = source.slice(source.indexOf('function shouldLaunchHidden()'), source.indexOf('function updatePowerBlocker('));
  for (const flag of ['--background', '--quiet-update']) {
    const context = vm.createContext({ process: { argv: ['app', flag], platform: 'darwin' }, loadBackgroundSettings: () => ({ launch_hidden: false }) });
    vm.runInContext(code, context);
    assert.equal(context.shouldLaunchHidden(), true);
  }
  const context = vm.createContext({ process: { argv: ['app'], platform: 'darwin' }, loadBackgroundSettings: () => ({ launch_hidden: false }) });
  vm.runInContext(code, context);
  assert.equal(context.shouldLaunchHidden(), false);
});
