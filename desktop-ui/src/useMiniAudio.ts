import { useEffect, useState } from 'react';
import type { LiveAudioState } from './types';

export function useMiniAudio() {
  const [audio,setAudio]=useState<LiveAudioState>({status:'idle',anchorId:''});
  useEffect(()=>{
    let alive=true;
    void window.liveRecorderDesktop?.getLiveAudioState().then(value=>{if(alive)setAudio(value);}).catch(()=>{});
    const remove=window.liveRecorderDesktop?.onLiveAudioState(value=>{if(alive)setAudio(value);});
    return()=>{alive=false;remove?.();};
  },[]);
  return {audio,setAudio};
}
