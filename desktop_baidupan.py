"""Baidu Netdisk upload settings and queue for the desktop app."""

from __future__ import annotations

import json
import glob
import os
import re
import shlex
import subprocess
import sys
import threading
import time
import uuid
import shutil
from collections import deque
from pathlib import Path
from typing import Callable


VIDEO_EXTENSIONS = {".ts", ".mp4", ".mkv", ".flv", ".mp3", ".m4a"}

DEFAULT_CONFIG = {
    "enabled": False,
    "auto_upload": False,
    "paused": False,
    "remote_dir": "/apps/LiveRecorder",
    "group_by_anchor": True,
    "delete_after_upload": True,
    "keep_local_days": 0,
    "cleanup_below_free_gb": 0,
    "wait_timeout": 900,
    "retries": 3,
    "max_concurrent_uploads": 3,
    "bypy_bin": "__python_module_bypy__",
}


def _atomic_json(path: Path, payload) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(temporary, path)


def _safe_remote_part(value: str) -> str:
    value = re.sub(r"^序号\d+\s+", "", str(value or "")).strip()
    value = re.sub(r"[\\/:*?\"<>|\r\n]+", "_", value).strip(" ._")
    return value[:80] or "未命名主播"


def _normalize_remote_dir(value: str) -> str:
    value = str(value or "").strip() or DEFAULT_CONFIG["remote_dir"]
    value = "/" + value.strip("/")
    return value.rstrip("/") or "/"


def bypy_command(configured: str) -> list[str]:
    configured = str(configured or "").strip()
    if not configured:
        configured = DEFAULT_CONFIG["bypy_bin"]
    if configured == "__python_module_bypy__":
        return [sys.executable, "-m", "bypy"]
    return shlex.split(configured)


