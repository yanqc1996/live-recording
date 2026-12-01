// Explicit, bounded experiment: no app replacement, no account cookies, no sound.
const {app,BrowserWindow,session}=require('electron');
const fs=require('node:fs');
const path=require('node:path');
const os=require('node:os');
const http=require('node:http');
const crypto=require('node:crypto');
const {spawn,execFile}=require('node:child_process');
const {promisify}=require('node:util');
if(process.platform==='darwin')app.setActivationPolicy('prohibited');
const profile=fs.mkdtempSync(path.join(os.tmpdir(),'live-window-probe-profile-'));
app.setPath('userData',profile);
app.commandLine.appendSwitch('autoplay-policy','no-user-gesture-required');
const output=fs.mkdtempSync(path.resolve(__dirname,'../output/window-probe-'));
const room=process.argv.find(arg=>arg.startsWith('--room='))?.slice(7)||'https://live.douyin.com/44037151175';
if(!/^https:\/\/live\.douyin\.com\/\d+$/.test(room))throw new Error('Only an explicit Douyin live room is allowed');
const ffmpeg=path.resolve(__dirname,'../build/desktop-runtime/bin/ffmpeg');
const wait=ms=>new Promise(resolve=>setTimeout(resolve,ms));
let visibleShows=0;
let exitCode=0;

