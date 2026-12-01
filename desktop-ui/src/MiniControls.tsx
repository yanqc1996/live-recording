import { Fragment, useCallback, useEffect, useRef, useState } from 'react';
import { ExternalLink, LoaderCircle, Square, Star, Video, X } from 'lucide-react';
import { api } from './api';
import type { AppState } from './types';
import { anchorStatus, isWatchedAnchor, sortedAnchors } from './anchorStatus';
import { MiniLiveSession } from './MiniLiveSession';
import { useMiniAudio } from './useMiniAudio';
import { AnchorSessionActions } from './AnchorSessionActions';
import { anchorLiveUrl } from './components';
import { usePrivacy } from './usePrivacy';
import { PrivacyView } from './PrivacyView';

const emptyState: AppState = { anchors: [], settings: {}, status: {}, baidupan: {}, update: {}, interaction: {}, work_pull: {}, recordings: [], recording_groups: [] };

export function MiniControls() {
  const {privacy,setPrivacy}=usePrivacy();
  const menuPanel = new URLSearchParams(location.search).get('tray') === '1';
  const [state, setState] = useState<AppState>(emptyState);
  const [ready, setReady] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [expanded, setExpanded] = useState(menuPanel);
  const [query, setQuery] = useState('');
  const [selected, setSelected] = useState(() => localStorage.getItem('liveRecorderSelectedAnchor') || '');
  const [message, setMessage] = useState('');
  const [connectionError, setConnectionError] = useState('');
  const searchInput = useRef<HTMLInputElement>(null);
  const refreshing = useRef(false);
  const {audio,setAudio}=useMiniAudio();
  const [sessionPending,setSessionPending]=useState(false);
  const sessionLock=useRef(false);
  const refresh = useCallback(async () => {
    if (refreshing.current) return;
    refreshing.current = true;
    try { setState(await api<AppState>('/api/state')); setReady(true); setConnectionError(''); }
    catch (reason) { setConnectionError((reason as Error).message); }
    finally { refreshing.current = false; }
  }, []);
  useEffect(() => { void refresh(); const timer = window.setInterval(refresh, 2500); return () => window.clearInterval(timer); }, [refresh]);
  useEffect(() => { if (expanded) searchInput.current?.focus(); }, [expanded]);
  useEffect(() => {
    const sync = (event: StorageEvent) => { if (event.key === 'liveRecorderSelectedAnchor') setSelected(event.newValue || ''); };
    window.addEventListener('storage', sync);
    return () => window.removeEventListener('storage', sync);
  }, []);
  const running = Boolean(state.status?.running);
  const recording = Object.values(state.status?.room_states || {}).filter((item: any) => item?.state === 'recording').length;
  const toggle = async () => {
    setBusy(true); setError(''); setMessage('');
    try {
      await api(running ? '/api/stop' : '/api/start', running ? {} : { settings: state.settings });
      await refresh();
    } catch (reason) { setError((reason as Error).message); }
    finally { setBusy(false); }
  };
  const status = connectionError ? '连接中断 · 正在重连' : error ? '操作失败' : recording ? `${recording} 路录制中` : running ? '正在巡检' : '录制已停止';
  const watched = state.anchors.filter(isWatchedAnchor);
  const favorites = watched.filter(a => a.favorite);
  const countLabel = (anchors: typeof watched) => `${anchors.filter(a => anchorStatus(a, state).live).length}${anchors.some(a => ['待确认', '检测失败'].includes(anchorStatus(a, state).label)) ? '?' : ''}`;
  const liveCount = countLabel(watched);
  const expand = async () => {
    try { await window.liveRecorderDesktop?.setMiniExpanded(!expanded); setExpanded(!expanded); }
    catch (reason) { setError((reason as Error).message); }
  };
  const run = async (action: () => Promise<unknown>, success: string) => {
    setBusy(true); setError(''); setMessage('');
    try { await action(); setMessage(success); await refresh(); }
    catch (reason) { setError((reason as Error).message); }
    finally { setBusy(false); }
  };
  const anchors = sortedAnchors(state, query).filter(a => !menuPanel || isWatchedAnchor(a));
  const listener=state.interaction.listening ? state.anchors.find(a=>a.id===state.interaction.listening_anchor_id)||state.anchors.find(a=>anchorLiveUrl(a).replace(/\/$/,'')===String(state.interaction.room_url||'').replace(/\/$/,'')) : undefined;
  const sessionAct=async(action:()=>Promise<unknown>,audioCommand=false)=>{
    if(sessionLock.current)return;
    sessionLock.current=true;setSessionPending(true);setError('');
    try{await action();await refresh();}
    catch(reason){const message=(reason as Error).message.replace(/^Error invoking remote method 'audio:control': Error: /,'');if(audioCommand)setAudio(value=>({...value,status:'error',error:message}));else setError(message);}
    finally{sessionLock.current=false;setSessionPending(false);}
  };
  const selectedAnchor = state.anchors.find(anchor=>anchor.id===selected && (!menuPanel || isWatchedAnchor(anchor)));
  const selectedInfo = selectedAnchor ? anchorStatus(selectedAnchor,state) : undefined;
  if(privacy)return <PrivacyView mini state={state} audio={audio} onExit={()=>setPrivacy(false)} onAudio={id=>window.liveRecorderDesktop?.controlLiveAudio({action:'start',anchorId:id})||Promise.reject(new Error('Unavailable'))} onStopAudio={()=>window.liveRecorderDesktop?.controlLiveAudio({action:'stop'})||Promise.reject(new Error('Unavailable'))}/>;
  return <div className={`miniShell ${menuPanel ? 'menuPanel' : ''} ${expanded ? 'expanded' : ''}`} onKeyDown={event => { if (event.key === 'Escape') { if (menuPanel) void window.liveRecorderDesktop?.closeMiniControls(); else if (expanded) void expand(); } }}><div className={`miniBar ${recording ? 'recording' : running ? 'running' : ''}`} title={connectionError || error || status}>
    <div className="miniDrag"><span className="miniDot"/><div className="miniStatus"><strong>{status}</strong><span>{ready ? (menuPanel ? '点击外部即可收起' : running ? '自动录制服务运行中' : '展开选择主播与录制') : '正在连接…'}</span></div></div>
    {menuPanel ? <span className="miniLiveCount" title="★ 为特别关注开播人数；? 表示部分状态待确认">{connectionError || !ready ? '状态未知' : `${favorites.length ? `★${countLabel(favorites)} · ` : ''}播${liveCount}`}</span> : <button className="miniPrimary" onClick={expand} aria-expanded={expanded} title="选择主播，查看开播状态">开播 {liveCount} {expanded ? '▴' : '▾'}</button>}
    <button className="miniIcon" onClick={() => window.liveRecorderDesktop?.openMainWindow()} title="打开主界面"><ExternalLink size={15}/></button>
    <button className="miniIcon close" onClick={() => window.liveRecorderDesktop?.closeMiniControls()} title={menuPanel ? '收起面板' : '关闭悬浮条'}><X size={16}/></button>
  </div>{expanded && <div className="miniPanel">
    <input ref={searchInput} aria-label="搜索主播" placeholder="搜索主播或历史昵称" value={query} onChange={event => setQuery(event.target.value)}/>
    <div className="miniToolbar"><span>{menuPanel ? `关注 ${watched.length} 位 · 星标优先` : `${state.anchors.length} 位主播 · 点击名字选择`}</span><button disabled={busy || !ready || !!connectionError} onClick={() => run(() => api('/api/anchors/check-live', {}), '开播状态已更新')}>{busy ? '处理中…' : '刷新状态'}</button></div>
    <div className="miniAnchorList">{anchors.map((anchor, index) => {
      const info = anchorStatus(anchor, state);
      return <Fragment key={anchor.id}>{menuPanel && (index === 0 || !!anchors[index-1].favorite !== !!anchor.favorite) && <div className="miniSectionTitle">{anchor.favorite ? '★ 特别关注' : '其他监听'}</div>}<div className={`miniAnchor ${selected === anchor.id ? 'selected' : ''}`}>
        <button className="miniAnchorSelect" onClick={() => { setSelected(anchor.id); localStorage.setItem('liveRecorderSelectedAnchor', anchor.id); }} aria-pressed={selected === anchor.id}>
          <strong>{selected === anchor.id && <span className="miniCheck">✓ </span>}{anchor.name}</strong>
        </button>
        <div className="miniAnchorMeta"><small title={anchor.last_check_error || ''}>{info.checkedLabel} · {anchor.enabled_recording === false ? '未加入自动录制' : '自动录制'}</small><button className={`miniStar ${anchor.favorite ? 'starred' : ''}`} aria-label={`${anchor.favorite ? '取消特别关注' : '特别关注'} ${anchor.name}`} aria-pressed={!!anchor.favorite} disabled={busy || !!connectionError} onClick={() => run(() => api(`/api/anchors/${anchor.id}`, { favorite: !anchor.favorite }), anchor.favorite ? '已取消特别关注' : '已特别关注，不改变录制设置')}><Star size={14} fill={anchor.favorite ? 'currentColor' : 'none'}/></button></div>
        <AnchorSessionActions anchor={anchor} state={state} audio={audio} listenerId={listener?.id||''} pending={sessionPending} disconnected={!!connectionError} onAudio={item=>void sessionAct(async()=>{if(!window.liveRecorderDesktop)throw new Error('请在桌面应用中使用直播声音');await window.liveRecorderDesktop.controlLiveAudio(audio.anchorId===item.id&&['playing','loading'].includes(audio.status)?{action:'stop'}:{action:'start',anchorId:item.id});},true)} onChat={item=>void sessionAct(()=>api(listener?.id===item.id?'/api/interaction/stop':'/api/interaction/start',listener?.id===item.id?{}:{anchor_id:item.id}))}/>

      </div></Fragment>;
    })}{!anchors.length && <div className="miniEmpty">{!ready ? '正在读取主播状态…' : query ? '没有匹配的主播，试试其他名字' : menuPanel ? '暂无监听主播，请在主界面开启自动录制' : '还没有主播，请在主界面添加'}{query && <button onClick={() => setQuery('')}>清空搜索</button>}</div>}</div>
    <section className="miniSelectedActions" aria-label="所选主播操作"><div className="miniSelectedName" title={selectedAnchor?.name}>当前选择：{selectedAnchor?.name||'请先选择主播'}</div>
    <MiniLiveSession state={state} audio={audio} pending={sessionPending} act={sessionAct}/>
    <details className="miniMore" onToggle={event=>{if(event.currentTarget.open){const chat=event.currentTarget.parentElement?.querySelector('details.miniChat') as HTMLDetailsElement|null;if(chat)chat.open=false;}}}><summary>更多主播与录制操作</summary><div className="miniMoreContent"><button onClick={()=>setPrivacy(true)}>开启隐私展示</button>{selectedAnchor && selectedInfo && <div className="miniAnchorActions">
          <button disabled={busy || !selectedInfo.url} onClick={() => run(async () => { await window.liveRecorderDesktop?.openExternal(selectedInfo.url); }, '已打开直播间')}>打开直播间</button>
          <button disabled={busy || selectedInfo.recording} onClick={() => run(async () => {
            await api(`/api/anchors/${selectedAnchor.id}/use-recording`, {});
            if (!running) await api('/api/start', { settings: state.settings });
          }, '已加入自动录制；开播后自动录制')}>{selectedInfo.recording ? '正在录制' : '加入自动录制'}</button>
          <button disabled={busy} onClick={() => run(() => api(`/api/anchors/${selectedAnchor.id}/resolve`, {}), '该主播状态已更新')}>检查状态</button>
        </div>}
    <button className={`miniGlobal ${running ? 'stop' : ''}`} disabled={!ready || busy || !!connectionError} onClick={toggle}>
      {busy ? <LoaderCircle className="miniSpin" size={14}/> : running ? <Square size={14}/> : <Video size={14}/>}{running ? '停止全部录制并保存' : '启动自动录制服务'}
    </button>
    <small>全局操作会影响所有已加入自动录制的主播。</small></div></details></section>
    {(connectionError || error || message) && <div className={`miniMessage ${connectionError || error ? 'failed' : ''}`} role="status">{connectionError || error || message}</div>}
  </div>}</div>;
}
