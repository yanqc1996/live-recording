const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const ts = require('typescript');

function mount(sourceRequest, failPlay = false) {
  const effects = [], sessions = [], players = [], calls = [];
  const react = {
    useCallback: fn => fn,
    useEffect: fn => effects.push(fn),
    useRef: value => ({current:value}),
    useState: value => [value, next => sessions.push(next)],
  };
  class Audio {
    constructor(url) { this.url = url; this.paused = true; players.push(this); }
    pause() { this.paused = true; }
    load() {}
    removeAttribute() {}
    async play() { if (failPlay) throw new Error('playback rejected'); this.paused = false; }
  }
  let command,routeChanged;
  const context = { exports:{}, Audio,
    window:{liveRecorderDesktop:{resumeAudio:async()=>{},publishLiveAudioState:async()=>{},onAudioRouteChanged:callback=>{routeChanged=callback;return()=>{};},onLiveAudioCommand:callback=>{command=callback;return()=>{};}}},
    require:name => name==='react' ? react : name==='./components' ? {anchorLiveUrl:a=>a.live_url} : {
      audioStreamUrl: id => `/stream/${id}`,
      api: async (route,body) => { calls.push({route,body}); return route.endsWith('audio-source') ? sourceRequest(body) : {}; },
    }
  };
  const source = fs.readFileSync(path.join(__dirname,'../desktop-ui/src/useLiveAudio.ts'),'utf8');
  vm.runInNewContext(ts.transpileModule(source,{compilerOptions:{module:ts.ModuleKind.CommonJS}}).outputText,context);
  const owner = context.exports.useLiveAudio([{id:'a',name:'A',live_url:'a'},{id:'b',name:'B',live_url:'b'}],'a',()=>{});
  const cleanups = effects.map(fn=>fn()).filter(fn=>typeof fn==='function');
  return {owner,players,sessions,calls,command:()=>command,routeChanged:()=>routeChanged(),unmount:()=>cleanups.forEach(fn=>fn())};
}

test('mounting is silent; main and panel commands share one player and switch safely', async () => {
  const app = mount(async body=>({audio:{stream_id:body.anchor_id}}));
  assert.equal(app.players.length,0); assert.equal(app.calls.length,0);
  await app.command()({action:'start',anchorId:'a'});
  assert.equal(app.players.filter(p=>!p.paused).length,1);
  assert.equal(app.sessions.at(-1).status,'playing');
  await app.owner.startAudio('b');
  assert.equal(app.players[0].paused,true);
  assert.equal(app.players.filter(p=>!p.paused).length,1);
  assert.equal(app.sessions.at(-1).anchorId,'b');
  await app.command()({action:'stop'});
  assert.equal(app.players.filter(p=>!p.paused).length,0);
  assert.equal(app.sessions.at(-1).status,'idle');
  app.unmount();
});

test('stopping or output-route protection cancels an unresolved source without late playback', async () => {
  let resolve;
  const app = mount(()=>new Promise(done=>{resolve=done;}));
  const start = app.owner.startAudio('a');
  await new Promise(done=>setImmediate(done));
  app.owner.clearAudio();
  resolve({audio:{stream_id:'late'}}); await start;
  assert.equal(app.players.length,0);
  assert.equal(app.sessions.at(-1).status,'idle');
  app.unmount();
});

test('play failure reports error without retrying automatically or claiming playback', async () => {
  const app = mount(async()=>({audio:{stream_id:'bad'}}),true);
  await assert.rejects(app.command()({action:'start',anchorId:'a'}),/playback rejected/);
  assert.equal(app.sessions.at(-1).status,'error');
  assert.equal(app.players.filter(p=>!p.paused).length,0);
  assert.equal(app.players.length,1);
  app.unmount();
});

test('output route change stops current player and never resumes on reconnect', async()=>{
  const app=mount(async()=>({audio:{stream_id:'fixture'}}));
  await app.owner.startAudio('a');
  app.routeChanged();
  assert.equal(app.players[0].paused,true);
  assert.equal(app.sessions.at(-1).status,'error');
  app.routeChanged();
  assert.equal(app.players.length,1);
  assert.equal(app.calls.some(call=>call.route==='/api/stop'||call.route==='/api/start'),false);
});

test('output protection cancels pending source so it cannot play after disconnect',async()=>{
  let resolve;
  const app=mount(()=>new Promise(done=>resolve=done));
  const start=app.owner.startAudio('a');
  await new Promise(done=>setImmediate(done));
  app.routeChanged();resolve({audio:{stream_id:'late'}});await start;
  assert.equal(app.players.length,0);
  assert.equal(app.sessions.at(-1).status,'error');
});
