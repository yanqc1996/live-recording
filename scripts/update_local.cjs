// macOS local release workflow. No model/API calls; no foreground UI.
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const cp = require('node:child_process');
const { promisify } = require('node:util');
const exec = promisify(cp.execFile);
const root = path.resolve(__dirname, '..');
const installed = '/Applications/Live Studio.app';
const data = path.join(os.homedir(), 'Library/Application Support/播录助手');
const pause = ms => new Promise(resolve => setTimeout(resolve, ms));
const APP_PROCESS_PATTERN = '^/Applications/Live Studio\\.app/Contents/MacOS/Live Studio( |$)';

function assertIdle(state) {
  if (Object.values(state.status?.room_states || {}).some(r => ['recording', 'finalizing', 'live', 'reconnecting'].includes(r.state))) {
    throw new Error('有活跃录制，未替换应用。请在直播结束后重试。');
  }
  if ((state.baidupan?.progresses || []).length || (state.baidupan?.queue || []).some(q => ['pending', 'uploading'].includes(q.status))) {
    throw new Error('有上传任务，未替换应用。请等待完成后重试。');
  }
}

async function runningPid() {
  try { return (await exec('pgrep', ['-f', APP_PROCESS_PATTERN])).stdout.trim(); }
  catch (error) { if (error.code === 1) return ''; throw error; }
}

async function apiFor(pid) {
  const url = new URL(fs.readFileSync(path.join(data, `backend-ready-${pid}.txt`), 'utf8').trim());
  if (url.hostname !== '127.0.0.1') throw new Error('非本机服务地址');
  return async (route, body) => {
    const response = await fetch(url.origin + route, {
      headers: { 'X-LiveRecorder-Token': url.searchParams.get('token'), 'Content-Type': 'application/json' },
      ...(body === undefined ? {} : { method: 'POST', body: JSON.stringify(body) }),
      signal: AbortSignal.timeout(30000)
    });
    if (!response.ok) throw new Error(`本机接口失败 ${route}: ${response.status}`);
    return response.json();
  };
}

async function until(check, message, count = 150) {
  for (let i = 0; i < count; i++) {
    const value = await check();
    if (value) return value;
    await pause(200);
  }
  throw new Error(message);
}

async function launchHidden(executor = exec) {
  await executor('open', ['-g', '-j', installed, '--args', '--background', '--quiet-update', '--verify-quiet-startup']);
}

function assertQuietProof(proof, pid, version, commit) {
  if (proof.pid !== Number(pid) || proof.version !== version || proof.commit !== commit || !proof.ready ||
      !proof.quiet || !proof.activationProbePassed || Date.now() - proof.checkedAt > 3000) throw new Error('静默启动证明尚未就绪');
  if (proof.userOpened || proof.mainVisible || proof.miniVisible || proof.unexpectedShows || proof.ignoredActivations < 2) {
    throw new Error('静默启动检查未通过：窗口可见、被用户打开或激活保护异常');
  }
}

async function verifyQuietStartup(version, commit) {
  const pid = await runningPid();
  const file = path.join(data, `quiet-startup-${pid}.json`);
  await until(() => {
    if (!fs.existsSync(file)) return false;
    const proof = JSON.parse(fs.readFileSync(file, 'utf8'));
    return proof.ready && proof.activationProbePassed;
  }, '静默窗口验证超时');
  for (let i = 0; i < 12; i++) {
    assertQuietProof(JSON.parse(fs.readFileSync(file, 'utf8')), pid, version, commit);
    await pause(250);
  }
}

async function restoreMonitoring(api, shouldRun) {
  let state = await api('/api/state');
  if (shouldRun && !state.status?.running) {
    try { await api('/api/start', { settings: state.settings || {} }); }
    catch (error) {
      // Login auto-start may win the race after our status read.
      state = await api('/api/state');
      if (!state.status?.running) throw error;
    }
    state = await api('/api/state');
    if (!state.status?.running) throw new Error('巡检未恢复');
  }
  return state;
}

