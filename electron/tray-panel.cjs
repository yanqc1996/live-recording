// Pure helpers shared by the native menu-bar panel and its regression tests.
function panelBounds(icon, area) {
  const width = Math.min(336, area.width);
  const height = Math.min(540, area.height);
  return { width, height,
    x: Math.round(Math.max(area.x, Math.min(icon.x + icon.width / 2 - width / 2, area.x + area.width - width))),
    y: Math.round(Math.max(area.y, Math.min(icon.y + icon.height + 6, area.y + area.height - height))) };
}

function liveSummary(state, now = Date.now() / 1000) {
  if (!state) return { title: ' 断连', tooltip: 'Live Studio · 服务连接中断' };
  const anchors = (state.anchors || []).filter(a => a.enabled_recording !== false || a.favorite === true);
  const rooms = state.status?.room_states || {};
  const recording = a => state.status?.running && rooms[a.id]?.state === 'recording';
  const live = a => recording(a) || (a.last_resolved_at > 0 && now - a.last_resolved_at < 180 && a.last_live_status === 'live');
  const unknown = a => !recording(a) && (!a.last_resolved_at || now - a.last_resolved_at >= 180 || !['live', 'offline'].includes(a.last_live_status));
  const favorites = anchors.filter(a => a.favorite === true);
  const count = list => `${list.filter(live).length}${list.some(unknown) ? '?' : ''}`;
  return { title: ` ${favorites.length ? `★${count(favorites)} · ` : ''}播${count(anchors)}${state.status?.running ? '' : ' · 录停'}`,
    tooltip: `Live Studio · 特别关注 ${favorites.filter(live).length}/${favorites.length} 位开播 · 监听或星标 ${anchors.filter(live).length}/${anchors.length} 位开播${anchors.some(unknown) ? ' · ? 表示部分状态待确认' : ''}${state.status?.running ? '' : ' · 自动录制服务已停止'} · 点击查看` };
}

module.exports = { panelBounds, liveSummary };
