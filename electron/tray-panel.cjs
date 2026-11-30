// Pure helpers shared by the native menu-bar panel and its regression tests.
function panelBounds(icon, area) {
  const width = Math.min(336, area.width);
  const height = Math.min(540, area.height);
  return { width, height,
    x: Math.round(Math.max(area.x, Math.min(icon.x + icon.width / 2 - width / 2, area.x + area.width - width))),
    y: Math.round(Math.max(area.y, Math.min(icon.y + icon.height + 6, area.y + area.height - height))) };
}

function liveSummary(state, now = Date.now() / 1000) {
  if (!state) return { title: ' ?', tooltip: 'Live Studio · 服务连接中断' };
  const anchors = (state.anchors || []).filter(a => a.enabled_recording !== false);
  const rooms = state.status?.room_states || {};
  const live = anchors.filter(a => (state.status?.running && rooms[a.id]?.state === 'recording') ||
    (a.last_resolved_at > 0 && now - a.last_resolved_at < 180 && a.last_live_status === 'live')).length;
  const unknown = anchors.some(a => !a.last_resolved_at || now - a.last_resolved_at >= 180 || !['live', 'offline'].includes(a.last_live_status));
  return { title: live ? ` ${live}` : unknown ? ' ?' : '',
    tooltip: `Live Studio · ${live ? `${live} 位监听主播开播` : unknown ? '部分主播状态待确认' : '暂无监听主播开播'} · 点击查看` };
}

module.exports = { panelBounds, liveSummary };
