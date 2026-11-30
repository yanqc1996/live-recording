const { test } = require('node:test');
const assert = require('node:assert/strict');
const { createLiveAudioController } = require('../electron/live-audio.cjs');

test('panel commands go to one player and status publication does not start audio', async () => {
  const commands = [], statuses = [];
  const controller = createLiveAudioController(c => commands.push(c), s => statuses.push(s));
  assert.equal(commands.length, 0);
  controller.publish({status:'idle',anchorId:''});
  assert.equal(commands.length, 0);
  const start = controller.request({action:'start',anchorId:'a'});
  assert.equal(commands.length, 1);
  assert.equal(commands[0].anchorId, 'a');
  controller.publish({status:'loading',anchorId:'a'});
  assert.equal(controller.status().status, 'loading');
  controller.publish({status:'playing',anchorId:'a'});
  controller.finish({id:commands[0].id,ok:true}); await start;
  const stop = controller.request({action:'stop'});
  controller.finish({id:commands[1].id,ok:true}); await stop;
  controller.publish({status:'idle',anchorId:''});
  assert.equal(controller.status().anchorId, '');
  assert.equal(statuses.length, 4);
  assert.throws(() => controller.request({action:'start',anchorId:''}), /Invalid/);
  assert.throws(() => controller.publish({status:'made-up'}), /Invalid/);
});

test('errors are reported without opening windows; timeout cancels pending playback', async () => {
  const commands = [];
  const controller = createLiveAudioController(c => commands.push(c), () => {}, 15);
  const failed = controller.request({action:'start',anchorId:'a'});
  controller.finish({id:commands[0].id,ok:false,error:'source failed'});
  await assert.rejects(failed, /source failed/);
  await assert.rejects(controller.request({action:'start',anchorId:'b'}), /超时/);
  assert.equal(commands.at(-1).action, 'stop');
});
