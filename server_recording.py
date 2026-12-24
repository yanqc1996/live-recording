"""Run the desktop recording and archive pipeline without a GUI."""

from __future__ import annotations

import datetime
import json
import os
import re
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

from desktop_app import AppState, PROJECT_ROOT


def _safe_remote_part(value: str) -> str:
    cleaned = re.sub(r'[\\/:*?"<>|\s]+', "_", str(value or "").strip()).strip("._")
    return cleaned[:80] or "unknown"


def _atomic_write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def _bypy_upload_file(local_path: Path, remote_path: str, timeout: int = 120) -> tuple[bool, str]:
    cmd = [sys.executable, "-m", "bypy", "-s", "2000M", "upload", str(local_path), remote_path]
    result = subprocess.run(cmd, capture_output=True, text=True, check=False, timeout=timeout)
    if result.returncode == 0:
        return True, ""
    detail = (result.stderr or result.stdout or f"exit {result.returncode}").strip()
    return False, detail[-400:]


def _bypy_mkdir(remote_dir: str, timeout: int = 60) -> None:
    subprocess.run(
        [sys.executable, "-m", "bypy", "mkdir", remote_dir],
        capture_output=True,
        text=True,
        check=False,
        timeout=timeout,
    )


def sync_chat_archives_to_baidupan(
    state: AppState,
    sync_path: Path | None = None,
    retry_cooldown: float = 300.0,
    upload_fn=_bypy_upload_file,
    mkdir_fn=_bypy_mkdir,
) -> int:
    """Back up finished, non-empty chat archives to Baidu Netdisk while keeping local copies."""
    config = state.uploads.load_config()
    if not (config.get("enabled") and config.get("auto_upload")) or config.get("paused"):
        return 0
    sync_file = sync_path or (PROJECT_ROOT / "config" / "chat_baidupan_sync.json")
    try:
        synced = json.loads(sync_file.read_text(encoding="utf-8")) if sync_file.exists() else {}
        if not isinstance(synced, dict):
            synced = {}
    except Exception:
        synced = {}

    remote_root = str(config.get("remote_dir") or "/apps/LiveRecorder").rstrip("/")
    ensured_dirs: set[str] = set()
    uploaded = 0
    now = time.time()

    for meta in state.chat_archive.sessions().get("sessions", []):
        session_id = str(meta.get("id") or "")
        if not session_id or meta.get("state") == "recording":
            continue
        if int(meta.get("count") or 0) <= 0:
            continue
        prev = synced.get(session_id)
        if isinstance(prev, dict):
            if prev.get("status") == "success":
                continue
            if now < float(prev.get("retry_after") or 0):
                continue

        jsonl_path = state.chat_archive.root / f"{session_id}.jsonl"
        json_path = state.chat_archive.root / f"{session_id}.json"
        if not jsonl_path.exists() or not json_path.exists():
            continue

        anchor_id = str(meta.get("anchor_id") or "").strip()
        anchor_name = str(meta.get("anchor") or "anchor").strip()
        folder = f"anchor-{_safe_remote_part(anchor_id)}" if anchor_id else _safe_remote_part(anchor_name)
        remote_dir = f"{remote_root}/{folder}/chat"
        started_ts = float(meta.get("started_at") or now)
        stamp = datetime.datetime.fromtimestamp(started_ts).strftime("%Y-%m-%d_%H-%M-%S")
        base_name = f"{_safe_remote_part(anchor_name)}_{stamp}_{session_id[:8]}"

        try:
            if remote_dir not in ensured_dirs:
                mkdir_fn(remote_dir)
                ensured_dirs.add(remote_dir)
            ok_jsonl, err_jsonl = upload_fn(jsonl_path, f"{remote_dir}/{base_name}.jsonl")
            if not ok_jsonl:
                raise RuntimeError(err_jsonl or "jsonl upload failed")
            ok_json, err_json = upload_fn(json_path, f"{remote_dir}/{base_name}.json")
            if not ok_json:
                raise RuntimeError(err_json or "json upload failed")
            synced[session_id] = {
                "status": "success",
                "uploaded_at": int(time.time()),
                "remote_dir": remote_dir,
                "remote_base": base_name,
                "anchor": anchor_name,
                "count": int(meta.get("count") or 0),
                "bytes": jsonl_path.stat().st_size,
            }
            _atomic_write_json(sync_file, synced)
            uploaded += 1
            print(f"弹幕备份：已上传至百度网盘 {remote_dir}/{base_name}.jsonl（{meta.get('count')} 条）", flush=True)
        except Exception as exc:
            synced[session_id] = {
                "status": "failed",
                "error": str(exc)[:400],
                "retry_after": int(time.time() + retry_cooldown),
            }
            _atomic_write_json(sync_file, synced)
            print(f"弹幕备份：上传失败 {base_name}：{exc}", flush=True)

    return uploaded


class _NoopGiftLedger:
    def begin(self, *args, **kwargs):
        return None

    def record(self, *args, **kwargs) -> None:
        return None

    def stats(self, *args, **kwargs) -> dict:
        return {}


class ServerState(AppState):
    enable_live_chat_monitor = False

    def __init__(self):
        super().__init__()
        self.gifts = _NoopGiftLedger()


def main() -> None:
    stopping = threading.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: stopping.set())

    state = ServerState()
    state.uploads.on_log = lambda message: print(message, flush=True)
    state.uploads.save_config({
        "enabled": True,
        "auto_upload": True,
        "paused": False,
        "delete_after_upload": True,
        "keep_local_days": 0,
        "cleanup_below_free_gb": 0,
        "max_concurrent_uploads": 1,
        "bypy_bin": "__python_module_bypy__",
    })
    state.settings.save({"output_path": ""})
    state.sync_recording_rooms()
    if not any(anchor.get("enabled_recording") for anchor in state.anchors.list()):
        raise RuntimeError("No recording anchors selected")
    state.start_anchor_refresh()
    try:
        while not stopping.is_set():
            state.uploads.retry_failed_due()
            state.uploads._cleanup_uploaded_files()
            sync_chat_archives_to_baidupan(state)
            storage = state.storage_status(enforce=True)
            if not state.recorder.is_running and storage["level"] != "critical":
                state.recorder.start()
                print("Recording worker started", flush=True)
            stopping.wait(15)
    finally:
        state.stop_all_gift_monitors()
        state.recorder.stop()
        state.recording_tasks.stop()


if __name__ == "__main__":
    main()
