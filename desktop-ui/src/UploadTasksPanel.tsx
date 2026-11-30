import { Badge, Button, Group, Progress, Text } from '@mantine/core';
import { CloudUpload } from 'lucide-react';
import { useState } from 'react';
import { api } from './api';
import { formatBytes } from './components';

export function uploadTasks(data: any): any[] {
  if (Array.isArray(data?.tasks)) return data.tasks;
  return (data?.queue || []).map((item: any) => {
    const progress = data.progresses?.find((p: any) => p.item_id === item.id);
    return { ...item, name: item.record_name, active: ['pending', 'uploading'].includes(item.status),
      phase: progress?.stage || ({pending:'等待上传',uploading:'正在上传',success:'有上传成功记录',failed:'上传失败',paused:'上传已暂停',cancelled:'已取消'} as any)[item.status],
      percent: progress?.percent, speed_bps: progress?.speed_bps, eta_seconds: progress?.eta_seconds };
  });
}

export function UploadTasksPanel({ data, refresh, notify }: { data: any; refresh: () => Promise<void>; notify: (m: string, error?: boolean) => void }) {
  const [expanded, setExpanded] = useState(false);
  const [busy, setBusy] = useState('');
  const tasks = uploadTasks(data);
  const active = tasks.filter(t => t.active);
  const errors = tasks.filter(t => t.error);
  const important = tasks.filter(t => t.active || t.error || t.status === 'paused');
  const prioritized = [...important, ...tasks.filter(task => !important.includes(task))];
  const visible = expanded ? prioritized : prioritized.slice(0, 5);
  const act = async (task: any, action: string) => {
    if (busy) return;
    setBusy(task.id);
    try { await api(`/api/baidupan/${task.id}/${action}`, {}); await refresh(); notify(action === 'retry' ? '已重新排队，上传后会重新复核' : action === 'pause' ? '上传已暂停' : '任务已取消'); }
    catch (e) { notify((e as Error).message, true); } finally { setBusy(''); }
  };
  return <div className="taskCard uploadTasksPanel">
    <Group justify="space-between" wrap="nowrap"><Group gap="sm"><CloudUpload size={19}/><div><Text fw={750}>上传、复核与本地清理</Text><Text size="xs" c="dimmed">{active.length ? `${active.length} 项处理中` : '没有正在运行的上传'}{errors.length ? ` · ${errors.length} 项需处理` : ''}</Text></div></Group><Badge color={errors.length ? 'orange' : active.length ? 'blue' : 'gray'} variant="light">{errors.length ? '需处理' : active.length ? '处理中' : '空闲'}</Badge></Group>
    {data?.config?.paused && <Text size="xs" c="orange" mt="xs">后台上传已暂停；等待任务不会自动开始。</Text>}
    {data?.cleanup_pending > 0 && <Text size="xs" c="dimmed" mt="xs">{data.cleanup_pending} 项本地保留计划 · 待复核 {data.cleanup_needs_verification || 0} 项</Text>}
    {visible.map(task => <section className="uploadTaskItem" key={task.id}>
      <Text size="sm" fw={600} truncate title={task.name}>{task.name || '录像文件'}</Text>
      <Text size="xs" c={task.error ? 'orange' : 'dimmed'} mt={4}>{task.phase}</Text>
      {task.active && task.percent != null && <><Progress value={Number(task.percent) || 0} size="xs" mt={7}/><Text size="xs" c="dimmed" mt={4}>{Math.round(Number(task.percent) || 0)}%{task.speed_bps > 0 ? ` · ${formatBytes(task.speed_bps)}/秒` : ''}{task.eta_seconds > 0 ? ` · 预计剩余 ${Math.ceil(task.eta_seconds / 60)} 分钟` : ''}</Text></>}
      {task.cleanup_due_at > Date.now()/1000 && <Text size="xs" c="dimmed" mt={4}>本地保留至 {new Date(task.cleanup_due_at*1000).toLocaleString()}</Text>}
      {task.error && <Text size="xs" c="orange" mt={4} className="uploadTaskError">{task.error}。本地文件不会因这次失败被清理。</Text>}
      <Group gap="xs" mt={6}>
        {['paused','failed','cancelled'].includes(task.status) && <Button size="compact-xs" variant="light" loading={busy===task.id} disabled={!!busy&&busy!==task.id} onClick={()=>void act(task,'retry')}>继续／重试</Button>}
        {['pending','uploading'].includes(task.status) && <Button size="compact-xs" variant="subtle" disabled={!!busy} onClick={()=>void act(task,'pause')}>暂停</Button>}
        {['pending','uploading','paused','failed'].includes(task.status) && <Button size="compact-xs" variant="subtle" color="red" disabled={!!busy} onClick={()=>void act(task,'cancel')}>取消</Button>}
      </Group>
    </section>)}
    {tasks.length > 5 && <Button mt="sm" size="compact-xs" variant="subtle" onClick={()=>setExpanded(!expanded)}>{expanded ? '收起历史任务' : `查看全部 ${tasks.length} 项`}</Button>}
    <Text size="xs" c="dimmed" mt="sm">上传完成不等于已清理；只有网盘复核通过、本地未变化且保留期结束后才允许清理。</Text>
  </div>;
}
