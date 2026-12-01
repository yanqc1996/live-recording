// Independent, manual-only silent browser compositor capture. No stream-recorder APIs.
const fs=require('node:fs');
const path=require('node:path');
const crypto=require('node:crypto');
const {spawn}=require('node:child_process');
const ACTIVE=['starting','recording','saving'];
function allowedRoom(value){try{const u=new URL(value);return u.protocol==='https:'&&u.hostname==='live.douyin.com'&&/^\/\d+\/?$/.test(u.pathname)&&!u.username&&!u.password;}catch{return false;}}
function pageProbe(name){return `(()=>{const text=document.body?.innerText||'';const videos=Array.from(document.querySelectorAll('video'));return {blocked:/请完成.*验证|拖动滑块|验证后继续|登录后(?:继续)?观看|登录后即可观看/.test(text),offline:/主播暂未开播|直播已结束|主播已下播/.test(text),identity:(text+document.title).includes(${JSON.stringify(name)}),videos:videos.map(v=>({time:v.currentTime,width:v.videoWidth,ready:v.readyState,paused:v.paused}))};})()`;}
function encoderArgs(file){return ['-hide_banner','-loglevel','error','-f','image2pipe','-framerate','5','-i','pipe:0','-an','-vf','scale=1280:720','-c:v','libx264','-preset','ultrafast','-crf','28','-pix_fmt','yuv420p','-movflags','+frag_keyframe+empty_moov+default_base_moof',file];}
class WindowRecorder {
  constructor({BrowserWindow,session,root,ffmpeg,onChange=()=>{},spawnEncoder=spawn}){
    Object.assign(this,{BrowserWindow,session,root,ffmpeg,onChange,spawnEncoder});this.active=null;
    fs.mkdirSync(root,{recursive:true,mode:0o700});this.index=path.join(root,'index.json');
    try{this.history=JSON.parse(fs.readFileSync(this.index,'utf8'));if(!Array.isArray(this.history))this.history=[];}catch{this.history=[];}
    for(const row of this.history)if(ACTIVE.includes(row.status)){row.status='interrupted';row.reason='应用退出时未正常完成；文件可能不完整';row.endedAt=Date.now();}
    this.save();
  }
  save(){fs.writeFileSync(this.index+'.tmp',JSON.stringify(this.history,null,2),{mode:0o600});fs.renameSync(this.index+'.tmp',this.index);this.onChange();}
  status(){return {active:this.active?{...this.active.row}:null,records:this.history.slice(0,100).map(row=>({...row}))};}
  fileFor(id){const row=this.history.find(r=>r.id===id);if(!row||!/^window-[a-f0-9]{32}-silent\.mp4$/.test(row.file||''))throw new Error('窗口录像不存在');const file=path.join(this.root,row.file);if(!fs.existsSync(file)||fs.lstatSync(file).isSymbolicLink())throw new Error('窗口录像文件已不存在');return file;}
  start(anchor,minutes=5){
    if(this.active)throw new Error('已有窗口录制任务，请先停止');
    if(!anchor?.id||!anchor.name||!allowedRoom(anchor.live_url))throw new Error('请选择有有效抖音直播间地址的主播');
    if(![1,5,15].includes(minutes))throw new Error('实验模式仅支持 1、5 或 15 分钟');
    if(fs.statfsSync(this.root).bavail*fs.statfsSync(this.root).bsize<2*1024**3)throw new Error('磁盘可用空间不足 2 GB，未启动窗口录制');
    const id=crypto.randomUUID().replaceAll('-','');
    const row={id,anchorId:anchor.id,name:anchor.name,status:'starting',createdAt:Date.now(),file:`window-${id}-silent.mp4`,frames:0,bytes:0,audio:false,fps:5,minutes};
    let cancel;const canceled=new Promise(resolve=>cancel=resolve);
    const ctx={row,anchor,canceled,cancel,stopped:false};
    this.history.unshift(row);this.history=this.history.slice(0,100);this.save();this.active=ctx;
    ctx.done=this.run(ctx).catch(()=>{row.status='failed';row.reason='窗口录制保存失败，请检查磁盘权限';if(this.active===ctx)this.active=null;});this.onChange();return this.status();
  }
  async stop(){const ctx=this.active;if(!ctx)return this.status();ctx.stopped=true;ctx.cancel();await ctx.done;return this.status();}
  async run(ctx){
    const {row,anchor}=ctx;let win,encoder,latest,tick,health,deadline,lastPaint=0,blockedAt=0,videoTime=-1,videoProgress=Date.now();
    let finish,encoderDone,encoderCode=null;
    const finishSignal=new Promise(resolve=>finish=resolve);
    const bounded=async(promise,ms=20000)=>{let timer;try{return await Promise.race([promise,finishSignal.then(outcome=>{throw outcome instanceof Error?outcome:new Error('录制已停止');}),ctx.canceled.then(()=>{throw new Error('用户已停止');}),new Promise((_r,reject)=>timer=setTimeout(()=>reject(new Error('网页加载超时')),ms))]);}finally{clearTimeout(timer);}};
    try{
      const isolated=this.session.fromPartition(`window-recording-${row.id}`);
      isolated.setPermissionRequestHandler((_wc,_permission,callback)=>callback(false));isolated.setPermissionCheckHandler(()=>false);
      isolated.on('will-download',event=>event.preventDefault());
      win=new this.BrowserWindow({width:1280,height:720,show:false,focusable:false,skipTaskbar:true,webPreferences:{session:isolated,offscreen:true,backgroundThrottling:false,nodeIntegration:false,contextIsolation:true,sandbox:true,webSecurity:true}});
      win.webContents.setAudioMuted(true);win.webContents.setFrameRate(10);
      win.webContents.setWindowOpenHandler(()=>({action:'deny'}));
      win.on('show',()=>{win.hide();finish(new Error('窗口意外显示，已停止实验录制'));});
      const guardNavigation=(event,url)=>{try{const u=new URL(url);if(u.protocol==='https:'&&(u.hostname==='douyin.com'||u.hostname.endsWith('.douyin.com')))return;}catch{}event.preventDefault();finish(new Error('页面跳转到非直播域名，已停止'));};
      win.webContents.on('will-navigate',guardNavigation);win.webContents.on('will-redirect',guardNavigation);
      win.webContents.on('login',event=>{event.preventDefault();finish(new Error('页面需要授权登录，请停止后手动处理'));});
      win.webContents.on('render-process-gone',()=>finish(new Error('网页渲染进程退出，已停止')));
      await bounded(win.loadURL('https://live.douyin.com/'));
      await bounded(win.loadURL(anchor.live_url));
      const check=async()=>{
        const page=await win.webContents.executeJavaScript(pageProbe(anchor.name));
        if(page.blocked)throw new Error('网页需要登录或验证，未继续录制');
        if(page.offline)throw new Error('页面显示主播已下播，已停止窗口录制');
        if(!page.identity)throw new Error('无法确认页面属于所选主播，未录制');
        return page.videos.find(v=>v.width>0&&v.ready>=2);
      };
      let playable;
      for(let i=0;i<15&&!playable;i++){if(ctx.stopped)throw new Error('用户已停止');await bounded(new Promise(resolve=>setTimeout(resolve,1000)));try{playable=await check();}catch(error){if(i>=4||/登录|验证|下播/.test(error.message))throw error;}}
      if(!playable)throw new Error('未取得可播放的网页视频；直播流录制不受影响');
      await win.webContents.executeJavaScript(`Promise.all(Array.from(document.querySelectorAll('video')).map(v=>{v.muted=true;return v.play().catch(()=>{});})).then(()=>null)`);
      if(ctx.stopped)throw new Error('用户已停止');
      const file=path.join(this.root,row.file);
      encoder=this.spawnEncoder(this.ffmpeg,encoderArgs(file),{stdio:['pipe','ignore','pipe']});
      // Never display ffmpeg stderr: it may contain page/stream identifiers.
      encoder.stderr?.on('data',()=>{});
      encoder.on('error',()=>finish(new Error('无法启动视频编码器')));
      encoder.stdin.on('error',()=>finish(new Error('视频编码输入中断')));
      encoderDone=new Promise(resolve=>encoder.on('close',code=>{encoderCode=code;resolve(code);if(row.status==='recording')finish(new Error('视频编码器提前退出'));}));
      const paint=(_event,_dirty,image)=>{latest=image;lastPaint=Date.now();};
      win.webContents.on('paint',paint);win.webContents.startPainting();win.webContents.invalidate();
      row.status='recording';row.startedAt=Date.now();this.save();
      tick=setInterval(()=>{
        if(blockedAt){if(Date.now()-blockedAt>3000)finish(new Error('编码速度不足，已停止以避免时间轴失真'));return;}
        if(!latest)return;
        try{row.frames++;if(!encoder.stdin.write(latest.toPNG())){blockedAt=Date.now();encoder.stdin.once('drain',()=>{blockedAt=0;});}}
        catch{finish(new Error('画面编码失败'));}
      },200);
      let checking=false;
      health=setInterval(async()=>{
        if(checking)return;checking=true;
        try{
          const video=await check();if(!video||video.paused)throw new Error('网页视频已停止播放');
          if(video.time!==videoTime){videoTime=video.time;videoProgress=Date.now();}
          if(Date.now()-videoProgress>10000||Date.now()-lastPaint>10000)throw new Error('网页画面停滞超过 10 秒，已停止');
          row.bytes=fs.existsSync(file)?fs.statSync(file).size:0;
          const disk=fs.statfsSync(this.root);
          if(disk.bavail*disk.bsize<2*1024**3)throw new Error('磁盘剩余不足 2 GB，已停止并保存');
          if(row.bytes>250*1024**2)finish('达到实验模式 250 MB 上限');
          this.save();
        }catch(error){finish(error);}finally{checking=false;}
      },2000);
      deadline=setTimeout(()=>finish('达到设定时长'),row.minutes*60000);
      const outcome=await Promise.race([finishSignal,ctx.canceled]);
      if(outcome instanceof Error)throw outcome;
      row.reason=typeof outcome==='string'?outcome:'手动停止';
    }catch(error){row.reason=ctx.stopped?'手动停止':(/ERR_|net::/.test(error.message)?'直播网页加载失败；未影响原直播流录制':error.message);if(!ctx.stopped)row.status='failed';}
    finally{
      clearInterval(tick);clearInterval(health);clearTimeout(deadline);
      const failed=row.status==='failed';row.status='saving';try{this.save();}catch{/* Cleanup must still run if the index cannot be written. */}
      if(win&&!win.isDestroyed())win.destroy();
      if(encoder){encoder.stdin.end();const timeout=setTimeout(()=>encoder.kill('SIGTERM'),10000);await encoderDone;clearTimeout(timeout);}
      const file=path.join(this.root,row.file);row.bytes=fs.existsSync(file)?fs.statSync(file).size:0;
      row.endedAt=Date.now();row.status=failed||encoderCode!==0||!row.frames?'failed':'completed';
      if(!row.frames&&!row.reason)row.reason='未生成有效画面';
      if(this.active===ctx)this.active=null;this.save();
    }
  }
}
module.exports={WindowRecorder,allowedRoom,pageProbe,encoderArgs,ACTIVE};
