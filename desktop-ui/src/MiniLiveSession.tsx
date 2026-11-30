import { useEffect, useState } from 'react';
import { Headphones, Radio } from 'lucide-react';
import { api } from './api';
import { anchorStatus } from './anchorStatus';
import { anchorLiveUrl } from './components';
import type { Anchor, AppState, LiveAudioState } from './types';

export function MiniLiveSession({state, selected, refresh, report, disconnected}: {
  state: AppState; selected?: Anchor; refresh:()=>Promise<void>; report:(text:string)=>void; disconnected:boolean;
}) {
  const [audio, setAudio] = useState<LiveAudioState>({status:'idle',anchorId:''});
  const [pending, setPending] = useState(false);
  const [chatOpen, setChatOpen] = useState(false);
  const [events, setEvents] = useState<any[]>([]);
  const [chatError, setChatError] = useState('');
  useEffect(() => {
    let alive = true;
    void window.liveRecorderDesktop?.getLiveAudioState().then(value => { if (alive) setAudio(value); }).catch(() => {});
    const remove = window.liveRecorderDesktop?.onLiveAudioState(value => { if (alive) setAudio(value); });
    return () => { alive = false; remove?.(); };
  }, []);
  const listening = Boolean(state.interaction?.listening);
  const listener = state.anchors.find(a => a.id === state.interaction.listening_anchor_id) || state.anchors.find(a => anchorLiveUrl(a).replace(/\/$/,'') === String(state.interaction.room_url || '').replace(/\/$/,''));
  const listeningId = listening ? listener?.id || String(state.interaction.room_url || '') : '';
  const baseCursor = Number(state.interaction.listening_event_cursor || 0);
  useEffect(() => {
    setEvents([]); setChatError('');
    if (!chatOpen || !listeningId) return;
    let alive = true, fetching = false, cursor = baseCursor;
    const poll = async () => {
      if (fetching) return;
      fetching = true;
      try {
        const data = await api<any>(`/api/interaction/events?cursor=${cursor}`);
        if (!alive) return;
        cursor = Number(data.cursor || cursor);
        setEvents(items => [...items, ...(data.events || []).filter((event:any) => ['chat','system','error'].includes(event.type))].slice(-30));
        setChatError('');
      } catch (error) { if (alive) setChatError((error as Error).message); }
      finally { fetching = false; }
    };
    void poll(); const timer = window.setInterval(poll, 1500);
    return () => { alive = false; window.clearInterval(timer); };
  }, [chatOpen,listeningId,baseCursor]);
  const act = async (action:()=>Promise<unknown>, audioCommand=false) => {
    setPending(true); report('');
    try { await action(); await refresh(); }
    catch (error) {
      // Main owner publishes the precise playback error; don't also show the
      // Electron IPC wrapper as a second, misleading failure.
      const message=(error as Error).message.replace(/^Error invoking remote method 'audio:control': Error: /,'');
      if(audioCommand)setAudio(value=>({...value,status:'error',error:message}));
      else report(message);
    }
    finally { setPending(false); }
  };
  const live = selected ? anchorStatus(selected,state).live : false;
  const audioActive = ['playing','loading'].includes(audio.status);
  const sameAudio = audioActive && selected?.id === audio.anchorId;
  const sameListener = listening && selected?.id === listener?.id;
  return <section className="miniLiveSession" aria-label="直播声音与弹幕">
    <div className="miniAnchorActions miniLiveActions">
      <button disabled={disconnected || (!sameAudio && (pending || !live || !window.liveRecorderDesktop))} onClick={() => act(async () => {
        if (!window.liveRecorderDesktop) throw new Error('请在桌面应用中使用直播声音');
        await window.liveRecorderDesktop.controlLiveAudio(sameAudio ? {action:'stop'} : {action:'start',anchorId:selected?.id});
      }, true)}><Headphones size={13}/>{sameAudio ? '停止声音' : audioActive ? '切换声音' : '听声音'}</button>
      <button disabled={disconnected || pending || (!sameListener && !live)} onClick={() => act(async () => {
        await api(sameListener ? '/api/interaction/stop' : '/api/interaction/start', sameListener ? {} : {anchor_id:selected?.id});
        if (!sameListener) setChatOpen(true);
      })}><Radio size={13}/>{sameListener ? '停止监听' : listening ? '切换弹幕' : '监听弹幕'}</button>
    </div>
    <div className="miniSessionLine"><Headphones size={12}/><span>{audioActive ? `${audio.status === 'loading' ? '连接中' : '声音'}：${state.anchors.find(a=>a.id===audio.anchorId)?.name || '主播'}` : '声音：未播放'}</span>{audioActive && <button onClick={() => act(() => window.liveRecorderDesktop!.controlLiveAudio({action:'stop'}))}>停止</button>}</div>
    <div className="miniSessionLine"><Radio size={12}/><span>{listening ? `弹幕：${listener?.name || '直播间'}` : '弹幕：未监听'}</span>{listening && <button disabled={pending} onClick={() => act(() => api('/api/interaction/stop',{}))}>停止</button>}</div>
    {audio.status==='error' && <div className="miniMessage failed">{audio.error}</div>}
    <details className="miniChat" open={chatOpen} onToggle={event => setChatOpen(event.currentTarget.open)}><summary>最近弹幕{listening ? ' · 监听中' : ''}</summary><div className="miniChatFeed">{chatError ? <div className="miniMessage failed">{chatError}</div> : !listening ? '手动开启监听后显示消息' : events.length ? events.map((event,index)=><div key={index}><strong>{event.user?.nickname || (event.type==='error'?'异常':'系统')}</strong><span>{event.content || event.message}</span></div>) : '等待新消息…'}</div></details>
    <small>收起继续运行 · 只有点击播放才出声</small>
  </section>;
}
