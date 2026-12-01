import { useRef, useState } from 'react';
import { AnchorSessionActions } from './AnchorSessionActions';
import { api } from './api';
import type { AppState, LiveAudioState } from './types';
import { AudioSafetyIndicator } from './AudioSafetyIndicator';
import { useWindowRecording } from './useWindowRecording';

// Deliberately not the normal pages with a blur: names, media, tooltips and
// chat bodies are never mounted in this view, including portal-based drawers.
export function PrivacyView({state,audio,onAudio,onStopAudio,onExit,mini=false}:{state:AppState;audio:LiveAudioState;onAudio:(id:string)=>Promise<unknown>;onStopAudio:()=>Promise<unknown>;onExit:()=>void;mini?:boolean}) {
  const [busy,setBusy]=useState(false);const [error,setError]=useState(false);const lock=useRef(false);
  const {data:windowCapture,refresh:refreshWindowCapture}=useWindowRecording();
  const run=async(action:()=>Promise<unknown>)=>{if(lock.current)return;lock.current=true;setBusy(true);setError(false);try{await action();}catch{setError(true);}finally{lock.current=false;setBusy(false);}};
  const rows=[...state.anchors].sort((a,b)=>a.id.localeCompare(b.id));
  const listener=state.interaction.listening?String(state.interaction.listening_anchor_id||''):'';
  return <div className={`privacyView ${mini?'privacyMini':''}`} onKeyDown={event=>{if(mini&&event.key==='Escape')void window.liveRecorderDesktop?.closeMiniControls();}}>
    <header><div><strong>隐私展示已开启</strong><small>身份与内容已隐藏 · 后台任务继续</small></div><button onClick={onExit}>恢复展示</button></header>
    <div className="privacySummary">录制服务：{state.status.running?'运行中':'已停止'} · 声音：{audio.status==='playing'?'播放中':audio.status==='loading'?'连接中':'未播放'} · 弹幕：{state.interaction.listening?'已开启':'未开启'}</div>
    <div className="privacyRows">{rows.map((anchor,index)=><section key={anchor.id}><strong>主播 {String(index+1).padStart(2,'0')}</strong><AnchorSessionActions anchor={{...anchor,name:`主播 ${String(index+1).padStart(2,'0')}`}} state={state} audio={audio} listenerId={listener} pending={busy} onAudio={item=>void run(()=>audio.anchorId===item.id&&['playing','loading'].includes(audio.status)?onStopAudio():onAudio(item.id))} onChat={item=>void run(()=>api(listener===item.id?'/api/interaction/stop':'/api/interaction/start',listener===item.id?{}:{anchor_id:item.id}))}/></section>)}</div>
    <footer><button disabled={busy||!['playing','loading'].includes(audio.status)} onClick={()=>void run(onStopAudio)}>停止声音</button><button disabled={busy||!state.interaction.listening} onClick={()=>void run(()=>api('/api/interaction/stop',{}))}>停止监听</button><button disabled={busy} onClick={()=>void run(()=>api(state.status.running?'/api/stop':'/api/start',state.status.running?{}:{settings:state.settings}))}>{state.status.running?'停止录制并保存':'启动录制'}</button>{error&&<small role="status">操作未完成，请重试；隐私模式不展示详细错误。</small>}</footer>
    <small>仅隐藏本应用的展示，不静音、不加密文件，也不隐藏系统中的其他窗口。</small>
    <AudioSafetyIndicator/>
    {windowCapture.active&&<div><small>额外窗口录制进行中 · 静音画面</small><button disabled={busy} onClick={()=>void run(async()=>{await window.liveRecorderDesktop?.stopWindowRecording();await refreshWindowCapture();})}>停止窗口录制并保存</button></div>}
    {mini&&<button onClick={()=>void window.liveRecorderDesktop?.closeMiniControls()}>收起面板</button>}
  </div>;
}