async function pauseForReplacement(api, resume, save = () => {}) {
  const state = await api('/api/state');
  resume.wasRunning = Boolean(state.status?.running);
  resume.uploadPaused = Boolean(state.baidupan?.paused);
  resume.ids = [];
  resume.started = true;
  save();
  await api('/api/baidupan/pause', { paused: true });
  await api('/api/stop', {});
  await until(async () => {
    const current = await api('/api/state');
    for (const item of current.baidupan?.queue || []) {
      if (!['pending', 'uploading'].includes(item.status)) continue;
      if (!resume.ids.includes(item.id)) { resume.ids.push(item.id); save(); }
      try { await api(`/api/baidupan/${item.id}/pause`, {}); }
      catch (error) {
        const latest = await api('/api/state');
        if ((latest.baidupan?.queue || []).some(task => task.id === item.id && ['pending','uploading'].includes(task.status))) throw error;
      }
    }
    if (current.status?.running || (current.recording_tasks?.tasks || []).some(t => ['pending','running'].includes(t.status))) return false;
    try { assertIdle(current); return true; } catch { return false; }
  }, '录像整理或上传暂停尚未完成，未替换应用', 600);
}

async function resumeAfterReplacement(api, resume) {
  if (!resume.started) return;
  const state = await api('/api/state');
  for (const id of resume.ids) {
    if ((state.baidupan?.queue || []).some(t => t.id === id && t.status === 'paused')) await api(`/api/baidupan/${id}/retry`, {});
  }
  await api('/api/baidupan/pause', { paused: resume.uploadPaused });
  await restoreMonitoring(api, resume.wasRunning);
}

async function ready(version, commit) {
  return until(async () => {
    try {
      const pid = await runningPid();
      if (!pid) return false;
      const api = await apiFor(pid);
      const state = await api('/api/state');
      return state.update?.current_version === version && (!commit || state.update?.build_commit === commit) ? { api, state } : false;
    } catch { return false; }
  }, '新版后台服务验证超时');
}

async function smoke(staged, version, commit, directory) {
  const temporary = fs.mkdtempSync(path.join(os.tmpdir(), 'liverecorder-update-smoke-'));
  const readyFile = path.join(temporary, 'ready');
  const runtime = path.join(staged, 'Contents/Resources/runtime/LiveRecorderRuntime/LiveRecorderRuntime');
  const log = fs.openSync(path.join(directory, 'smoke.log'), 'a', 0o600);
  const child = cp.spawn(runtime, ['--port', '0', '--no-browser', '--ready-file', readyFile], {
    cwd: temporary, env: { ...process.env, LIVERECORDER_DATA_ROOT: temporary, BOLU_APP_VERSION: version, BOLU_BUILD_COMMIT: commit },
    stdio: ['ignore', log, log]
  });
  let spawnError;
  child.on('error', error => { spawnError = error; });
  const ended = new Promise(resolve => child.once('close', resolve));
  try {
    await until(() => {
      if (spawnError) throw spawnError;
      if (child.exitCode !== null) throw new Error('隔离运行时提前退出');
      return fs.existsSync(readyFile);
    }, '隔离运行时启动超时');
    const url = new URL(fs.readFileSync(readyFile, 'utf8').trim());
    const response = await fetch(url.origin + '/api/state', { headers: { 'X-LiveRecorder-Token': url.searchParams.get('token') }, signal: AbortSignal.timeout(10000) });
    const state = await response.json();
    if (state.update?.current_version !== version || state.update?.build_commit !== commit) throw new Error('隔离运行时版本不匹配');
    if (!(await (await fetch(url, { signal: AbortSignal.timeout(10000) })).text()).includes('miniLiveCount')) throw new Error('缺少新版界面');
  } finally {
    child.kill('SIGINT');
    const timer = setTimeout(() => child.kill('SIGTERM'), 10000);
    await ended;
    clearTimeout(timer);
    fs.closeSync(log);
  }
}

