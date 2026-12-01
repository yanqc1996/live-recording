import { useCallback, useEffect, useRef, useState } from 'react';
import { api, audioStreamUrl } from './api';
import { anchorLiveUrl } from './components';
import type { Anchor, LiveAudioState } from './types';

// Only App mounts this owner. The menu panel sends commands, never plays audio.
export function useLiveAudio(anchors: Anchor[], selected: string, notify: (message: string, error?: boolean) => void) {
  const [session, setSession] = useState<LiveAudioState>({status:'idle',anchorId:''});
  const player = useRef<HTMLAudioElement | null>(null);
  const generation = useRef(0);
  const starting = useRef(false);
  const lastError = useRef('');
  const inputs = useRef({anchors,selected,notify}); inputs.current = {anchors,selected,notify};
  const clearAudio = useCallback(() => {
    generation.current++;
    if (player.current) { player.current.pause(); player.current.removeAttribute('src'); player.current.load(); player.current = null; }
    setSession({status:'idle',anchorId:''});
  }, []);
  const stopAudio = useCallback(async () => { clearAudio(); await api('/api/interaction/audio-stop', {}); }, [clearAudio]);
  const startAudio = useCallback(async (id?: string) => {
    if (starting.current) { inputs.current.notify('音频源正在连接，请稍后再试', true); return false; }
    const {anchors,selected,notify} = inputs.current;
    const anchor = anchors.find(a => a.id === (id || selected)) || (!id ? anchors.find(a => anchorLiveUrl(a)) : undefined);
    if (!anchor) { notify('请先选择有直播间地址的主播', true); return false; }
    starting.current = true;
    lastError.current = '';
    clearAudio();
    const request = generation.current;
    setSession({status:'loading',anchorId:anchor.id});
    try {
      await window.liveRecorderDesktop?.resumeAudio();
      await api('/api/interaction/audio-stop', {});
      const data = await api<any>('/api/interaction/audio-source', {anchor_id:anchor.id});
      if (request !== generation.current) return false;
      const audio = new Audio(audioStreamUrl(data.audio.stream_id));
      player.current = audio;
      const fail = () => {
        if (request !== generation.current) return;
        clearAudio();
        setSession({status:'error',anchorId:anchor.id,error:'直播音频已中断，请手动重试'});
        void api('/api/interaction/audio-stop', {}).catch(() => {});
      };
      audio.onerror = fail;
      audio.onended = fail;
      await audio.play();
      if (request !== generation.current) { audio.pause(); return false; }
      setSession({status:'playing',anchorId:anchor.id});
      notify(`${anchor.name}的直播声音已开始播放`);
      return true;
    } catch (reason) {
      if (request !== generation.current) return false;
      const error = (reason as Error).message;
      lastError.current = error;
      clearAudio(); setSession({status:'error',anchorId:anchor.id,error}); notify(error, true);
      void api('/api/interaction/audio-stop', {}).catch(() => {});
      return false;
    } finally { starting.current = false; }
  }, [clearAudio]);
  useEffect(() => { void window.liveRecorderDesktop?.publishLiveAudioState(session).catch(() => {}); }, [session]);
  useEffect(()=>window.liveRecorderDesktop?.onAudioRouteChanged?.(()=>{
    // Owner-level protection remains mounted in privacy mode and on every page.
    if(typeof document!=='undefined')document.querySelectorAll<HTMLMediaElement>('audio,video').forEach(media=>media.pause());
    clearAudio();
    setSession({status:'error',anchorId:'',error:'声音输出发生变化，已停止播放；请手动点击播放。录制继续运行。'});
    void api('/api/interaction/audio-stop',{}).catch(()=>{});
    inputs.current.notify('声音输出发生变化，已停止播放；后台录制不受影响');
  }),[clearAudio]);
  useEffect(() => window.liveRecorderDesktop?.onLiveAudioCommand(async command => {
    if (command.action === 'stop') await stopAudio();
    else if (!await startAudio(command.anchorId)) throw new Error(lastError.current || '音频请求已取消或正在连接，请稍后重试');
  }), [startAudio,stopAudio]);
  useEffect(() => () => { generation.current++; player.current?.pause(); player.current?.removeAttribute('src'); }, []);
  const startFromUi = useCallback(async (id?: string) => { await startAudio(id); }, [startAudio]);
  return { clearAudio, startAudio: startFromUi, stopAudio, liveAudioState:session,
    quickAudioUrl: session.status === 'playing' ? 'active' : '',
    quickAudioAnchorId: session.anchorId };
}
