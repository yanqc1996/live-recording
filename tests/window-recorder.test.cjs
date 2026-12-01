const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const os=require('node:os');
const path=require('node:path');
const {EventEmitter}=require('node:events');
const {WindowRecorder,allowedRoom,encoderArgs}=require('../electron/window-recorder.cjs');
function fixture(t,{blocked=false,loading=false}={}){
  const root=fs.mkdtempSync(path.join(os.tmpdir(),'window-recorder-test-'));
  t.after(()=>fs.rmSync(root,{recursive:true,force:true}));
  const windows=[];let spawned=0;
  class Window extends EventEmitter{
    constructor(options){super();this.options=options;windows.push(this);this.webContents=new EventEmitter();Object.assign(this.webContents,{
      setAudioMuted:value=>{this.muted=value;},setFrameRate:()=>{},setWindowOpenHandler:()=>{},
      executeJavaScript:async script=>script.includes('const text=')?{blocked,offline:false,identity:true,videos:[{time:Date.now()/1000,width:1280,ready:4,paused:false}]}:null,
      startPainting:()=>{},invalidate:()=>this.webContents.emit('paint',{}, {},{toPNG:()=>Buffer.from('test-frame')})
    });}
    loadURL(){return loading?new Promise(()=>{}):Promise.resolve();}
    isDestroyed(){return !!this.destroyed;} destroy(){this.destroyed=true;} hide(){}
  }
  const recorder=new WindowRecorder({root,BrowserWindow:Window,session:{fromPartition:()=>({setPermissionRequestHandler:()=>{},setPermissionCheckHandler:()=>{},on:()=>{}})},ffmpeg:'fixture',spawnEncoder:(_cmd,args)=>{
    spawned++;fs.writeFileSync(args.at(-1),'fixture');const child=new EventEmitter();child.stderr=new EventEmitter();child.stdin=new EventEmitter();child.stdin.write=()=>true;child.stdin.end=()=>queueMicrotask(()=>child.emit('close',0));child.kill=()=>{};return child;
  }});
  return {recorder,windows,spawned:()=>spawned};
}
const anchor={id:'test',name:'测试主播',live_url:'https://live.douyin.com/12345'};
async function until(check){for(let i=0;i<80;i++){if(check())return;await new Promise(r=>setTimeout(r,50));}throw new Error('fixture timeout');}
test('only accepts explicit numeric HTTPS room URLs and encodes without audio',()=>{
  assert.ok(allowedRoom(anchor.live_url));
  for(const url of ['file:///123','http://live.douyin.com/123','https://evil.com/123','https://user@live.douyin.com/123','https://live.douyin.com/user/123'])assert.equal(allowedRoom(url),false);
  assert.ok(encoderArgs('test.mp4').includes('-an'));
});
test('manual capture stays hidden, independent, and stops with a saved history row',async t=>{
  const f=fixture(t);assert.equal(f.windows.length,0);assert.equal(f.recorder.status().active,null);
  f.recorder.start(anchor,1);t.after(()=>f.recorder.stop());
  assert.throws(()=>f.recorder.start(anchor),/已有/);
  await until(()=>f.recorder.status().active?.status==='recording');
  await until(()=>f.recorder.status().active?.frames>0);
  const result=await f.recorder.stop();assert.equal(result.active,null);assert.equal(result.records[0].status,'completed');
  assert.equal(f.windows[0].options.show,false);assert.equal(f.windows[0].options.focusable,false);assert.equal(f.windows[0].muted,true);assert.equal(f.windows[0].destroyed,true);
  assert.ok(f.recorder.fileFor(result.records[0].id).endsWith('-silent.mp4'));assert.throws(()=>f.recorder.fileFor('../unknown'));
});
test('login challenge fails before spawning encoder',async t=>{
  const f=fixture(t,{blocked:true});f.recorder.start(anchor);await until(()=>!f.recorder.active);
  assert.equal(f.spawned(),0);assert.equal(f.recorder.status().records[0].status,'failed');assert.match(f.recorder.status().records[0].reason,/登录/);
});
test('stop cancels a pending page load without showing a window',async t=>{
  const f=fixture(t,{loading:true});f.recorder.start(anchor);await f.recorder.stop();assert.equal(f.spawned(),0);assert.equal(f.recorder.active,null);assert.ok(f.windows[0].destroyed);
});
test('unexpected display aborts instead of being reported as a successful manual stop',async t=>{
  const f=fixture(t,{loading:true});f.recorder.start(anchor);f.windows[0].emit('show');await until(()=>!f.recorder.active);assert.equal(f.recorder.status().records[0].status,'failed');assert.match(f.recorder.status().records[0].reason,/意外显示/);
});
test('restart marks unfinished tasks interrupted and never resumes them',t=>{
  const f=fixture(t);f.recorder.history=[{id:'old',status:'recording'}];f.recorder.save();
  const next=new WindowRecorder({root:f.recorder.root});assert.equal(next.status().records[0].status,'interrupted');assert.equal(next.active,null);assert.equal(f.windows.length,0);
});
