const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const { assertIdle, launchHidden, APP_PROCESS_PATTERN, assertQuietProof, restoreMonitoring } = require('../scripts/update_local.cjs');
const { pauseForReplacement, resumeAfterReplacement } = require('../scripts/update_local.cjs');

test('replacement saves recordings, pauses new uploads, and restores only its own tasks', async () => {
  let running=true,paused=false,task='uploading';
  const calls=[];
  const api=async(route,body)=>{
    calls.push(route);
    if(route==='/api/stop')running=false;
    if(route==='/api/start')running=true;
    if(route==='/api/baidupan/pause')paused=body.paused;
    if(route==='/api/baidupan/new/pause')task='paused';
    if(route==='/api/baidupan/new/retry')task='pending';
    return {status:{running,room_states:{a:{state:running?'recording':'waiting'}}},settings:{},
      baidupan:{paused,queue:[{id:'new',status:task},{id:'user-paused',status:'paused'}]},recording_tasks:{tasks:[]}};
  };
  const resume={};
  await pauseForReplacement(api,resume);
  assert.equal(running,false);assert.equal(paused,true);assert.equal(task,'paused');
  assert.deepEqual(resume.ids,['new']);
  await resumeAfterReplacement(api,resume);
  assert.equal(running,true);assert.equal(paused,false);assert.equal(task,'pending');
  assert.equal(calls.includes('/api/baidupan/user-paused/retry'),false);
  assert.ok(calls.indexOf('/api/baidupan/pause')<calls.indexOf('/api/stop'));
});

test('monitor restoration accepts concurrent auto-start but does not hide real failures', async () => {
  let running = false;
  const api = async route => {
    if (route === '/api/start') { running = true; throw new Error('already started'); }
    return { status: { running }, settings: {} };
  };
  assert.equal((await restoreMonitoring(api, true)).status.running, true);
  let starts = 0;
  await restoreMonitoring(async route => { if (route === '/api/start') starts++; return { status: { running: true } }; }, true);
  assert.equal(starts, 0);
  await assert.rejects(restoreMonitoring(async route => {
    if (route === '/api/start') throw new Error('real failure');
    return { status: { running: false } };
  }, true), /real failure/);
});

test('process detection includes hidden startup arguments but not helpers', () => {
  const pattern = new RegExp(APP_PROCESS_PATTERN);
  assert.ok(pattern.test('/Applications/Live Studio.app/Contents/MacOS/Live Studio'));
  assert.ok(pattern.test('/Applications/Live Studio.app/Contents/MacOS/Live Studio --background --quiet-update'));
  assert.equal(pattern.test('/Applications/Live Studio.app/Contents/Frameworks/Live Studio Helper.app/Contents/MacOS/Live Studio Helper'), false);
});

test('installer launches without activation, with explicit hidden startup flags', async () => {
  let command;
  await launchHidden(async (...args) => { command = args; });
  assert.deepEqual(command, ['open', ['-g', '-j', '/Applications/Live Studio.app', '--args', '--background', '--quiet-update', '--verify-quiet-startup']]);
});

test('quiet proof requires actual hidden windows, delayed activation checks and fresh matching identity', () => {
  const proof = { pid: 10, version: 'v', commit: 'c', ready: true, quiet: true, activationProbePassed: true,
    checkedAt: Date.now(), userOpened: false, mainVisible: false, miniVisible: false, unexpectedShows: 0, ignoredActivations: 2 };
  assert.doesNotThrow(() => assertQuietProof(proof, '10', 'v', 'c'));
  for (const patch of [{ mainVisible: true }, { miniVisible: true }, { unexpectedShows: 1 }, { userOpened: true },
    { activationProbePassed: false }, { ignoredActivations: 0 }, { checkedAt: 0 }, { pid: 11 }, { commit: 'old' }]) {
    assert.throws(() => assertQuietProof({ ...proof, ...patch }, '10', 'v', 'c'));
  }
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
