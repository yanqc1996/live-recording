import { useEffect, useState } from 'react';
import { Headphones, Radio } from 'lucide-react';
import { api } from './api';
import { anchorLiveUrl } from './components';
import type { AppState, LiveAudioState } from './types';
import { AudioSafetyIndicator } from './AudioSafetyIndicator';

export function MiniLiveSession({state, audio, pending, act}: {
  state: AppState; audio:LiveAudioState;pending:boolean;
  act:(action:()=>Promise<unknown>,audioCommand?:boolean)=>Promise<void>;
}) {
  const [chatOpen, setChatOpen] = useState(false);
  const [events, setEvents] = useState<any[]>([]);
  const [chatError, setChatError] = useState('');
  const listening = Boolean(state.interaction?.listening);
  const listener = state.anchors.find(a => a.id === state.interaction.listening_anchor_id) || state.anchors.find(a => anchorLiveUrl(a).replace(/\/$/,'') === String(state.interaction.room_url || '').replace(/\/$/,''));
  const listeningId = listening ? listener?.id || String(state.interaction.room_url || '') : '';
  const baseCursor = Number(state.interaction.listening_event_cursor || 0);
  useEffect(()=>{setChatOpen(Boolean(listeningId));},[listeningId]);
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
  const audioActive = ['playing','loading'].includes(audio.status);
  return <section className="miniLiveSession" aria-label="直播声音与弹幕">
    <div className="miniSessionLine"><Headphones size={12}/><span>{audioActive ? `${audio.status === 'loading' ? '连接中' : '声音'}：${state.anchors.find(a=>a.id===audio.anchorId)?.name || '主播'}` : '声音：未播放'}</span>{audioActive && <button onClick={() => act(() => window.liveRecorderDesktop!.controlLiveAudio({action:'stop'}))}>停止</button>}</div>
    <div className="miniSessionLine"><Radio size={12}/><span>{listening ? `弹幕：${listener?.name || '直播间'}` : '弹幕：未监听'}</span>{listening && <button disabled={pending} onClick={() => act(() => api('/api/interaction/stop',{}))}>停止</button>}</div>
    {audio.status==='error' && <div className="miniMessage failed">{audio.error}</div>}
    <details className="miniChat" open={chatOpen} onToggle={event => {setChatOpen(event.currentTarget.open);if(event.currentTarget.open){const more=event.currentTarget.closest('.miniSelectedActions')?.querySelector('details.miniMore') as HTMLDetailsElement|null;if(more)more.open=false;}}}><summary>最近弹幕{listening ? ' · 监听中' : ''}</summary><div className="miniChatFeed">{chatError ? <div className="miniMessage failed">{chatError}</div> : !listening ? '手动开启监听后显示消息' : events.length ? events.map((event,index)=><div key={index}><strong>{event.user?.nickname || (event.type==='error'?'异常':'系统')}</strong><span>{event.content || event.message}</span></div>) : '等待新消息…'}</div></details>
    <small>收起继续运行 · 只有点击播放才出声</small>
    <AudioSafetyIndicator/>
  </section>;
}
