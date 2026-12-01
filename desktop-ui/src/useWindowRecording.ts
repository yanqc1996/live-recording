import { useCallback, useEffect, useState } from 'react';
import type { WindowRecordingState } from './types';
export function useWindowRecording(){
  const [data,setData]=useState<WindowRecordingState>({active:null,records:[]});
  const [error,setError]=useState('');
  const supported=!!window.liveRecorderDesktop?.getWindowRecording;
  const refresh=useCallback(async()=>{try{const next=await window.liveRecorderDesktop?.getWindowRecording?.();if(next)setData(next);setError('');}catch{setError('窗口录制状态读取失败，请重试');}},[]);
  useEffect(()=>{if(!supported)return;void refresh();const timer=setInterval(refresh,1500);return()=>clearInterval(timer);},[refresh,supported]);
  return {data,setData,error,refresh,supported};
}
