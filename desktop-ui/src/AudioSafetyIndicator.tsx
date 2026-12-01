import { useEffect, useState } from 'react';
export function AudioSafetyIndicator() {
  const [status,setStatus]=useState<{audioGuard:boolean;audioProtected?:boolean}>();
  useEffect(()=>{
    let alive=true;
    const update=()=>void window.liveRecorderDesktop?.getQuickStatus?.().then(value=>{if(alive)setStatus(value);}).catch(()=>{});
    update();const timer=setInterval(update,5000);
    const remove=window.liveRecorderDesktop?.onAudioRouteChanged?.(update);
    return()=>{alive=false;clearInterval(timer);remove?.();};
  },[]);
  if(!window.liveRecorderDesktop)return null;
  return <small className="audioSafetyIndicator" role="status">{status?.audioProtected?'输出变化已保护停止 · 请手动重新播放':status?.audioGuard?'耳机／输出切换保护就绪':'输出保护未就绪 · 请勿播放声音'}</small>;
}
