import { Button, Group, Text } from '@mantine/core';
import { useRef, useState } from 'react';
import { api } from './api';

export function RecordingFailures({data,refresh,notify}:{data:any;refresh:()=>Promise<void>;notify:(message:string,error?:boolean)=>void}) {
  const tasks=(data?.tasks||[]).filter((task:any)=>task.status==='failed');
  const count=data?.failed??tasks.length;
  const [expanded,setExpanded]=useState(false);
  const [busy,setBusy]=useState('');
  const pending=useRef(false);
  if(!count)return null;
  const act=async(id:string,clear=false)=>{
    if(pending.current)return;
    if(id==='all'&&!confirm(`清除全部 ${count} 条整理失败记录？只移除任务记录，不删除录像、弹幕或网盘文件。清除后不能从这些记录重试。`))return;
    pending.current=true;setBusy(id);
    try{
      if(clear){const result=await api<any>('/api/recording-tasks/clear-failed',id==='all'?{all:true}:{task_id:id});notify(`已清除 ${result.cleared} 条失败记录，媒体文件未删除`);}
      else{await api('/api/recording-tasks/retry',{task_id:id});notify('已重新加入整理队列');}
      await refresh();
    }catch(error){notify((error as Error).message,true);}
    finally{pending.current=false;setBusy('');}
  };
  return <section className="recordingFailures" aria-label="整理失败记录">
    <Group justify="space-between" mb="xs"><Text size="sm" fw={700}>整理失败 · {count} 条</Text><Button size="compact-xs" color="gray" variant="subtle" loading={busy==='all'} disabled={!!busy&&busy!=='all'} onClick={()=>void act('all',true)}>清除全部失败记录</Button></Group>
    <Text size="xs" c="dimmed" mb="sm">失败记录不会定时自动清除。文件已移走或清理后，可只清除记录；清除不会删除媒体，也不会取消上传。</Text>
    {(expanded?tasks:tasks.slice(0,3)).map((task:any)=><div className="recordingFailure" key={task.id}><div className="grow"><Text size="sm" c="red">{task.payload?.candidate?.record_name||'录像'} · 整理失败</Text><Text size="xs" c="dimmed">{task.error}</Text></div><Group gap={4}><Button size="compact-xs" disabled={!!busy} onClick={()=>void act(task.id)}>重试整理</Button><Button size="compact-xs" color="gray" variant="subtle" disabled={!!busy} onClick={()=>void act(task.id,true)}>清除记录</Button></Group></div>)}
    {tasks.length>3&&<Button size="compact-xs" variant="subtle" onClick={()=>setExpanded(!expanded)}>{expanded?'收起失败记录':`展开 ${tasks.length} 条失败记录`}</Button>}
    {count>tasks.length&&<Text size="xs" c="dimmed">当前显示最近任务中的 {tasks.length} 条失败记录；全部清除会包含更早的失败记录。</Text>}
  </section>;
}