function createWindow(){
  const isolated=session.fromPartition(`window-probe-${crypto.randomUUID()}`);
  isolated.setPermissionRequestHandler((_contents,_permission,callback)=>callback(false));
  isolated.setPermissionCheckHandler(()=>false);
  isolated.on('will-download',event=>event.preventDefault());
  const win=new BrowserWindow({width:1280,height:720,show:false,focusable:false,skipTaskbar:true,
    webPreferences:{session:isolated,offscreen:true,backgroundThrottling:false,nodeIntegration:false,contextIsolation:true,sandbox:true,webSecurity:true}});
  win.webContents.setAudioMuted(true);
  win.webContents.setUserAgent(`Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/${process.versions.chrome} Safari/537.36`);
  win.webContents.setFrameRate(10);
  win.webContents.setWindowOpenHandler(()=>({action:'deny'}));
  win.on('show',()=>{visibleShows++;win.hide();});
  win.webContents.on('will-navigate',(event,url)=>{if(!/^https:\/\/([a-z0-9-]+\.)*douyin\.com\//i.test(url)&&!url.startsWith('http://127.0.0.1:'))event.preventDefault();});
  win.webContents.on('login',event=>event.preventDefault());
  win.webContents.on('preload-error',()=>{});
  return win;
}

async function record(win,name,seconds){
  const file=path.join(output,`${name}.mp4`);
  const encoder=spawn(ffmpeg,['-hide_banner','-loglevel','error','-f','image2pipe','-framerate','5','-i','pipe:0','-an','-vf','scale=1280:720','-c:v','libx264','-preset','ultrafast','-crf','28','-pix_fmt','yuv420p','-movflags','+faststart',file],{stdio:['pipe','ignore','pipe']});
  let stderr='',encoderError;
  encoder.stderr.on('data',chunk=>{stderr=(stderr+chunk).slice(-1000);});
  encoder.on('error',error=>{encoderError=error;});
  encoder.stdin.on('error',error=>{encoderError=error;});
  const completed=new Promise(resolve=>encoder.on('close',code=>resolve(code)));
  let latest,paints=0,frames=0,blocked=false;const hashes=new Set();
  const paint=(_event,_dirty,image)=>{latest=image;paints++;};
  win.webContents.on('paint',paint);win.webContents.startPainting();win.webContents.invalidate();
  const started=Date.now();
  try{
    while(Date.now()-started<seconds*1000){
      if(encoderError||encoder.exitCode!==null)throw new Error('Encoder failed');
      if(latest&&!blocked){const png=latest.toPNG();hashes.add(crypto.createHash('sha256').update(png).digest('hex'));frames++;blocked=!encoder.stdin.write(png);if(blocked)encoder.stdin.once('drain',()=>{blocked=false;});}
      await wait(200);
    }
    if(latest)fs.writeFileSync(path.join(output,`${name}.png`),latest.toPNG());
  }finally{win.webContents.removeListener('paint',paint);encoder.stdin.end();}
  const timeout=setTimeout(()=>encoder.kill('SIGTERM'),10000);
  const code=await completed;clearTimeout(timeout);
  if(code!==0||!frames)throw new Error(`No valid encoded frames (${code}); ${stderr.slice(0,100)}`);
  return {file,frames,paints,uniqueFrames:hashes.size,elapsedSeconds:(Date.now()-started)/1000,visible:win.isVisible(),muted:win.webContents.isAudioMuted(),audioTrack:false};
}

const fixture=`<!doctype html><meta charset="utf-8"><style>body{margin:0;background:#102030;color:white;font:28px sans-serif}video{width:960px;height:600px}.chat{position:absolute;top:180px;left:60px;color:#fff;text-shadow:2px 2px #000}aside{position:absolute;right:20px;top:100px;width:260px}</style><h3>隐藏窗口录制实验 · 视频＋模拟弹幕（非真实直播）</h3><video src="/fixture.mp4" muted autoplay loop playsinline></video><div class="chat"></div><aside>这是模拟弹幕区域<br>测试不会播放声音</aside><script>let n=0;setInterval(()=>{n++;document.querySelector('.chat').textContent='测试观众：第 '+n+' 条模拟弹幕';},200);</script>`;

app.whenReady().then(async()=>{
  const report={profile,output,room,visibleShows:0,fixture:null,live:null,status:'not-tested'};
  let server,win;
  try{
    const fixtureVideo=path.join(output,'fixture-source.mp4');
    await promisify(execFile)(ffmpeg,['-hide_banner','-loglevel','error','-f','lavfi','-i','testsrc2=size=640x360:rate=10','-t','6','-an','-c:v','libx264','-preset','ultrafast','-pix_fmt','yuv420p','-movflags','+faststart',fixtureVideo],{timeout:10000});
    server=http.createServer((req,res)=>{if(req.url==='/fixture.mp4'){res.setHeader('Content-Type','video/mp4');res.end(fs.readFileSync(fixtureVideo));return;}res.setHeader('Content-Type','text/html; charset=utf-8');res.end(fixture);});
    await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));
    win=createWindow();await win.loadURL(`http://127.0.0.1:${server.address().port}/`);
    await wait(1000);
    report.fixture=await record(win,'fixture-window',4);
    report.fixture.video=await win.webContents.executeJavaScript(`(()=>{const v=document.querySelector('video');return {time:v.currentTime,width:v.videoWidth,height:v.videoHeight,ready:v.readyState,paused:v.paused};})()`);
    if(!report.fixture.video.width||report.fixture.video.paused||report.fixture.video.time<=0)throw new Error('Hidden fixture video did not play');
    win.destroy();win=null;
    console.log(JSON.stringify({stage:'fixture',...report.fixture}));
    if(process.argv.includes('--fixture-only')){report.status='fixture-only-passed';return;}
    win=createWindow();
    report.navigation=[];
    win.webContents.on('did-fail-load',(_event,code,description,_url,isMainFrame)=>{if(isMainFrame)report.navigation.push({code,description});});
    await Promise.race([win.loadURL('https://live.douyin.com/'),wait(20000).then(()=>{throw new Error('Public homepage load timeout');})]);
    const blocked=await win.webContents.executeJavaScript(`/请完成.*验证|拖动滑块|验证后继续/.test(document.body?.innerText||'')`);
    if(blocked){report.status='blocked-by-homepage-verification';return;}
    await Promise.race([win.loadURL(room),wait(20000).then(()=>{throw new Error('Room page load timeout');})]);
    await wait(10000);
    report.page=await win.webContents.executeJavaScript(`(()=>{const text=document.body?.innerText||'';return {title:document.title,bodyLength:text.length,identityMatches:text.includes('小婷winko')||document.title.includes('小婷winko'),verification:/请完成.*验证|拖动滑块|验证码|验证后继续/.test(text),loginRequired:/登录后(?:继续)?观看|登录后即可观看/.test(text),offline:/主播暂未开播|直播已结束|主播已下播/.test(text),videos:Array.from(document.querySelectorAll('video')).map(v=>({time:v.currentTime,width:v.videoWidth,height:v.videoHeight,ready:v.readyState,paused:v.paused})),chatNodes:document.querySelectorAll('[data-e2e*="chat"],[class*="danmaku"],[class*="webcast-chatroom"]').length}})()`);
    fs.writeFileSync(path.join(output,'live-page.png'),(await win.webContents.capturePage()).toPNG());
    if(report.page.verification||report.page.loginRequired){report.status='blocked-by-page';}
    else if(report.page.offline||!report.page.identityMatches||!report.page.videos.some(v=>v.width>0&&v.ready>=2)){report.status='no-confirmed-target-live-video';}
    else{
      await win.webContents.executeJavaScript(`Promise.all(Array.from(document.querySelectorAll('video')).map(v=>{v.muted=true;return v.play().catch(()=>{});})).then(()=>null)`);
      report.live=await record(win,'xiaoting-window-silent',12);
      report.videoEnd=await win.webContents.executeJavaScript(`Array.from(document.querySelectorAll('video')).map(v=>({time:v.currentTime,width:v.videoWidth,ready:v.readyState,paused:v.paused}))`);
      report.status='captured-inspect-required';
    }
  }catch(error){report.status='failed';report.error=error.message;exitCode=1;}
  finally{
    if(win&&!win.isDestroyed())win.destroy();if(server)server.close();
    report.visibleShows=visibleShows;
    if(visibleShows){report.status='unexpected-window-show';exitCode=1;}
    fs.writeFileSync(path.join(output,'report.json'),JSON.stringify(report,null,2));
    console.log(JSON.stringify({status:report.status,output,visibleShows,page:report.page}));
    app.exit(exitCode);
  }
});
