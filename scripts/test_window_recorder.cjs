// Local-only real compositor/encoder test; never opens a visible window or platform URL.
const {app,BrowserWindow,session}=require('electron');
const fs=require('node:fs');
const os=require('node:os');
const path=require('node:path');
const {execFileSync}=require('node:child_process');
const {WindowRecorder}=require('../electron/window-recorder.cjs');
const root=fs.mkdtempSync(path.join(os.tmpdir(),'window-recorder-real-test-'));
app.setPath('userData',path.join(root,'profile'));
if(process.platform==='darwin')app.setActivationPolicy('prohibited');
app.on('window-all-closed',()=>{});
let shows=0;
app.whenReady().then(async()=>{
  let recorder;
  try{
    const video=path.join(root,'fixture.mp4');
    execFileSync('/opt/homebrew/bin/ffmpeg',['-hide_banner','-loglevel','error','-f','lavfi','-i','testsrc2=size=640x360:rate=10','-t','8','-an','-c:v','libx264','-pix_fmt','yuv420p',video]);
    const fixture='data:text/html;charset=utf-8,'+encodeURIComponent(`<meta charset="utf-8"><title>本地测试主播</title><style>body{margin:0;background:black;color:white}video{width:100%}p{position:absolute;top:20px}</style><video autoplay loop muted src="data:video/mp4;base64,${fs.readFileSync(video).toString('base64')}"></video><p>本地测试主播 · 模拟弹幕（非真实直播）</p>`);
    class LocalWindow extends BrowserWindow{
      constructor(options){super(options);this.on('show',()=>shows++);}
      loadURL(){return super.loadURL(fixture);}
    }
    recorder=new WindowRecorder({BrowserWindow:LocalWindow,session,root:path.join(root,'captures'),ffmpeg:'/opt/homebrew/bin/ffmpeg'});
    recorder.start({id:'fixture',name:'本地测试主播',live_url:'https://live.douyin.com/123'},1);
    const until=Date.now()+15000;
    while(recorder.active&&recorder.status().active.frames<8&&Date.now()<until)await new Promise(r=>setTimeout(r,100));
    const result=await recorder.stop();const row=result.records[0];
    if(row.status!=='completed'||row.frames<8||shows)throw new Error(`Capture failed: ${row.status}, ${row.reason}, shows=${shows}`);
    const probe=JSON.parse(execFileSync('/opt/homebrew/bin/ffprobe',['-v','error','-show_streams','-of','json',recorder.fileFor(row.id)],{encoding:'utf8'}));
    if(probe.streams.length!==1||probe.streams[0].codec_type!=='video'||probe.streams[0].width!==1280)throw new Error('Unexpected media streams');
    console.log(JSON.stringify({ok:true,frames:row.frames,bytes:row.bytes,visibleWindows:shows,audioTracks:0}));
  }catch(error){console.error(error.message);process.exitCode=1;}
  finally{await recorder?.stop();app.exit(process.exitCode||0);}
});
