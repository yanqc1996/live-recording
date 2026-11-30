import { Button, Group, Text } from '@mantine/core';
import { boardSessions, boardSummary, filterBoard, localDate } from './dataBoard';
import { useBoardData } from './useBoardData';

export function TodaySummary({open}:{open:()=>void}) {
  const {data,error,loading}=useBoardData();
  const today=localDate();
  const totals=data?boardSummary(filterBoard(boardSessions(data.library,data.chats,data.evidence),today,today,'')):null;
  return <Group className="todaySummary" justify="space-between"><div><Text fw={650} size="sm">今日摘要</Text><Text size="xs" c="dimmed">{error?'摘要更新失败，请进入看板重试':loading?'正在读取…':totals?`${totals.recordings} 场本地录制 · 已保存 ${totals.chats} 条弹幕`:'暂无数据'}</Text></div><Button size="xs" variant="subtle" onClick={open}>查看数据看板</Button></Group>;
}