async function main() {
  if (process.platform !== 'darwin') throw new Error('此安装流程仅支持 macOS');
  if (process.argv.includes('--help')) {
    console.log('npm run desktop:update-local\n打包测试 → 安全停止保存录像并暂停上传 → 静默替换 → 恢复巡检和上传。\n--idle-only 可改为仅空闲时替换；不强杀录制。');
    return;
  }
  const output = path.join(root, 'build/local-update');
  fs.mkdirSync(output, { recursive: true });
  const lock = path.join(output, 'update.lock');
  const fd = fs.openSync(lock, 'wx', 0o600);
  fs.writeSync(fd, String(process.pid));
  const directory = fs.mkdtempSync(path.join(output, 'run-'));
  let oldApi, wasRunning = false, stopped = false, backup, oldApp, replaced = false;
  const idleOnly = process.argv.includes('--idle-only');
  const resume = { started: false, wasRunning: false, uploadPaused: false, ids: [] };
  const saveResume = () => fs.writeFileSync(path.join(directory, 'resume-state.json'), JSON.stringify(resume), { mode: 0o600 });
  const stage = path.join('/Applications', `.LiveStudio-update-${process.pid}.app`);
  const note = message => console.log(message);
  const step = async (name, command, args) => {
    note(name);
    const log = fs.openSync(path.join(directory, `${name}.log`), 'a', 0o600);
    try {
      await new Promise((resolve, reject) => {
        const child = cp.spawn(command, args, { cwd: root, stdio: ['ignore', log, log] });
        child.on('error', reject);
        child.on('exit', code => code === 0 ? resolve() : reject(new Error(`${name}失败，请查看日志：${directory}`)));
      });
    } finally { fs.closeSync(log); }
  };
  try {
    if ((await exec('git', ['status', '--porcelain', '--untracked-files=no'], { cwd: root })).stdout.trim()) throw new Error('请先提交代码，避免发布未提交修改');
    const commit = (await exec('git', ['rev-parse', '--short=12', 'HEAD'], { cwd: root })).stdout.trim();
    const pending = (await exec('git', ['rev-list', '--count', '@{upstream}..HEAD'], { cwd: root })).stdout.trim();
    if (pending !== '0') throw new Error('请先推送本地提交');
    const version = JSON.parse(fs.readFileSync(path.join(root, 'package.json'))).version;
    const oldPid = await runningPid();
    if (oldPid) { oldApi = await apiFor(oldPid); if (idleOnly) assertIdle(await oldApi('/api/state')); }
    await step('01-build', 'npm', ['run', 'desktop:dist']);
    await step('02-python-tests', path.join(root, 'build/desktop-build-venv/bin/python'), ['-m', 'unittest', 'discover', '-s', 'tests']);
    await step('03-node-tests', process.execPath, ['--test', ...fs.readdirSync(path.join(root, 'tests')).filter(n => n.endsWith('.test.cjs')).map(n => `tests/${n}`)]);
    const electron = path.join(root, 'node_modules/.bin/electron');
    await step('04-native-icon', electron, ['scripts/test_tray_icon.cjs']);
    await step('05-hidden-ui', electron, ['scripts/preview_ui.cjs']);
    const built = path.join(root, 'dist/mac-arm64/Live Studio.app');
    const packagedCommit = JSON.parse(fs.readFileSync(path.join(built, 'Contents/Resources/build-info.json'))).commit;
    if (packagedCommit !== commit) throw new Error('安装包提交标识不匹配');
    await smoke(built, version, commit, directory);
    const currentCommit = (await exec('git', ['rev-parse', '--short=12', 'HEAD'], { cwd: root })).stdout.trim();
    const dirty = (await exec('git', ['status', '--porcelain', '--untracked-files=no'], { cwd: root })).stdout.trim();
    if (currentCommit !== commit || dirty) throw new Error('代码在打包期间改变，未替换应用');
    const pid = await runningPid();
    if (pid !== oldPid) throw new Error('应用运行状态在打包期间改变，请重试');
    // Copy first, then pause monitoring only for the short installation window.
    await exec('ditto', [built, stage]);
    if (oldApi) {
      if (idleOnly) assertIdle(await oldApi('/api/state'));
      stopped = true;
      note('06-save-recordings-and-pause-uploads');
      await pauseForReplacement(oldApi, resume, saveResume);
      wasRunning = resume.wasRunning;
      const last = await oldApi('/api/state'); assertIdle(last);
      if (last.status?.running) throw new Error('巡检未安全停止');
      await exec('osascript', ['-e', 'tell application "Live Studio" to quit']);
      await until(async () => !(await runningPid()), '旧应用未退出，未替换应用');
    }
    backup = fs.mkdtempSync(path.join(os.homedir(), '.Trash/LiveStudio-update-'));
    oldApp = path.join(backup, 'Live Studio-previous.app');
    if (fs.existsSync(installed)) fs.renameSync(installed, oldApp);
    fs.renameSync(stage, installed); replaced = true;
    await launchHidden();
    const current = await ready(version, commit);
    await verifyQuietStartup(version, commit);
    await resumeAfterReplacement(current.api, resume);
    const verified = await restoreMonitoring(current.api, wasRunning);
    const dist = path.join(root, 'dist');
    for (const name of fs.readdirSync(dist)) {
      const match = name.match(/^Live Studio-(\d+\.\d+\.\d+)-arm64(?:-mac\.zip|\.dmg)(?:\.blockmap)?$/);
      if (match && match[1] !== version) fs.renameSync(path.join(dist, name), path.join(backup, name));
    }
    fs.renameSync(built, path.join(backup, 'Live Studio-build-copy.app'));
    note(`更新成功：${version} (${commit})，静默窗口及延迟激活检查通过，巡检${verified.status?.running ? '已开启' : '保持关闭'}。`);
    note(`旧版可恢复备份：${backup}\n检查日志：${directory}`);
  } catch (error) {
    // Never interrupt a new recording merely to roll back a failed validation.
    if (replaced && await runningPid()) {
      try { await resumeAfterReplacement(await apiFor(await runningPid()), resume); }
      catch { console.error(`任务恢复未完成，请保留恢复记录：${directory}/resume-state.json`); }
      console.error(`新版进程仍在运行，为保护录制未强制回滚。备份：${backup}`);
    } else if (oldApp && fs.existsSync(oldApp)) {
      if (fs.existsSync(installed)) fs.renameSync(installed, path.join(backup, 'Live Studio-failed.app'));
      fs.renameSync(oldApp, installed);
      await launchHidden();
      const previousVersion = (await exec('/usr/libexec/PlistBuddy', ['-c', 'Print :CFBundleShortVersionString', path.join(installed, 'Contents/Info.plist')])).stdout.trim();
      const previous = await ready(previousVersion);
      await resumeAfterReplacement(previous.api, resume);
      await restoreMonitoring(previous.api, wasRunning);
      console.error('已在后台恢复旧版。');
    } else if (stopped && await runningPid()) {
      const api = await apiFor(await runningPid());
      await resumeAfterReplacement(api, resume);
      await restoreMonitoring(api, wasRunning);
    }
    throw error;
  } finally {
    if (fs.existsSync(stage)) {
      const recovery = fs.mkdtempSync(path.join(os.homedir(), '.Trash/LiveStudio-unused-stage-'));
      fs.renameSync(stage, path.join(recovery, 'Live Studio.app'));
    }
    fs.closeSync(fd); fs.unlinkSync(lock);
  }
}

if (require.main === module) main().catch(error => { console.error(error.message); process.exitCode = 1; });
module.exports = { assertIdle, launchHidden, APP_PROCESS_PATTERN, assertQuietProof, restoreMonitoring, pauseForReplacement, resumeAfterReplacement };
