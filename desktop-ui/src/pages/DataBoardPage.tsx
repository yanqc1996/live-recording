import { Alert, Badge, Button, Drawer, Group, Select, SimpleGrid, Text, TextInput } from '@mantine/core';
import { useMemo, useState } from 'react';
import { Empty, Panel, formatBytes } from '../components';
import { boardSessions, boardSummary, filterBoard, localDate } from '../dataBoard';
import { useBoardData } from '../useBoardData';
import { archivePresentation } from '../archivePresentation';
import { uploadTasks } from '../UploadTasksPanel';
import type { AppState } from '../types';

const durationText=(seconds:number|null)=>seconds==null?'暂无数据':`${Math.floor(seconds/3600)} 小时 ${Math.floor(seconds%3600/60)} 分`;
export function DataBoardPage({state,navigate}:{state:AppState;navigate:(page:string)=>void}) {
  const {data,error,loading,load}=useBoardData();
  const [start,setStart]=useState(localDate()); const [end,setEnd]=useState(localDate());
  const [anchor,setAnchor]=useState<string|null>(null);const [selected,setSelected]=useState<string|null>(null);const [limit,setLimit]=useState(30);
  const rows=useMemo(()=>boardSessions(data?.library||{},data?.chats||[],data?.evidence||[]),[data]);
  const invalid=!!(start&&end&&start>end);
  const filtered=invalid?[]:filterBoard(rows,start,end,anchor||'');const totals=boardSummary(filtered);
  const session=rows.find(row=>row.id===selected);
  const tasks=uploadTasks(state.baidupan);
  const preset=(days:number)=>{const from=new Date();from.setDate(from.getDate()-days+1);setStart(localDate(from));setEnd(localDate());setLimit(30);};
  const setDate=(value:string,setter:(value:string)=>void)=>{setter(value);setLimit(30);};
  return <div className="dataBoard">
    <Panel title="数据范围" actions={<Button size="xs" variant="light" loading={loading} onClick={()=>void load()}>刷新数据</Button>}>
      <Group mb="sm"><Button size="xs" variant="light" onClick={()=>preset(1)}>今天</Button><Button size="xs" variant="light" onClick={()=>preset(7)}>近 7 天</Button><Button size="xs" variant="subtle" onClick={()=>{setStart('');setEnd('');setLimit(30);}}>全部记录</Button></Group>
      <SimpleGrid cols={{base:1,sm:3}}><TextInput type="date" label="开始日期" value={start} onChange={e=>setDate(e.currentTarget.value,setStart)}/><TextInput type="date" label="结束日期" value={end} onChange={e=>setDate(e.currentTarget.value,setEnd)}/><Select label="主播" placeholder="全部主播" clearable searchable value={anchor} onChange={value=>{setAnchor(value);setLimit(30);}} data={Array.from(new Set<string>(rows.map(row=>row.anchor))).sort()}/></SimpleGrid>
      {invalid&&<Text c="red" size="sm" role="alert">开始日期不能晚于结束日期</Text>}
      <Text c="dimmed" size="xs" mt="sm">按场次开始日期筛选；每 30 秒刷新。{data?`最近更新 ${new Date(data.updatedAt).toLocaleTimeString()}`:'正在读取数据…'}</Text>
      {error&&<Alert color="orange" mt="sm" title="数据更新失败">{error}。{data?'以下保留上次成功读取的数据，请刷新重试。':'请刷新重试，尚未生成统计。'}</Alert>}
    </Panel>
    {data&&<><SimpleGrid cols={{base:2,md:4}} className="boardStats">
      <Stat label="录制场次" value={String(totals.recordings)} note={`另有 ${totals.sessions-totals.recordings} 场仅弹幕记录`}/>
      <Stat label="已知录制时长" value={durationText(totals.duration)} note={`${totals.unknownDuration} 场时长暂无数据`}/>
      <Stat label="当前本地录制文件" value={formatBytes(totals.bytes)} note="包含完整文件和保留的原始分段"/>
      <Stat label="已保存弹幕" value={`${totals.chats} 条`} note={`${totals.unknownChat} 场无弹幕归档，非 0 条`}/>
    </SimpleGrid>
    <Panel title="场次明细" badge={<Badge variant="light">{filtered.length} 场</Badge>}>
      <Text size="xs" c="dimmed" mb="sm">历史数据来自当前媒体库与本地弹幕归档；已删除且没有归档的旧场次无法还原。时长仅采用媒体检查结果，不用文件修改时间估算。</Text>
      <div className="list">{filtered.slice(0,limit).map(row=><div className="boardSession" key={row.id}><div className="grow"><Text fw={700}>{row.anchor}</Text><Text size="xs" c="dimmed">{new Date(row.started_at*1000).toLocaleString()} · {row.files.length?durationText(row.duration):'仅弹幕记录'}</Text><Text size="xs" c="dimmed">{row.files.length} 个本地文件 · {formatBytes(row.bytes)} · 弹幕 {row.chats.length?`${row.chats.reduce((n:number,c:any)=>n+c.count,0)} 条`:'暂无数据'}</Text><Group gap={6} mt={6}>{Array.from(new Set<string>(row.files.map((file:any)=>archivePresentation(file).cloud))).map(label=><Badge key={label} size="xs" variant="light">{label}</Badge>)}</Group></div><Button size="xs" variant="light" onClick={()=>setSelected(row.id)}>场次详情</Button></div>)}</div>
      {!filtered.length&&<Empty>当前范围没有场次，请调整日期或主播筛选</Empty>}
      {filtered.length>limit&&<Button mt="sm" variant="subtle" size="xs" onClick={()=>setLimit(n=>n+30)}>再显示 30 场</Button>}
    </Panel></>}
    <SimpleGrid cols={{base:1,md:2}}><Panel title="磁盘与本地空间"><Text fw={750}>录像磁盘剩余 {state.storage?.free_bytes!=null?formatBytes(state.storage.free_bytes):'暂无数据'}</Text><Text size="sm" mt="sm">媒体库全部文件 {data?formatBytes(data.library.total_size||0):'暂无数据'} · 弹幕 {data?formatBytes(data.chatBytes):'暂无数据'}</Text><Text size="xs" c="dimmed" mt="sm">此处为全局数据，不随日期和主播筛选。已上传不代表可立即安全清理；删除前仍须核对远端、本地文件和保留期。</Text><Button mt="sm" size="xs" variant="light" onClick={()=>navigate('library')}>管理媒体与归档</Button></Panel>
    <Panel title="上传与异常 · 当前全局"><Text size="sm">处理中 {tasks.filter(t=>t.active).length} 项 · 需处理 {tasks.filter(t=>t.error).length} 项 · 成功记录 {tasks.filter(t=>t.status==='success').length} 项</Text><Text size="xs" c="dimmed" mt="xs">成功记录并非本次网盘复核结果；不代表筛选范围内的上传数量。</Text>{tasks.filter(t=>t.error).slice(0,3).map(t=><Text key={t.id} size="xs" c="orange" mt="sm">{t.name}：{t.error}</Text>)}{Object.entries(state.status.room_states||{}).filter(([,r]:any)=>r.error||['missed','reconnecting'].includes(r.state)).map(([id,r]:any)=><Text key={id} size="xs" c="orange" mt="sm">{state.anchors.find(a=>a.id===id)?.name||'主播'}：{r.error||'录制需要检查'}</Text>)}<Button mt="sm" size="xs" variant="light" onClick={()=>navigate('record')}>查看当前录制</Button></Panel></SimpleGrid>
    <Drawer opened={!!session} onClose={()=>setSelected(null)} title="场次数据" position="right" size="lg">{session&&<><Text fw={750}>{session.anchor}</Text><Text size="sm" c="dimmed">{new Date(session.started_at*1000).toLocaleString()} · 时长 {durationText(session.duration)}</Text><Text size="xs" c="dimmed" mt="sm">结束时间与断线次数暂无可靠历史数据，不使用推算值。</Text><Text fw={700} mt="lg">音视频与归档</Text>{session.files.map((file:any)=>{const archive=archivePresentation(file);return <div className="boardFile" key={file.path}><Text size="sm" style={{overflowWrap:'anywhere'}}>{file.name}</Text><Text size="xs" c="dimmed">{formatBytes(file.size)} · {archive.cloud} · {archive.local}</Text></div>;})}{!session.files.length&&<Text size="sm" c="dimmed">无关联的本地音视频文件；可能仅监听，或录像已移走／清理。</Text>}<Text fw={700} mt="lg">弹幕采集</Text>{session.chats.map((chat:any)=><div className="boardFile" key={chat.id}><Text size="sm">{chat.count} 条 · {formatBytes(chat.bytes)} · {chat.state==='recording'?'采集中':chat.state==='completed'?'已结束':'曾中断'}</Text>{chat.last_error&&<Text size="xs" c="orange">{chat.last_error}</Text>}</div>)}{!session.chats.length&&<Text size="sm" c="dimmed">暂无弹幕归档，不等于本场没有弹幕。</Text>}<Button mt="lg" variant="light" onClick={()=>navigate('library')}>前往媒体与弹幕归档</Button></>}</Drawer>
  </div>;
}

function Stat({label,value,note}:{label:string;value:string;note:string}) {return <div className="taskCard"><Text size="xs" c="dimmed">{label}</Text><Text size="xl" fw={800} mt={6}>{value}</Text><Text size="xs" c="dimmed" mt={6}>{note}</Text></div>;}
