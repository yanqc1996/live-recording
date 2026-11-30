// The persistent main renderer owns one player; the panel never plays a copy.
function createLiveAudioController(send, broadcast, timeoutMs = 90000) {
  let state = { status: 'idle', anchorId: '', error: '' };
  let sequence = 0;
  const pending = new Map();
  return {
    status: () => ({ ...state }),
    publish(value) {
      if (!['idle', 'loading', 'playing', 'error'].includes(value?.status)) throw new Error('Invalid audio status');
      state = { status: value.status, anchorId: String(value.anchorId || '').slice(0, 200), error: String(value.error || '').slice(0, 500) };
      broadcast({ ...state });
    },
    request(value) {
      if (!['start', 'stop'].includes(value?.action) || (value.action === 'start' && (typeof value.anchorId !== 'string' || !value.anchorId || value.anchorId.length > 200))) throw new Error('Invalid audio command');
      const command = { id: ++sequence, action: value.action, anchorId: value.action === 'start' ? value.anchorId : '' };
      return new Promise((resolve, reject) => {
        const timer = setTimeout(() => {
          pending.delete(command.id);
          if (command.action === 'start' && command.id === sequence) {
            try { send({ id: ++sequence, action: 'stop', anchorId: '' }); } catch {}
          }
          reject(new Error('音频连接超时，已取消播放请求'));
        }, timeoutMs);
        pending.set(command.id, { resolve, reject, timer });
        try { send(command); } catch (error) { clearTimeout(timer); pending.delete(command.id); reject(error); }
      });
    },
    finish(result) {
      const item = pending.get(result?.id);
      if (!item) return;
      clearTimeout(item.timer); pending.delete(result.id);
      if (result.ok) item.resolve({ ok: true });
      else item.reject(new Error(String(result.error || '音频操作失败')));
    }
  };
}
module.exports = { createLiveAudioController };