class BaiduPanUploadManager:
    def __init__(
        self,
        project_root: Path,
        bundle_root: Path,
        on_log: Callable[[str], None] | None = None,
        resolve_anchor_id: Callable[[str], str | None] | None = None,
    ):
        self.project_root = project_root
        self.bundle_root = bundle_root
        self.on_log = on_log
        self.resolve_anchor_id = resolve_anchor_id
        self.config_path = project_root / "config" / "baidupan_upload.json"
        self.queue_path = project_root / "config" / "baidupan_queue.json"
        self.history_path = project_root / "config" / "baidupan_history.json"
        self.cleanup_path = project_root / "config" / "baidupan_cleanup.json"
        self._cleanup_worker: threading.Thread | None = None
        self.logs: deque[str] = deque(maxlen=800)
        self._log_offset = 0
        self._lock = threading.RLock()
        self._worker: threading.Thread | None = None
        self._active_workers: dict[str, threading.Thread] = {}
        self._active_processes: dict[str, subprocess.Popen] = {}
        self._stop = threading.Event()
        self._auth_process: subprocess.Popen | None = None
        self._auth_state = {"status": "idle", "authorization_url": "", "message": "尚未授权", "output": ""}
        self._progresses: dict[str, dict] = {}
        self._recover_interrupted_uploads()
        self._ensure_worker()

    def _recover_interrupted_uploads(self) -> None:
        """A fresh process cannot own an old uploading task; safely return it to pending."""
        with self._lock:
            queue = self._load_queue()
            changed = False
            for item in queue:
                if item.get("status") == "uploading":
                    item.update({"status": "pending", "updated_at": int(time.time()), "error": "应用重启后已自动恢复上传任务"})
                    changed = True
            if changed:
                self._save_queue(queue)

    def _append_log(self, line: str) -> None:
        line = line.rstrip()
        if not line:
            return
        if self.logs.maxlen and len(self.logs) == self.logs.maxlen:
            self._log_offset += 1
        self.logs.append(line)
        if self.on_log:
            self.on_log(f"百度网盘：{line}")

    def logs_snapshot(self, after: int = 0) -> dict:
        lines = list(self.logs)
        start = max(0, min(after - self._log_offset, len(lines)))
        return {"lines": lines[start:], "cursor": self._log_offset + len(lines)}

    def load_config(self) -> dict:
        data = {}
        if self.config_path.exists():
            try:
                data = json.loads(self.config_path.read_text(encoding="utf-8"))
            except Exception:
                data = {}
        config = {**DEFAULT_CONFIG, **(data if isinstance(data, dict) else {})}
        config["enabled"] = bool(config.get("enabled"))
        config["auto_upload"] = bool(config.get("auto_upload"))
        config["paused"] = bool(config.get("paused"))
        config["group_by_anchor"] = bool(config.get("group_by_anchor"))
        config["delete_after_upload"] = bool(config.get("delete_after_upload"))
        config["remote_dir"] = _normalize_remote_dir(config.get("remote_dir", ""))
        for key in ("wait_timeout", "retries", "max_concurrent_uploads"):
            try:
                config[key] = int(config.get(key) or DEFAULT_CONFIG[key])
            except (TypeError, ValueError):
                config[key] = DEFAULT_CONFIG[key]
        for key in ("keep_local_days", "cleanup_below_free_gb"):
            try:
                config[key] = int(config.get(key, DEFAULT_CONFIG[key]))
            except (TypeError, ValueError):
                config[key] = DEFAULT_CONFIG[key]
        config["wait_timeout"] = max(10, min(config["wait_timeout"], 24 * 3600))
        config["retries"] = max(1, min(config["retries"], 10))
        config["max_concurrent_uploads"] = max(1, min(config["max_concurrent_uploads"], 5))
        config["keep_local_days"] = max(0, min(config["keep_local_days"], 3650))
        config["cleanup_below_free_gb"] = max(0, min(config["cleanup_below_free_gb"], 10000))
        config["bypy_bin"] = str(config.get("bypy_bin") or DEFAULT_CONFIG["bypy_bin"]).strip()
        return config

    def save_config(self, supplied: dict) -> dict:
        current = self.load_config()
        config = {**current, **{key: supplied[key] for key in supplied if key in DEFAULT_CONFIG}}
        config["remote_dir"] = _normalize_remote_dir(config.get("remote_dir", ""))
        config["enabled"] = bool(config.get("enabled"))
        config["auto_upload"] = bool(config.get("auto_upload"))
        config["paused"] = bool(config.get("paused"))
        config["group_by_anchor"] = bool(config.get("group_by_anchor"))
        config["delete_after_upload"] = bool(config.get("delete_after_upload"))
        config["wait_timeout"] = max(10, min(int(config.get("wait_timeout") or 900), 24 * 3600))
        config["retries"] = max(1, min(int(config.get("retries") or 3), 10))
        config["max_concurrent_uploads"] = max(1, min(int(config.get("max_concurrent_uploads") or 3), 5))
        config["keep_local_days"] = max(0, min(int(config.get("keep_local_days") or 0), 3650))
        config["cleanup_below_free_gb"] = max(0, min(int(config.get("cleanup_below_free_gb") or 0), 10000))
        config["bypy_bin"] = str(config.get("bypy_bin") or DEFAULT_CONFIG["bypy_bin"]).strip()
        with self._lock:
            _atomic_json(self.config_path, config)
        self._ensure_worker()
        return config

    def _load_queue(self) -> list[dict]:
        if not self.queue_path.exists():
            return []
        try:
            data = json.loads(self.queue_path.read_text(encoding="utf-8"))
        except Exception:
            return []
        return data if isinstance(data, list) else []

    def _save_queue(self, queue: list[dict]) -> None:
        _atomic_json(self.queue_path, queue)

    def _load_history(self) -> dict:
        try:
            data = json.loads(self.history_path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def _load_cleanup(self) -> dict:
        if not self.cleanup_path.exists():
            return {}
        # Never overwrite a damaged ledger: it is the durable deletion obligation.
        data = json.loads(self.cleanup_path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError("本地清理记录损坏，请保留文件并恢复备份")
        return data

    @staticmethod
    def _file_snapshot(paths: list[str]) -> dict:
        result = {}
        for value in paths:
            path = Path(value)
            try:
                if path.is_file() and not path.is_symlink():
                    stat = path.stat()
                    result[str(path)] = [stat.st_size, stat.st_mtime_ns]
            except OSError:
                continue
        return result

    @staticmethod
    def _expand_cleanup_paths(paths: list[str]) -> list[str]:
        expanded: list[str] = []
        for value in paths:
            if not value:
                continue
            path = Path(str(value))
            expanded.append(str(path))
            if path.suffix.lower() == ".ts":
                expanded.append(str(path.with_suffix(".mp4")))
        return list(dict.fromkeys(expanded))

    def _remember_cleanup(self, item: dict) -> None:
        if not (item.get("status") == "success" and item.get("remote_verified")
                and item.get("delete_after_upload") and not item.get("local_deleted")):
            return
        ledger = self._load_cleanup()
        entry = dict(item)
        paths = list(item.get("uploaded_files") or [item.get("save_file_path")]) + self._expand_cleanup_paths(list(item.get("cleanup_paths") or []))
        entry["file_snapshots"] = (item.get("file_snapshots") or ledger.get(item["id"], {}).get("file_snapshots")
                                   or self._file_snapshot([p for p in paths if p]))
        ledger[item["id"]] = entry
        _atomic_json(self.cleanup_path, ledger)

    def _recover_history_cleanup(self, groups: list[dict]) -> None:
        config = self.load_config()
        if not (config.get("enabled") and config.get("delete_after_upload")):
            return
        with self._lock:
            ledger = self._load_cleanup()
            queue = self._load_queue()
            known = {str(p) for item in [*queue, *ledger.values()]
                     for p in (item.get("uploaded_files") or [item.get("save_file_path")]) if p}
            history = self._load_history()
            changed = False
            for group in groups:
                if time.time() - float(group.get("latest_modified") or 0) < 300:
                    continue
                merged = group.get("merged_file")
                for file in [merged] if merged else group.get("files") or []:
                    path = str(Path(str(file.get("path") or "")))
                    past = history.get(path) or {}
                    if path in known or not past.get("remote_dir") or not past.get("uploaded_at"):
                        continue
                    paths = [path] + ([str(p["path"]) for p in group.get("segments") or []] if merged else [])
                    snapshots = self._file_snapshot(paths)
                    # History alone cannot authorize deleting a later replacement.
                    if path not in snapshots or any(value[1] / 1e9 > past["uploaded_at"] + 1 for value in snapshots.values()):
                        continue
                    item_id = "history-" + uuid.uuid4().hex
                    ledger[item_id] = {
                        "id": item_id, "status": "success", "source": "history_cleanup",
                        "save_file_path": path, "uploaded_files": [path], "cleanup_paths": paths[1:],
                        "remote_dir": past["remote_dir"], "updated_at": past["uploaded_at"],
                        "delete_after_upload": True, "keep_local_days": config["keep_local_days"],
                        "cleanup_below_free_gb": config["cleanup_below_free_gb"],
                        "remote_verified": False, "local_deleted": False,
                        "needs_remote_check": True, "file_snapshots": snapshots,
                    }
                    known.add(path)
                    changed = True
            if changed:
                _atomic_json(self.cleanup_path, ledger)

    def _start_cleanup_verification(self) -> None:
        with self._lock:
            if self._cleanup_worker and self._cleanup_worker.is_alive():
                return
            config = self.load_config()
            if not (config.get("enabled") and config.get("delete_after_upload")) or config.get("paused"):
                return
            candidates = [dict(item) for item in self._load_cleanup().values()
                          if item.get("needs_remote_check") and time.time() >= item.get("next_check_at", 0)
                          and time.time() - item["updated_at"] >= item["keep_local_days"] * 86400]
            if not candidates:
                return
            self._cleanup_worker = threading.Thread(target=self._verify_history_cleanup, args=(candidates,), daemon=True)
            self._cleanup_worker.start()

    def _verify_remote_paths(self, item: dict, paths: list[str], snapshots: dict) -> None:
        if not paths:
            raise ValueError('没有可核验的上传文件，已保留本地文件')
        for value in paths:
            expected = snapshots.get(value)
            if not expected or expected[0] <= 0 or not item.get('remote_dir'):
                raise ValueError('缺少上传文件指纹或网盘目录，已保留本地文件')
            remote = f"{item['remote_dir'].rstrip('/')}/{Path(value).name}"
            result = subprocess.run([*bypy_command(self.load_config()['bypy_bin']), 'meta', remote,
                                     'CLEANUP|$t|$s'], cwd=self.project_root, capture_output=True,
                                    text=True, timeout=60, check=False)
            match = re.search(r'^CLEANUP\|F\|(\d+)\s*$', result.stdout, re.MULTILINE)
            if result.returncode or not match or int(match.group(1)) != expected[0]:
                raise ValueError('网盘文件未确认或大小不一致，已保留本地文件')

    def _verify_history_cleanup(self, candidates: list[dict]) -> None:
        for item in candidates:
            if self._stop.is_set():
                return
            error = ""
            try:
                self._verify_remote_paths(item, item.get('uploaded_files') or [item['save_file_path']], item.get('file_snapshots') or {})
            except Exception as exc:
                error = str(exc)
            with self._lock:
                ledger = self._load_cleanup()
                current = ledger.get(item["id"])
                if not current:
                    continue
                if current.get('file_snapshots') != item.get('file_snapshots') or current.get('updated_at') != item.get('updated_at'):
                    continue
                current["cleanup_error"] = error
                if error:
                    current["next_check_at"] = time.time() + 3600
                    current.update(remote_verified=False, verification_version=0, needs_remote_check=True)
                else:
                    current.update(remote_verified=True, needs_remote_check=False, remote_checked_at=int(time.time()), verification_version=1)
                _atomic_json(self.cleanup_path, ledger)
            if error:
                self._append_log(f"历史录像清理暂停：{item['save_file_path']} · {error}")
        self._cleanup_uploaded_files()

    def reconcile_files(self, groups: list[dict], enqueue: bool = False) -> dict:
        if enqueue:
            self._recover_history_cleanup(groups)
            self._start_cleanup_verification()
        queue = self._load_queue()
        history = self._load_history()
        with self._lock:
            cleanup = self._load_cleanup()
        cleanup_by_path = {}
        cleanup_allowed = self.load_config().get("delete_after_upload")
        for entry in cleanup.values():
            for value in [*(entry.get("uploaded_files") or [entry.get("save_file_path")]), *(entry.get("cleanup_paths") or [])]:
                if value:
                    cleanup_by_path[str(Path(value))] = entry

        def presentation(path: str, item: dict | None = None) -> dict:
            retained = cleanup_by_path.get(path) or item or {}
            uploaded_at = int(retained.get("updated_at") or (history.get(path) or {}).get("uploaded_at") or 0)
            enabled = bool(cleanup_allowed and retained.get("delete_after_upload") and retained.get("status") == "success")
            return {
                "upload_evidence": "task" if item else "history" if path in history else "none",
                "uploaded_at": uploaded_at,
                "cleanup_enabled": enabled,
                "cleanup_due_at": uploaded_at + int(retained.get("keep_local_days") or 0) * 86400 if enabled and uploaded_at else 0,
                "remote_checked_at": retained.get("remote_checked_at", 0),
                "cleanup_error": retained.get("cleanup_error", ""),
            }
        by_path = {}
        for item in queue:
            for value in item.get("uploaded_files") or [item.get("save_file_path")]:
                if value:
                    by_path[str(Path(value))] = item
        files = []
        added = 0
        now = time.time()
        for group in groups:
            anchor = str(group.get("anchor") or "历史录像")
            group_active = now - float(group.get("latest_modified") or 0) < 300
            merged_file = group.get("merged_file")
            archived_paths = {
                str(Path(str(file_item.get("path") or "")))
                for file_item in (group.get("segments") or [])
            } if merged_file else set()
            upload_files = [merged_file] if merged_file else (group.get("files") or [])
            for path in archived_paths:
                files.append({"path": path, "status": "archived", "item_id": "", **presentation(path),
                              "merged_path": str(merged_file.get("path") or "")})
            for file_item in upload_files:
                path = str(Path(str(file_item.get("path") or "")))
                item = by_path.get(path)
                status = str(item.get("status")) if item else ("success" if path in history else "untracked")
                files.append({"path": path, "status": status, "item_id": item.get("id") if item else "", **presentation(path, item)})
                if enqueue and status == "untracked" and not group_active:
                    self.enqueue_recording(path, record_name=anchor, save_type=Path(path).suffix.lstrip(".").upper(), source="reconcile")
                    added += 1
        return {"files": files, "counts": {key: sum(f["status"] == key for f in files) for key in ("untracked", "pending", "uploading", "success", "failed", "paused")}, "added": added}

    def status(self) -> dict:
        self._cleanup_uploaded_files()
        self._start_cleanup_verification()
        with self._lock:
            queue = self._load_queue()
            cleanup = self._load_cleanup()
        return {
            "tasks": self.task_snapshot(queue, cleanup),
            "cleanup_pending": len(cleanup),
            "cleanup_needs_verification": sum(bool(item.get("needs_remote_check")) for item in cleanup.values()),
            "cleanup_errors": [{"path": item.get("save_file_path"), "error": item["cleanup_error"]}
                               for item in cleanup.values() if item.get("cleanup_error")][:20],
            "config": self.load_config(),
            "queue": sorted(queue, key=lambda item: item.get("created_at", 0), reverse=True)[:80],
            "running": bool(self._worker and self._worker.is_alive()),
            "pending": len([item for item in queue if item.get("status") in {"pending", "uploading"}]),
            "auth": dict(self._auth_state),
            "paused": bool(self.load_config().get("paused")),
            "pending_bytes": sum(int(item.get("file_size") or 0) for item in queue if item.get("status") in {"pending", "uploading"}),
            "progress": dict(next(iter(self._progresses.values()), {"item_id": "", "file": "", "percent": 0})),
            "progresses": [dict(progress) for progress in self._progresses.values()],
        }

    def task_snapshot(self, queue: list[dict], cleanup: dict) -> list[dict]:
        """One durable task per upload, including retained cleanup obligations."""
        config = self.load_config()
        items = {item['id']: dict(item) for item in queue}
        for key, value in cleanup.items():
            if key not in items or items[key].get('status') == 'success':
                items[key] = {**items.get(key, {}), **value}
        result = []
        now = time.time()
        for key, item in items.items():
            status = item.get('status', 'pending')
            progress = dict(self._progresses.get(key, {}))
            due = int(item.get('updated_at') or item.get('created_at') or 0) + int(item.get('keep_local_days') or 0) * 86400
            error = item.get('cleanup_error') or item.get('error') or ''
            phase = {'pending': '等待上传', 'uploading': progress.get('stage') or '正在上传',
                     'paused': '上传已暂停', 'failed': '上传失败', 'cancelled': '已取消'}.get(status, '已完成')
            active = status in {'pending', 'uploading'}
            if status == 'success':
                if item.get('local_deleted'):
                    phase = '已归档并清理本地'
                elif error:
                    phase = '本地已保留，需要处理'
                elif not config.get('delete_after_upload') or not item.get('delete_after_upload'):
                    phase = '已上传，保留本地'
                elif due > now:
                    phase = '保留期内，到期后复核清理'
                elif item.get('needs_remote_check') or item.get('verification_version') != 1:
                    phase = '等待网盘复核，暂不删除'
                    active = bool(config.get('enabled') and not config.get('paused') and item.get('next_check_at', 0) <= now)
                else:
                    phase = '已复核，等待本地清理'
            result.append({'id': key, 'name': item.get('record_name') or Path(item.get('save_file_path') or '').name,
                           'status': status, 'phase': phase, 'active': active, 'error': error,
                           'percent': progress.get('percent'), 'speed_bps': progress.get('speed_bps'),
                           'eta_seconds': progress.get('eta_seconds'), 'file_size': item.get('file_size', 0),
                           'cleanup_due_at': due if status == 'success' and not item.get('local_deleted') else 0,
                           'updated_at': item.get('updated_at') or item.get('created_at', 0)})
        return sorted(result, key=lambda t: (not t['active'], not bool(t['error']), -t['updated_at']))

    def set_paused(self, paused: bool) -> dict:
        config = self.load_config()
        config["paused"] = bool(paused)
        self.save_config(config)
        if not paused:
            self._ensure_worker()
        return self.status()

    def start_auth(self) -> dict:
        with self._lock:
            if self._auth_process and self._auth_process.poll() is None:
                return dict(self._auth_state)
            config = self.load_config()
            self._auth_state = {"status": "starting", "authorization_url": "", "message": "正在准备百度授权…", "output": ""}
            self._auth_process = subprocess.Popen(
                [*bypy_command(config["bypy_bin"]), "info"],
                cwd=self.project_root,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                errors="replace",
                bufsize=1,
            )
            threading.Thread(target=self._read_auth_process, daemon=True).start()
            return dict(self._auth_state)

    def _read_auth_process(self) -> None:
        process = self._auth_process
        if not process or not process.stdout:
            return
        lines: deque[str] = deque(maxlen=80)
        for raw_line in process.stdout:
            line = raw_line.rstrip()
            if not line:
                continue
            lines.append(line)
            url_match = re.search(r"https?://\S+", line)
            with self._lock:
                if url_match:
                    self._auth_state.update({
                        "status": "waiting_code",
                        "authorization_url": url_match.group(0).rstrip(".,;"),
                        "message": "请在浏览器授权后粘贴授权码",
                    })
                self._auth_state["output"] = "\n".join(lines)[-6000:]
        return_code = process.wait()
        with self._lock:
            self._auth_state.update({
                "status": "authorized" if return_code == 0 else "failed",
                "message": "百度网盘授权成功" if return_code == 0 else "授权失败，请重新尝试",
                "output": "\n".join(lines)[-6000:],
            })
            self._auth_process = None

    def submit_auth_code(self, code: str) -> dict:
        code = str(code or "").strip()
        if len(code) < 16:
            raise ValueError("请输入百度授权页面返回的完整授权码")
        with self._lock:
            process = self._auth_process
            if not process or process.poll() is not None or not process.stdin:
                raise RuntimeError("当前没有等待授权的任务，请先点击开始授权")
            process.stdin.write(code + "\n")
            process.stdin.flush()
            self._auth_state.update({"status": "authorizing", "message": "正在完成授权…"})
            return dict(self._auth_state)

    def script_path(self) -> Path:
        bundled = self.bundle_root / "scripts" / "upload_to_baidu_netdisk.py"
        if bundled.exists():
            return bundled
        return self.project_root / "scripts" / "upload_to_baidu_netdisk.py"

    def check_auth(self, timeout: int = 25) -> dict:
        config = self.load_config()
        cmd = [*bypy_command(config["bypy_bin"]), "info"]
        try:
            result = subprocess.run(cmd, cwd=self.project_root, capture_output=True, text=True, timeout=timeout, check=False)
        except subprocess.TimeoutExpired as exc:
            output = ((exc.stdout or "") + "\n" + (exc.stderr or "")).strip()
            return {"ok": False, "error": "授权检测超时，请按输出中的链接完成 bypy 授权后重试", "output": output}
        except Exception as exc:
            return {"ok": False, "error": str(exc), "output": ""}
        output = ((result.stdout or "") + "\n" + (result.stderr or "")).strip()
        ok = result.returncode == 0
        if ok:
            self._auth_state.update({"status": "authorized", "message": "百度网盘授权成功", "output": output[-4000:]})
        return {"ok": ok, "returncode": result.returncode, "output": output[-4000:]}

    def enqueue_recording(
        self,
        save_file_path: str,
        record_name: str = "",
        save_type: str = "",
        split_video_by_time: bool = False,
        converts_to_mp4: bool = False,
        source: str = "auto",
        cleanup_paths: list[str] | None = None,
        anchor_id: str | None = None,
    ) -> dict:
        path = Path(str(save_file_path or "").strip()).expanduser()
        if not str(path):
            raise ValueError("上传文件路径不能为空")
        suffix = path.suffix.lower()
        if suffix and suffix not in VIDEO_EXTENSIONS:
            raise ValueError("只支持上传录制视频或音频文件")
        config = self.load_config()
        remote_dir = config["remote_dir"]
        if config.get("group_by_anchor"):
            if not anchor_id and record_name and self.resolve_anchor_id:
                anchor_id = self.resolve_anchor_id(record_name)
            if anchor_id:
                folder = f"anchor-{_safe_remote_part(anchor_id)}"
            else:
                folder = _safe_remote_part(record_name) if record_name else ""
            if folder:
                remote_dir = f"{remote_dir.rstrip('/')}/{folder}"
        item = {
            "id": uuid.uuid4().hex,
            "created_at": int(time.time()),
            "updated_at": int(time.time()),
            "status": "pending",
            "source": source,
            "record_name": record_name or path.stem,
            "save_file_path": str(path),
            "save_type": (save_type or path.suffix.lstrip(".") or "TS").upper(),
            "split_video_by_time": bool(split_video_by_time or "%03d" in path.name),
            "converts_to_mp4": bool(converts_to_mp4),
            "remote_dir": remote_dir,
            "delete_after_upload": bool(config.get("delete_after_upload")),
            "wait_timeout": int(config.get("wait_timeout") or 900),
            "retries": int(config.get("retries") or 3),
            "keep_local_days": int(config.get("keep_local_days") or 0),
            "cleanup_below_free_gb": int(config.get("cleanup_below_free_gb") or 0),
            "bypy_bin": config.get("bypy_bin") or DEFAULT_CONFIG["bypy_bin"],
            "attempts": 0,
            "error": "",
            "remote_verified": False,
            "local_deleted": False,
            "cleanup_paths": list(dict.fromkeys(str(Path(value)) for value in (cleanup_paths or []) if value)),
            "file_size": path.stat().st_size if path.exists() and path.is_file() else 0,
        }
        with self._lock:
            queue = self._load_queue()
            for old in queue:
                if (
                    old.get("save_file_path") == item["save_file_path"]
                    and old.get("remote_dir") == item["remote_dir"]
                    and old.get("status") in {"pending", "uploading", "success"}
                ):
                    return old
            queue.append(item)
            self._save_queue(queue)
        self._append_log(f"已加入上传队列：{item['save_file_path']}")
        self._ensure_worker()
        return item

    def replace_segments_with_merged(
        self, merged_file: str, segments: list[str], record_name: str = "", anchor_id: str | None = None,
    ) -> dict:
        """Archive source segments and make the merged file the only upload candidate."""
        merged = str(Path(merged_file))
        segment_paths = {str(Path(value)) for value in segments if value and str(Path(value)) != merged}
        with self._lock:
            queue = self._load_queue()
            for item in queue:
                item_path = str(Path(str(item.get("save_file_path") or "")))
                if item_path in segment_paths and item.get("status") in {"pending", "paused", "failed"}:
                    item.update({
                        "status": "cancelled", "updated_at": int(time.time()),
                        "error": "已生成完整文件，原分段不再单独上传",
                        "superseded_by": merged,
                    })
            self._save_queue(queue)
        config = self.load_config()
        if not (config.get("enabled") and config.get("auto_upload")):
            return {"item": None, "archived": len(segment_paths)}
        item = self.enqueue_recording(
            merged, record_name=record_name, save_type=Path(merged).suffix.lstrip(".").upper(),
            source="merged", cleanup_paths=sorted(segment_paths), anchor_id=anchor_id,
        )
        return {"item": item, "archived": len(segment_paths)}

    def enqueue_archive(self, groups: list[dict]) -> dict:
        config = self.load_config()
        if not config.get("enabled"):
            raise RuntimeError("请先启用百度网盘上传并完成授权")
        added = 0
        existing = 0
        for group in groups:
            anchor = str(group.get("anchor") or "历史录像")
            merged_file = group.get("merged_file")
            upload_files = [merged_file] if merged_file else (group.get("files") or [])
            cleanup_paths = [str(item.get("path") or "") for item in group.get("segments") or []] if merged_file else []
            for file_item in upload_files:
                before = len(self._load_queue())
                self.enqueue_recording(
                    str(file_item.get("path") or ""),
                    record_name=anchor,
                    save_type=Path(str(file_item.get("path") or "")).suffix.lstrip(".").upper(),
                    source="archive",
                    cleanup_paths=cleanup_paths,
                )
                after = len(self._load_queue())
                if after > before:
                    added += 1
                else:
                    existing += 1
        return {"added": added, "existing": existing, "groups": len(groups), "status": self.status()}

    def retry(self, item_id: str) -> dict:
        with self._lock:
            queue = self._load_queue()
            item = next((entry for entry in queue if entry.get("id") == item_id), None)
            if not item:
                raise IndexError("上传任务不存在")
            item.update({"status": "pending", "error": "", "updated_at": int(time.time())})
            item.update(remote_verified=False, remote_checked_at=0, verification_version=0,
                        uploaded_files=[], file_snapshots={}, local_deleted=False,
                        cleanup_error='', needs_remote_check=False, next_check_at=0)
            ledger = self._load_cleanup()
            ledger.pop(item_id, None)
            _atomic_json(self.cleanup_path, ledger)
            self._save_queue(queue)
        self._ensure_worker()
        return item

    def retry_failed_due(self) -> None:
        """Requeue exhausted transfers with persistent, capped backoff."""
        config = self.load_config()
        if not config["enabled"] or config["paused"]:
            return
        now = time.time()
        with self._lock:
            queue = self._load_queue()
            changed = False
            for item in queue:
                if item.get("status") != "failed":
                    continue
                attempts = max(1, int(item.get("attempts") or 0))
                delay = min(3600, 60 * 2 ** min(attempts - 1, 6))
                if now >= int(item.get("updated_at") or 0) + delay:
                    item.update(status="pending", updated_at=int(now))
                    changed = True
            if changed:
                self._save_queue(queue)
        self._ensure_worker()

    def pause_item(self, item_id: str) -> dict:
        with self._lock:
            queue = self._load_queue()
            item = next((entry for entry in queue if entry.get("id") == item_id), None)
            if not item:
                raise IndexError("上传任务不存在")
            if item.get("status") not in {"pending", "uploading"}:
                raise RuntimeError("只有等待中或上传中的任务可以暂停")
            item.update({"status": "paused", "updated_at": int(time.time())})
            self._save_queue(queue)
            process = self._active_processes.get(item_id)
            if process and process.poll() is None:
                process.terminate()
        self._append_log(f"已暂停上传：{item.get('save_file_path')}")
        return item

    def cancel_item(self, item_id: str) -> dict:
        with self._lock:
            queue = self._load_queue()
            item = next((entry for entry in queue if entry.get("id") == item_id), None)
            if not item:
                raise IndexError("上传任务不存在")
            if item.get("status") not in {"pending", "uploading", "paused", "failed"}:
                raise RuntimeError("当前任务不能取消")
            item.update({"status": "cancelled", "updated_at": int(time.time()), "error": ""})
            self._save_queue(queue)
            process = self._active_processes.get(item_id)
            if process and process.poll() is None:
                process.terminate()
        self._append_log(f"已取消上传：{item.get('save_file_path')}")
        return item

    def _queue_status(self, item_id: str) -> str:
        with self._lock:
            item = next((entry for entry in self._load_queue() if entry.get("id") == item_id), None)
        return str(item.get("status") or "") if item else ""

    def clear_finished(self) -> dict:
        with self._lock:
            original = self._load_queue()
            for item in original:
                self._remember_cleanup(item)
            queue = [item for item in original if item.get("status") not in {"success", "failed", "cancelled"}]
            self._save_queue(queue)
        return self.status()

    def _ensure_worker(self) -> None:
        with self._lock:
            if not self.load_config().get("enabled"):
                return
            if self._worker and self._worker.is_alive():
                return
            self._worker = threading.Thread(target=self._worker_loop, daemon=True)
            self._worker.start()

    def _worker_loop(self) -> None:
        while not self._stop.is_set():
            if self.load_config().get("paused"):
                return
            with self._lock:
                self._active_workers = {
                    item_id: worker for item_id, worker in self._active_workers.items() if worker.is_alive()
                }
                available = self.load_config()["max_concurrent_uploads"] - len(self._active_workers)
            items = self._claim_pending_items(available)
            for item in items:
                worker = threading.Thread(target=self._run_item, args=(item,), daemon=True)
                with self._lock:
                    self._active_workers[item["id"]] = worker
                worker.start()
            with self._lock:
                active = bool(self._active_workers)
            if not items and not active:
                return
            self._stop.wait(0.25)

    def _claim_pending_items(self, limit: int) -> list[dict]:
        if limit <= 0:
            return []
        claimed = []
        now = int(time.time())
        with self._lock:
            queue = self._load_queue()
            for item in queue:
                if item.get("status") != "pending":
                    continue
                item["status"] = "uploading"
                item["attempts"] = int(item.get("attempts") or 0) + 1
                item["updated_at"] = now
                claimed.append(dict(item))
                if len(claimed) >= limit:
                    break
            if claimed:
                self._save_queue(queue)
        return claimed

    def _run_item(self, item: dict) -> None:
        primary = str(item.get('save_file_path') or '')
        pattern = re.sub(r'%0?\d*d', '*', primary)
        if item.get('split_video_by_time'):
            source = Path(primary)
            prefix = source.name.split('%03d', 1)[0] if '%03d' in source.name else source.stem
            pattern = str(source.parent / f'{prefix}*{source.suffix}')
        source_files = sorted(glob.glob(pattern)) if '*' in pattern else [primary]
        converted_files = sorted(glob.glob(str(Path(pattern).with_suffix('.mp4'))))
        preferred = converted_files if item.get('converts_to_mp4') and str(item.get('save_type')).upper() == 'TS' and converted_files else source_files
        cleanup_targets = self._expand_cleanup_paths(list(item.get('cleanup_paths') or []))
        candidates = source_files + converted_files + cleanup_targets
        initial_snapshots = self._file_snapshot(candidates)
        expected_uploads = [value for value in preferred if value in initial_snapshots]
        if getattr(sys, "frozen", False):
            cmd = [sys.executable, "--upload-to-baidupan"]
        else:
            cmd = [sys.executable, str(self.script_path())]
        cmd.extend([
            "--remote-dir",
            str(item["remote_dir"]),
            "--bypy-bin",
            str(item.get("bypy_bin") or DEFAULT_CONFIG["bypy_bin"]),
            "--wait-timeout",
            str(item.get("wait_timeout") or 900),
            "--retries",
            str(item.get("retries") or 3),
            "--record_name",
            str(item.get("record_name") or Path(item["save_file_path"]).stem),
            "--save_file_path",
            str(item["save_file_path"]),
            "--save_type",
            str(item.get("save_type") or "TS"),
            "--split_video_by_time",
            str(bool(item.get("split_video_by_time"))),
            "--converts_to_mp4",
            str(bool(item.get("converts_to_mp4"))),
        ])
        self._append_log(f"开始上传：{item.get('save_file_path')}")
        with self._lock:
            self._progresses[item["id"]] = {
                "item_id": item["id"],
                "file": Path(item["save_file_path"]).name,
                "percent": 0,
                "stage": "正在准备",
                "speed_bps": 0,
                "eta_seconds": None,
                "started_at": time.time(),
            }
        try:
            if self._stop.is_set() or self._queue_status(item['id']) in {'paused', 'cancelled'}:
                return
            process = subprocess.Popen(
                cmd,
                cwd=self.project_root,
                env={**os.environ, "PYTHONUNBUFFERED": "1"},
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                errors="replace",
                bufsize=1,
            )
            with self._lock:
                self._active_processes[item["id"]] = process
                if item["id"] in self._progresses:
                    self._progresses[item["id"]]["stage"] = "正在上传"
            assert process.stdout is not None
            tail: deque[str] = deque(maxlen=20)
            uploaded_files: list[str] = []
            for line in process.stdout:
                tail.append(line.rstrip())
                self._append_log(line)
                if line.startswith('[baidupan] transfer-file: '):
                    try:
                        detail = json.loads(line.split(': ', 1)[1])
                        with self._lock:
                            self._progresses[item['id']].update(
                                file=str(detail['file']),
                                file_bytes=max(0, int(detail['file_bytes'])),
                                total_bytes=max(0, int(detail['total_bytes'])),
                                completed_bytes=max(0, int(detail['completed_bytes'])))
                    except (ValueError, KeyError, TypeError):
                        pass
                uploaded = re.search(r"^\[baidupan\] uploaded: (.+?) -> ", line.rstrip())
                if uploaded:
                    uploaded_files.append(uploaded.group(1))
                percent = re.search(r"(?<!\d)(100|\d{1,2})(?:\.\d+)?%", line)
                if percent:
                    with self._lock:
                        if item["id"] in self._progresses:
                            progress = self._progresses[item["id"]]
                            value = int(percent.group(1))
                            elapsed = max(0.1, time.time() - float(progress.get("started_at") or time.time()))
                            size = int(progress.get('total_bytes') or item.get("file_size") or 0)
                            completed = int(progress.get('completed_bytes') or 0) + int(progress.get('file_bytes') or size) * value / 100
                            overall = min(100, max(0, completed * 100 / size)) if size else value
                            speed = completed / elapsed if completed > 0 else 0
                            progress.update({
                                "percent": overall,
                                "stage": "正在确认远端文件" if value >= 100 else "正在上传",
                                "speed_bps": int(speed),
                                "eta_seconds": int((size - completed) / speed) if speed > 0 and value < 100 else 0 if value >= 100 else None,
                            })
            return_code = process.wait()
            current_status = self._queue_status(item["id"])
            if current_status in {"paused", "cancelled"}:
                return
            if return_code == 0:
                if uploaded_files and set(uploaded_files) != set(expected_uploads):
                    raise ValueError('实际上传清单与录制文件清单不一致，已保留全部本地文件')
                uploaded_files = list(dict.fromkeys(expected_uploads))
                self._progresses[item['id']]['stage'] = '正在核对网盘文件与本地指纹'
                self._verify_remote_paths(item, uploaded_files, initial_snapshots)
                if self._queue_status(item['id']) in {'paused', 'cancelled'}:
                    return
                uploaded_snapshots = {key: initial_snapshots[key] for key in uploaded_files if key in initial_snapshots}
                current_uploaded = self._file_snapshot(list(uploaded_snapshots))
                if current_uploaded != uploaded_snapshots:
                    raise ValueError('上传过程中本地文件发生变化，已保留本地文件')
                final_snapshots = {**self._file_snapshot(cleanup_targets), **uploaded_snapshots}
                self._finish_item(item["id"], "success", "", remote_verified=True, uploaded_files=uploaded_files,
                                  file_snapshots=final_snapshots)
                self._append_log(f"上传完成：{item.get('save_file_path')}")
                self._cleanup_uploaded_files()
            else:
                self._finish_item(item["id"], "failed", "\n".join(tail)[-2000:] or f"退出码 {return_code}")
                self._append_log(f"上传失败：{item.get('save_file_path')}")
        except Exception as exc:
            if self._queue_status(item['id']) not in {'paused', 'cancelled'}:
                self._finish_item(item["id"], "failed", str(exc))
            self._append_log(f"上传异常：{exc}")
        finally:
            with self._lock:
                self._active_processes.pop(item["id"], None)
                self._progresses.pop(item["id"], None)

    def _finish_item(self, item_id: str, status: str, error: str, remote_verified: bool = False, uploaded_files: list[str] | None = None, file_snapshots: dict | None = None) -> None:
        with self._lock:
            queue = self._load_queue()
            for item in queue:
                if item.get("id") == item_id:
                    item["status"] = status
                    item["error"] = error
                    item["updated_at"] = int(time.time())
                    item["remote_verified"] = bool(remote_verified)
                    if remote_verified:
                        item.update(remote_checked_at=int(time.time()), verification_version=1)
                        item['file_snapshots'] = file_snapshots if file_snapshots is not None else self._file_snapshot([*(uploaded_files or []), *self._expand_cleanup_paths(list(item.get('cleanup_paths') or []))])
                    if uploaded_files:
                        item["uploaded_files"] = list(dict.fromkeys(uploaded_files))
                        history = self._load_history()
                        for value in uploaded_files:
                            history[str(Path(value))] = {"uploaded_at": int(time.time()), "remote_dir": item.get("remote_dir", "")}
                        _atomic_json(self.history_path, history)
                    self._remember_cleanup(item)
                    break
            self._save_queue(queue)

    def _cleanup_uploaded_files(self) -> None:
        with self._lock:
            if not self.load_config().get("delete_after_upload"):
                return
            queue = self._load_queue()
            ledger = self._load_cleanup()
            entries = dict(ledger)
            for queued in queue:
                if queued.get("id") in ledger:
                    queued.setdefault("file_snapshots", ledger[queued["id"]].get("file_snapshots", {}))
                retained = ledger.get(queued['id'], {})
                entries[queued["id"]] = {**queued, **retained} if queued.get('status') == 'success' and retained.get('updated_at') == queued.get('updated_at') else queued
            protected = {str(p) for queued in queue if queued.get("status") in {"pending", "uploading", "paused"}
                         for p in [*(queued.get("uploaded_files") or [queued.get("save_file_path")]),
                                   *self._expand_cleanup_paths(list(queued.get("cleanup_paths") or []))] if p}
            changed = False
            ledger_changed = False
            now = time.time()
            for item in entries.values():
                if not (item.get("status") == "success" and item.get("remote_verified") and item.get("delete_after_upload")):
                    continue
                if item.get("local_deleted"):
                    if ledger.pop(item["id"], None) is not None:
                        ledger_changed = True
                    continue
                paths = [Path(str(value)) for value in item.get("uploaded_files") or [item.get("save_file_path") or ""]]
                paths.extend(Path(str(value)) for value in self._expand_cleanup_paths(list(item.get("cleanup_paths") or [])))
                paths = list(dict.fromkeys(paths))
                existing = [path for path in paths if path.exists() and path.is_file()]
                if any(str(path) in protected or path.is_symlink() for path in existing):
                    continue
                snapshots = item.get("file_snapshots")
                current_snapshots = self._file_snapshot([str(path) for path in existing])
                if existing and not snapshots:
                    item.update(cleanup_error='缺少原始文件指纹，需重新上传后清理', needs_remote_check=False)
                    ledger[item['id']] = dict(item)
                    ledger_changed = True
                    continue
                if snapshots is not None and any(snapshots.get(str(path)) != current_snapshots.get(str(path))
                                                 or str(path) not in current_snapshots for path in existing):
                    message = "本地文件在上传后发生变化，已跳过清理"
                    if item.get("cleanup_error") != message:
                        item["cleanup_error"] = message
                        changed = True
                        if item["id"] in ledger:
                            ledger[item["id"]] = item
                            ledger_changed = True
                    continue
                if existing:
                    keep_seconds = int(item.get("keep_local_days") or 0) * 86400
                    uploaded_at = int(item.get("updated_at") or item.get("created_at") or 0)
                    if keep_seconds and uploaded_at and now - uploaded_at < keep_seconds:
                        continue
                    threshold = int(item.get("cleanup_below_free_gb") or 0) * 1024 ** 3
                    if threshold and shutil.disk_usage(existing[0].parent).free >= threshold:
                        continue
                    if item.get('verification_version') != 1 or now - float(item.get('remote_checked_at') or 0) > 300:
                        item.update(needs_remote_check=True)
                        ledger[item['id']] = dict(item)
                        ledger_changed = True
                        continue
                try:
                    for path in existing:
                        path.unlink()
                        self._append_log(f"远端已确认，已清理本地文件：{path}")
                    item["local_deleted"] = True
                    item["deleted_at"] = int(now)
                    changed = True
                    if ledger.pop(item["id"], None) is not None:
                        ledger_changed = True
                except OSError as exc:
                    item["cleanup_error"] = str(exc)
                    changed = True
                    if item["id"] in ledger:
                        ledger[item["id"]] = item
                        ledger_changed = True
            if changed:
                for queued in queue:
                    merged = entries.get(queued['id'], {})
                    if queued.get('status') == 'success' and merged.get('updated_at') == queued.get('updated_at'):
                        queued.update(merged)
                self._save_queue(queue)
            if ledger_changed:
                _atomic_json(self.cleanup_path, ledger)
