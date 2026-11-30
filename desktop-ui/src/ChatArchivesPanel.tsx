import { Badge, Button, Drawer, Group, Text, TextInput } from '@mantine/core';
import { useEffect, useRef, useState } from 'react';
import { api } from './api';
import { Panel, formatBytes } from './components';

export function ChatArchivesPanel() {
  const [sessions,setSessions] = useState<any[]>([]);
  const [bytes,setBytes] = useState(0);
  const [filter,setFilter] = useState('');
  const [selected,setSelected] = useState<any>();
  const [query,setQuery] = useState('');
  const [messages,setMessages] = useState<any[]>([]);
  const [cursor,setCursor] = useState(0);
  const [more,setMore] = useState(false);
  const [busy,setBusy] = useState(false);
  const [error,setError] = useState('');
  const [expanded,setExpanded] = useState(false);
  const generation = useRef(0);
  const load = async () => {
    try { const data=await api<any>('/api/chat-archives');setSessions(data.sessions||[]);setBytes(data.total_bytes||0);setError(''); }
    catch(reason){setError((reason as Error).message);}
  };
  useEffect(()=>{void load();},[]);
  const fetchMessages = async (id:string, keyword:string, next=0, request=generation.current) => {
    setBusy(true);
    try {
      const data=await api<any>(`/api/chat-archives/${id}?${new URLSearchParams({query:keyword,cursor:String(next)})}`);
      if(request!==generation.current)return;
      setMessages(items=>next?[...items,...data.messages]:data.messages||[]);
      setCursor(data.next_cursor||0);setMore(!!data.has_more);setError('');
    } catch(reason){if(request===generation.current)setError((reason as Error).message);}
    finally{if(request===generation.current)setBusy(false);}
  };
  useEffect(()=>{
    const request=++generation.current;setMessages([]);setMore(false);
    if(!selected)return;
    const timer=window.setTimeout(()=>void fetchMessages(selected.id,query,0,request),200);
    return()=>window.clearTimeout(timer);
  },[selected?.id,query]);
  const filtered=sessions.filter(s=>`${s.anchor} ${new Date(s.started_at*1000).toLocaleDateString()} ${s.recording_file||''}`.toLowerCase().includes(filter.toLowerCase()));
  return <Panel title="本地弹幕归档" badge={<Text size="xs" c="dimmed">{sessions.length} 场 · {formatBytes(bytes)}</Text>} actions={<Button size="xs" variant="subtle" onClick={()=>void load()}>刷新弹幕归档</Button>}>
    <Text size="xs" c="dimmed" mb="sm">按连续录制或监听会话分场保存，仅含接收时刻、昵称和文字。只保存在本机，不随视频清理或上传；断线期间可能缺失。</Text>
    <TextInput aria-label="筛选弹幕场次" placeholder="搜索主播、日期或录像文件名" value={filter} onChange={event=>setFilter(event.currentTarget.value)} mb="sm"/>
    {error&&!selected&&<Text size="sm" c="red">{error}</Text>}
    <div className="list">{(expanded?filtered:filtered.slice(0,5)).map(session=><div className="anchorItem" key={session.id}><div className="grow"><Text fw={650}>{session.anchor}</Text><Text size="xs" c="dimmed">{new Date(session.started_at*1000).toLocaleString()} · {session.count} 条 · {formatBytes(session.bytes)}</Text><Text size="xs" c="dimmed">{session.source==='recording'?'随录制保存':'手动监听'}{session.recording_file?` · ${session.recording_file}`:''}</Text></div><Badge size="xs" color={session.state==='recording'?'green':session.state==='completed'?'gray':'orange'}>{session.state==='recording'?'保存中':session.state==='completed'?'已结束':'曾中断'}</Badge><Button size="xs" variant="light" onClick={()=>{setQuery('');setError('');setSelected(session);}}>查看弹幕</Button></div>)}{!filtered.length&&<Text size="sm" c="dimmed">{filter?'没有匹配场次':'暂无弹幕归档；升级后录制或手动监听时开始保存。'}</Text>}</div>
    {filtered.length>5&&<Button size="xs" variant="subtle" mt="sm" onClick={()=>setExpanded(!expanded)}>{expanded?'收起场次':`显示全部 ${filtered.length} 场`}</Button>}
    <Drawer opened={!!selected} onClose={()=>{generation.current++;setSelected(undefined);}} position="right" size="md" title="本场弹幕">
      <Text fw={750}>{selected?.anchor}</Text><Text size="xs" c="dimmed" mb="sm">{selected&&new Date(selected.started_at*1000).toLocaleString()} · {selected?.note}</Text>
      {selected?.last_error&&<Text size="xs" c="orange">监听异常：{selected.last_error}</Text>}
      <Group mb="sm"><TextInput flex={1} aria-label="搜索本场弹幕" placeholder="搜索昵称或弹幕内容" value={query} onChange={event=>setQuery(event.currentTarget.value)}/><Button size="xs" loading={busy} onClick={()=>selected&&void fetchMessages(selected.id,query)}>刷新</Button></Group>
      {error&&<Text size="sm" c="red">{error}</Text>}
      <div className="archiveChatMessages">{messages.map((message,index)=><div key={index}><Text size="xs" c="dimmed">+{Math.floor(message.elapsed/60)}:{String(Math.floor(message.elapsed%60)).padStart(2,'0')} · {new Date(message.time*1000).toLocaleTimeString()} · {message.nickname}</Text><Text size="sm">{message.content}</Text></div>)}</div>
      {!busy&&!messages.length&&<Text size="sm" c="dimmed">{query?'没有匹配弹幕':'本场尚未收到文字弹幕，或消息未能保存。'}</Text>}
      {more&&<Button variant="light" mt="sm" loading={busy} onClick={()=>selected&&void fetchMessages(selected.id,query,cursor)}>加载更多弹幕</Button>}
    </Drawer>
  </Panel>;
}
