const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
const {EventEmitter}=require('node:events');
const source=fs.readFileSync('electron/main.cjs','utf8');
test('native guard mutes before notifications, broadcasts to both windows and fails closed',()=>{
  const helper=new EventEmitter();helper.stdout=new EventEmitter();
  const calls=[];let resume;
  const surface=id=>({isDestroyed:()=>false,webContents:{setAudioMuted:muted=>calls.push(['mute',muted]),send:event=>calls.push([id,event])}});
  const context=vm.createContext({process:{platform:'darwin'},__dirname:'/fixture',require,spawn:()=>helper,mainWindow:surface('main'),miniWindow:surface('mini'),validateMainSender:()=>{},ipcMain:{handle:(_name,handler)=>resume=handler},Error});
  vm.runInContext(source.slice(source.indexOf('let audioRouteMonitor ='),source.indexOf("app.on('will-quit'")),context);
  vm.runInContext('startAudioRouteMonitor()',context);
  helper.stdout.emit('data',Buffer.from('ready\nchanged\n'));
  assert.deepEqual(calls[0],['mute',true]);
  assert.ok(calls.some(c=>c[0]==='main'&&c[1]==='audio:route-changed'));
  assert.ok(calls.some(c=>c[0]==='mini'&&c[1]==='audio:route-changed'));
  const start=source.indexOf("  ipcMain.handle('audio:resume'");
  vm.runInContext(source.slice(start,source.indexOf("  ipcMain.handle('background:get-settings'",start)),context);
  helper.stdout.emit('data',Buffer.from('unavailable\n'));
  assert.throws(()=>resume({}),/保护未就绪/);
  helper.stdout.emit('data',Buffer.from('ready\n'));
  assert.equal(vm.runInContext('audioProtected',context),true,'reconnect must not clear protection');
  assert.equal(calls.some(c=>c[0]==='mute'&&c[1]===false),false);
  resume({});assert.deepEqual(calls.at(-1),['mute',false]);
  helper.emit('exit');assert.throws(()=>resume({}),/保护未就绪/);
});

test('privacy display suppresses native notifications instead of exposing file or anchor names',()=>{
  let privateMode=true,shown=0;
  class Notification {static isSupported(){return true;} on(){} show(){shown++;}}
  const context=vm.createContext({Notification,privateDisplayEnabled:()=>privateMode,activeNotifications:new Set(),showMainWindow:()=>{}});
  vm.runInContext(source.slice(source.indexOf('function showSystemNotification('),source.indexOf('function privateDisplayEnabled(')),context);
  vm.runInContext("showSystemNotification('fixture','private-name.mp4')",context);
  assert.equal(shown,0);
  privateMode=false;vm.runInContext("showSystemNotification('fixture','generic')",context);assert.equal(shown,1);
});
