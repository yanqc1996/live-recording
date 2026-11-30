import { Headphones, Radio, Video } from 'lucide-react';
import { anchorStatus } from './anchorStatus';
import type { Anchor, AppState, LiveAudioState } from './types';

export function AnchorSessionActions({anchor,state,audio,listenerId,pending,disconnected,onAudio,onChat}:{
  anchor:Anchor;state:AppState;audio:LiveAudioState;listenerId:string;pending:boolean;disconnected?:boolean;
  onAudio:(anchor:Anchor)=>void;onChat:(anchor:Anchor)=>void;
}) {
  const info=anchorStatus(anchor,state);
  const playing=audio.anchorId===anchor.id&&['playing','loading'].includes(audio.status);
  const listening=listenerId===anchor.id;
  return <div className="anchorSessionActions" aria-label={`${anchor.name}的直播与会话状态`}>
    <span className={info.live?'sessionLive':''} title="开播检测，与录制和播放分别统计">{info.live?'直播中':info.label}</span>
    <span className={info.recording?'sessionRecording':''} title="本机音视频录制状态"><Video size={12}/>{info.recording?'录制中':'未录制'}</span>
    <button className={playing?'sessionActive':''} aria-label={`${playing?'停止声音':'听声音'} ${anchor.name}`} aria-pressed={playing} disabled={disconnected||pending||(!playing&&!info.live)} onClick={()=>onAudio(anchor)} title={playing?'停止此主播的声音，不影响录制':'播放此主播的声音；会切换当前播放器'}><Headphones size={12}/>{playing?audio.status==='loading'?'连接中':'声音中':'听声音'}</button>
    <button className={listening?'sessionActive':''} aria-label={`${listening?'停止弹幕':'监听弹幕'} ${anchor.name}`} aria-pressed={listening} disabled={disconnected||pending||(!listening&&!info.live)} onClick={()=>onChat(anchor)} title={listening?'停止手动弹幕监听，不影响自动录制':'监听此主播弹幕；会切换当前手动监听'}><Radio size={12}/>{listening?'监听中':'弹幕'}</button>
  </div>;
}
