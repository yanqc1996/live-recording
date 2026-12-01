import { Badge, Button, Group, Select, Text } from '@mantine/core';
import { useRef, useState } from 'react';
import { Panel, formatBytes } from './components';
import { anchorStatus } from './anchorStatus';
import { useWindowRecording } from './useWindowRecording';
import type { AppState, WindowRecordingState } from './types';
const labels:Record<string,string>={starting:'加载网页中',recording:'静音画面录制中',saving:'正在保存',completed:'已保存',failed:'未完成',interrupted:'曾中断'};
export function WindowRecordingPanel({state}:{state:AppState}){
  const {data,setData,error,refresh,supported}=useWindowRecording();
  const [anchorId,setAnchorId]=useState<string|null>(null);const [minutes,setMinutes]=useState<string|null>('5');
  const [busy,setBusy]=useState(false);const [operationError,setOperationError]=useState('');const locked=useRef(false);
  const [expanded,setExpanded]=useState(false);
  const anchor=state.anchors.find(a=>a.id===anchorId);
  const run=async(fn:()=>Promise<WindowRecordingState>)=>{if(locked.current)return;locked.current=true;setBusy(true);setOperationError('');try{setData(await fn());}catch(reason){setOperationError((reason as Error).message.replace(/^Error invoking remote method '[^']+': Error: /,''));}finally{locked.current=false;setBusy(false);}};
  return <Panel title="窗口录制 · 实验" badge={<Badge color="orange" variant="light">额外功能 · 无音轨</Badge>}>
    <Text size="sm" c="dimmed">录制隐藏网页的画面与网页实际显示的弹幕，1280×720、约 5 帧/秒，无音轨。与原直播流录制独立，可同时运行，不改变自动录制设置。</Text>
    <Group mt="sm" align="end"><Select label="选择主播" placeholder="手动选择要测试的主播" data={state.anchors.filter(a=>a.live_url).map(a=>({value:a.id,label:a.name}))} value={anchorId} onChange={setAnchorId} disabled={!!data.active||busy} searchable flex={1}/><Select label="最长录制" w={130} data={[{value:'1',label:'1 分钟'},{value:'5',label:'5 分钟'},{value:'15',label:'15 分钟'}]} value={minutes} onChange={setMinutes} disabled={!!data.active||busy}/></Group>
    <Text size="xs" c="dimmed" mt="xs">单任务上限 250 MB，磁盘不足 2 GB 自动停止。网页需登录／验证或无法确认主播时停止；不保证页面一定显示弹幕。仅手动开启，退出或更新后不会自动恢复。</Text>
    <Group mt="sm"><Button size="xs" color="orange" disabled={!supported||!anchor||!anchorStatus(anchor,state).live||!!data.active||busy} onClick={()=>void run(()=>window.liveRecorderDesktop!.startWindowRecording({anchorId:anchor!.id,minutes:Number(minutes)}))}>开始额外窗口录制</Button><Button size="xs" variant="light" color="red" disabled={!supported||!data.active||busy} loading={busy} onClick={()=>void run(()=>window.liveRecorderDesktop!.stopWindowRecording())}>停止窗口录制并保存</Button><Button size="xs" variant="subtle" onClick={()=>void refresh()}>刷新记录</Button></Group>
    {!supported&&<Text size="xs" c="orange" mt="sm">请使用包含此功能的新版桌面应用。</Text>}
    {anchor&&!anchorStatus(anchor,state).live&&!data.active&&<Text size="xs" c="dimmed" mt="sm">当前尚未确认这位主播开播，请先刷新开播状态。</Text>}
    {(operationError||error)&&<Text role="alert" size="sm" c="red" mt="sm">{operationError||error}</Text>}
    {data.active&&<Text role="status" size="sm" mt="sm">{data.active.name} · {labels[data.active.status]||data.active.status} · {data.active.frames} 帧 · {formatBytes(data.active.bytes)}</Text>}
    <div className="list">{(expanded?data.records:data.records.slice(0,3)).map(row=><div className="boardSession" key={row.id}><div className="grow"><Text size="sm" fw={650}>{row.name} · {labels[row.status]||row.status}</Text><Text size="xs" c="dimmed">{new Date(row.createdAt).toLocaleString()} · {formatBytes(row.bytes)} · 静音窗口画面</Text>{row.reason&&<Text size="xs" c={row.status==='failed'?'orange':'dimmed'}>{row.reason}</Text>}</div><Button size="compact-xs" variant="subtle" disabled={!row.bytes||['starting','recording','saving'].includes(row.status)} onClick={()=>window.liveRecorderDesktop?.showWindowRecording(row.id).catch(()=>setOperationError('文件可能已移走，请刷新记录'))}>显示文件</Button></div>)}</div>
    {data.records.length>3&&<Button size="compact-xs" variant="subtle" onClick={()=>setExpanded(!expanded)}>{expanded?'收起记录':`查看 ${data.records.length} 条记录`}</Button>}
    <Text size="xs" c="dimmed" mt="sm">窗口录像单独保存在本机，不进入原录像的自动上传与清理。失败可能保留不完整片段；当前为低帧率实验，不用于准确时长统计。</Text>
  </Panel>;
}
