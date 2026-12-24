"""Run the LiveRecorder local visual control panel."""

from __future__ import annotations

import argparse
import json
import mimetypes
import os
import re
import secrets
import shutil
import subprocess
import sys
import threading
import time
import webbrowser
from concurrent.futures import ThreadPoolExecutor, as_completed
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from desktop_anchors import AnchorStore
from desktop_baidupan import BaiduPanUploadManager
from desktop_core import RecorderProcess, RoomStore, SettingsStore, normalize_recorder_anchor_name
from desktop_media_library import MediaLibrary, RecentRecordingCache, group_recordings, media_audio_command, merge_recording_group, scan_recordings
from desktop_integrity import MediaIntegrityStore
from desktop_gifts import GiftLedger
from desktop_chat_archive import ChatArchive
from desktop_tasks import RecordingTaskQueue
from desktop_update import UpdateManager
from desktop_work_pull import WorkPullManager


BUNDLE_ROOT = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
PROJECT_ROOT = Path(os.environ.get("LIVERECORDER_DATA_ROOT", Path(__file__).resolve().parent)).resolve()
STATIC_FILE = BUNDLE_ROOT / "desktop" / "ui-dist" / "index.html"
APP_VERSION = os.environ.get("BOLU_APP_VERSION") or os.environ.get("npm_package_version") or "0.1.0"
BUILD_COMMIT = os.environ.get("BOLU_BUILD_COMMIT", "").strip()


class LazyDouyinInteraction:
    def __init__(self, on_event=None):
        self._manager = None
        self._cookie = ""
        self._security: dict = {}
        self._anonymous_live_access = True
        self._on_event = on_event

    def _load(self):
        if self._manager is None:
            from desktop_douyin import DouyinInteractionManager

            self._manager = DouyinInteractionManager(on_event=self._on_event)
            if self._cookie or self._security:
                self._manager.set_auth(self._cookie, self._security, self._anonymous_live_access)
        return self._manager

    def set_auth(self, cookie: str, security: dict | None = None, anonymous_live_access: bool = True) -> None:
        self._cookie = cookie
        self._security = security or {}
        self._anonymous_live_access = bool(anonymous_live_access)
        if self._manager is not None:
            self._manager.set_auth(cookie, self._security, self._anonymous_live_access)

    def set_live_access_mode(self, anonymous: bool) -> None:
        self._anonymous_live_access = bool(anonymous)
        if self._manager is not None:
            self._manager.set_live_access_mode(self._anonymous_live_access)

    def status(self) -> dict:
        if self._manager is None:
            return {
                "connected": bool(self._cookie),
                "access_mode": "anonymous" if self._anonymous_live_access or not self._cookie else "authenticated",
                "account_connected": bool(self._cookie),
                "anonymous_live_access": self._anonymous_live_access,
                "public_access": True,
                "listening": False,
                "listening_anchor_id": "",
                "listening_event_cursor": 0,
                "room_url": "",
                "can_send": bool(
                    self._cookie
                    and self._security.get("ticket")
                    and self._security.get("ts_sign")
                    and self._security.get("private_key")
                ),
                "audio_playing": False,
            }
        return self._manager.status()

    def events(self, cursor: int = 0) -> dict:
        return {"cursor": 0, "events": []} if self._manager is None else self._manager.events(cursor)

    def start_listening(self, room_url: str, room_identity: dict | None = None) -> dict:
        return self._load().start_listening(room_url, room_identity=room_identity)

    def stop_listening(self) -> dict:
        return self.status() if self._manager is None else self._manager.stop_listening()

    def send_chat(self, content: str) -> dict:
        return self._load().send_chat(content)

    def audio_source(self, room_url: str, quality: str = "原画", room_identity: dict | None = None) -> dict:
        return self._load().audio_source(room_url, quality, room_identity=room_identity)

    def start_audio_stream(self, stream_id: str):
        return self._load().start_audio_stream(stream_id)

    def finish_audio_stream(self, process) -> None:
        if self._manager is not None:
            self._manager.finish_audio_stream(process)

    def stop_audio(self) -> None:
        if self._manager is not None:
            self._manager.stop_audio()

    def gift_rank(self, room_url: str) -> dict:
        return self._load().gift_rank(room_url)

    def resolve_live_room(self, value: str) -> dict:
        return self._load().resolve_live_room(value)

    def confirm_live_presence(self, anchor: dict) -> dict | None:
        return self._load().confirm_live_presence(anchor)

    def search_users(self, keyword: str, limit: int = 12) -> dict:
        return self._load().search_users(keyword, limit)


class AppState:
    enable_live_chat_monitor = False

    def __init__(self):
        self.rooms = RoomStore(PROJECT_ROOT / "config" / "URL_config.ini")
        self.anchors = AnchorStore(PROJECT_ROOT / "config" / "anchors.json")
        self.anchors.import_rooms(self.rooms.list())
        self.sync_recording_rooms()
        self.settings = SettingsStore(PROJECT_ROOT / "config" / "config.ini")
        self.updates = UpdateManager(PROJECT_ROOT / "config" / "update.json", APP_VERSION, BUILD_COMMIT)
        self._recording_candidates: dict[str, dict] = {}
        self._recordings = RecentRecordingCache()
        self.integrity = MediaIntegrityStore(PROJECT_ROOT / "config" / "media_integrity.json")
        self.recorder = RecorderProcess(PROJECT_ROOT, on_log=self._on_recorder_log, resolve_anchor_id=self.anchors.find_id_by_name)
        self._anchor_refresh_lock = threading.Lock()
        self._anchor_refresh_started = False
        self.gifts = GiftLedger(PROJECT_ROOT / "config" / "gift_ledger.json")
        self.chat_archive = ChatArchive(PROJECT_ROOT / 'chat_archives')
        self._manual_chat_anchor = None
        self._chat_error_at = 0.0
        self.interaction = LazyDouyinInteraction(on_event=self._on_interaction_event)
        self.work_pull = WorkPullManager(PROJECT_ROOT / "douyin_work_pull" / "state.json", self.output_path())
        self._last_upload_reconcile = 0.0
        self._disk_stop_triggered = False
        self._replay_candidates: dict[str, dict] = {}
        self._gift_monitors: dict[str, object] = {}
        self._live_chat_monitor_ids: set[str] = set()
        self._gift_monitor_lock = threading.RLock()
        self.uploads = BaiduPanUploadManager(
            PROJECT_ROOT, BUNDLE_ROOT, resolve_anchor_id=self.anchors.find_id_by_name,
        )
        self.recording_tasks = RecordingTaskQueue(
            PROJECT_ROOT / 'config' / 'recording_tasks.json', self._process_recording_task)

    def sync_recording_rooms(self) -> list[dict]:
        return self.rooms.sync_from_anchors(self.anchors.list())

    def _chat_call(self, method: str, *args):
        archive = getattr(self, 'chat_archive', None)
        if archive is None:
            return None
        try:
            return getattr(archive, method)(*args)
        except Exception as exc:
            now = time.time()
            if now - getattr(self, '_chat_error_at', 0) > 60:
                self._chat_error_at = now
                self.recorder._append_log(f'桌面控制台：弹幕本地归档失败，录制不受影响：{exc}')
            return None

    def _on_interaction_event(self, event: dict) -> None:
        try:
            self.gifts.record(event)
        finally:
            anchor = getattr(self, '_manual_chat_anchor', None)
            if not anchor:
                return
            disconnected = (
                event.get('type') == 'system'
                and event.get('message') == '弹幕监听已断开，请重新连接'
            )
            if disconnected:
                self._end_manual_chat('interrupted')
                return
            identity = self._chat_call('begin', anchor, 'manual')
            if identity:
                self._chat_call('record', identity, event)

    def _end_manual_chat(self, state: str = 'completed') -> None:
        anchor = getattr(self, '_manual_chat_anchor', None)
        self._manual_chat_anchor = None
        if anchor:
            self._chat_call('end', anchor['id'], 'manual', state)

    def anchor_live_url(self, anchor_id: str) -> str:
        anchor = self.anchors.get(anchor_id)
        live_url = str(anchor.get("live_url") or "").strip()
        profile_url = str(anchor.get("profile_url") or "").strip()
        value = live_url or (profile_url if "live.douyin.com/" in profile_url else "")
        if not value:
            raise ValueError("该主播还没有可用直播间地址，请先自动补全")
        return value

    def anchor_works_url(self, anchor_id: str) -> str:
        anchor = self.anchors.get(anchor_id)
        value = str(anchor.get("profile_url") or anchor.get("sec_user_id") or "").strip()
        if not value:
            raise ValueError("该主播还没有作品主页或 sec_user_id")
        return value

    @staticmethod
    def _resolution_status(live_room: dict) -> tuple[str, str]:
        if live_room.get("is_live") and not (live_room.get("room_url") or live_room.get("web_rid")):
            return "incomplete", "检测到开播，但未获得直播间地址或 web_rid"
        return ("live" if live_room.get("is_live") else "offline"), ""

    def resolve_anchor(self, anchor_id: str) -> tuple[dict, dict]:
        anchor = self.anchors.get(anchor_id)
        stable_profile = (
            f"https://www.douyin.com/user/{anchor.get('sec_user_id')}"
            if anchor.get("sec_user_id") else ""
        )
        value = str(stable_profile or anchor.get("profile_url") or anchor.get("live_url") or "").strip()
        live_room = self.interaction.resolve_live_room(value)
        verified_offline_identity = False
        candidate_live_url = str(live_room.get("room_url") or "").strip()
        candidate_web_rid = str(live_room.get("web_rid") or "").strip()
        identity_rotated = bool(
            candidate_live_url
            and (
                candidate_live_url != str(anchor.get("live_url") or "").strip()
                or candidate_web_rid != str(anchor.get("web_rid") or "").strip()
                or not anchor.get("room_id")
            )
        )
        # Profile responses may expose a newly rotated web RID while offline, but
        # that value alone can also be a placeholder.  Resolve the candidate as a
        # live-room URL and only accept it when Douyin returns a concrete room id
        # belonging to the same stable account.  This prevents a stale saved room
        # id from poisoning the recorder's reflow fallback after the next launch.
        if not live_room.get("is_live") and identity_rotated:
            try:
                candidate = self.interaction.resolve_live_room(candidate_live_url)
                same_sec_uid = bool(
                    anchor.get("sec_user_id")
                    and candidate.get("sec_anchor_id") == anchor.get("sec_user_id")
                )
                same_platform_id = bool(
                    anchor.get("platform_user_id")
                    and str(candidate.get("anchor_id") or "") == str(anchor.get("platform_user_id") or "")
                )
                verified_offline_identity = bool(
                    candidate.get("input_type") == "live_room"
                    and candidate.get("room_id")
                    and (same_sec_uid or same_platform_id)
                )
                if verified_offline_identity:
                    profile_fields = {
                        key: live_room.get(key)
                        for key in ("nickname", "profile_url", "source_url")
                        if live_room.get(key)
                    }
                    live_room = {**live_room, **candidate, **profile_fields}
            except Exception:
                # Keep the last confirmed live identity when verification is
                # unavailable; the normal refresh loop will try again later.
                pass
        # Profile live_status can lag or omit radio-room activity. Verify the
        # saved creator's current room before accepting a negative profile result.
        verify_presence = getattr(self.interaction, 'confirm_live_presence', None)
        if not live_room.get('is_live') and callable(verify_presence):
            try:
                proof = verify_presence(anchor)
                if proof and proof.get('is_live'):
                    live_room = {**live_room, **proof}
            except Exception:
                # A secondary probe failure is not positive evidence; retain
                # the primary result rather than marking every room live.
                pass
        status, error = self._resolution_status(live_room)
        confirmed_live = bool(live_room.get("is_live"))
        resolved_live_url = str(live_room.get("room_url") or "").strip()
        resolved_web_rid = str(live_room.get("web_rid") or "").strip()
        resolved_room_id = str(live_room.get("room_id") or "").strip()
        updates = {
            "profile_url": live_room.get("profile_url") or live_room.get("source_url") or anchor.get("profile_url", ""),
            "platform_user_id": live_room.get("anchor_id", "") or anchor.get("platform_user_id", ""),
            "sec_user_id": live_room.get("sec_anchor_id", "") or anchor.get("sec_user_id", ""),
            # An offline profile response can contain a stable placeholder web RID
            # that is not the creator's most recent live room. Never let that
            # overwrite a previously confirmed room; the next confirmed live
            # response will rotate all three identifiers together.
            "live_url": resolved_live_url if resolved_live_url and (confirmed_live or verified_offline_identity or not anchor.get("live_url")) else anchor.get("live_url", ""),
            "web_rid": resolved_web_rid if resolved_web_rid and (confirmed_live or verified_offline_identity or not anchor.get("web_rid")) else anchor.get("web_rid", ""),
            "room_id": resolved_room_id if resolved_room_id and (confirmed_live or verified_offline_identity or not anchor.get("room_id")) else anchor.get("room_id", ""),
            "last_live_status": status,
            "last_resolved_at": int(time.time()),
            "last_check_error": error,
        }
        if live_room.get("nickname"):
            updates["name"] = live_room["nickname"]
        return self.anchors.update(anchor_id, updates), live_room

    def repair_incomplete_anchors(self) -> list[dict]:
        results = []
        for anchor in self.anchors.list():
            if anchor.get("enabled_recording") is False:
                continue
            if anchor.get("live_url") or "live.douyin.com/" in str(anchor.get("profile_url") or ""):
                continue
            try:
                updated, live_room = self.resolve_anchor(str(anchor.get("id") or ""))
                results.append({"anchor": updated, "live_room": live_room, "ok": True})
            except Exception as exc:
                updated = self.anchors.update(str(anchor.get("id") or ""), {
                    "last_live_status": "error", "last_resolved_at": int(time.time()), "last_check_error": str(exc),
                })
                results.append({"anchor": updated, "live_room": None, "ok": False, "error": str(exc)})
        if results:
            self.sync_recording_rooms()
        return results

    def _on_recorder_log(self, line: str) -> None:
        candidate_match = re.search(r"(?P<name>.+?)\s+准备开始录制(?:视频|音频):\s*(?P<path>.+)$", line.strip())
        if candidate_match:
            record_name = normalize_recorder_anchor_name(candidate_match.group("name"))
            self._recording_candidates[record_name] = {
                "record_name": record_name,
                "anchor_id": self.anchors.find_id_by_name(record_name) if hasattr(self, "anchors") else None,
                "save_file_path": candidate_match.group("path").strip(),
                "created_at": time.time(),
                "settings": dict(self.settings.load()),
            }
            threading.Thread(target=self._start_gift_monitor, args=(record_name,), daemon=True, name=f"gift-monitor-{record_name}").start()
            return
        if line.startswith('桌面控制台：录制服务已退出'):
            for name in list(self._recording_candidates):
                self._enqueue_recording_finalization(name)
            return
        if not any(marker in line for marker in ('直播录制完成', '直播录制出错', '录制文件已关闭')):
            return
        completed_match = re.search(r"^(?P<name>.+?)\s+\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2}\s+(?:直播录制完成|直播录制出错|录制文件已关闭)", line.strip())
        completed_name = normalize_recorder_anchor_name(completed_match.group("name")) if completed_match else ""
        if completed_name:
            self._enqueue_recording_finalization(completed_name)

    def _enqueue_recording_finalization(self, completed_name: str) -> None:
        candidate = self._recording_candidates.pop(completed_name, None)
        self._stop_gift_monitor(completed_name)
        if not candidate:
            return
        settings = candidate.get('settings') or self.settings.load()
        self.recording_tasks.enqueue(
            "finalize_recording",
            {"candidate": candidate, "settings": settings},
            dedupe_key=str(candidate.get("save_file_path") or ""),
        )
        self.recorder._append_log(f"桌面控制台：已创建可恢复的录像整理任务：{completed_name}")

    def _process_recording_task(self, task: dict) -> None:
        if task.get("kind") != "finalize_recording":
            raise ValueError(f"不支持的录像任务类型：{task.get('kind')}")
        payload = task.get("payload") or {}
        candidate = payload.get("candidate") or {}
        settings = payload.get("settings") or {}
        if bool(settings.get("split_enabled")):
            self._merge_and_enqueue_completed_recording(candidate, settings)
            return
        try:
            integrity = self.integrity.inspect(str(candidate.get("save_file_path") or ""))
            if integrity.get("status") == "failed":
                raise RuntimeError(f"录像完整性检查失败：{integrity.get('error')}")
            config = self.uploads.load_config()
            if config.get('enabled') and config.get('auto_upload'):
                self.uploads.enqueue_recording(
                    str(candidate.get("save_file_path") or ""),
                    record_name=str(candidate.get("record_name") or ""),
                    save_type=str(settings.get("format") or ""),
                    split_video_by_time=False,
                    converts_to_mp4=bool(settings.get("convert_to_mp4")),
                    source="recording",
                    anchor_id=candidate.get("anchor_id"),
                )
            self.recorder._append_log(f"桌面控制台：本地录像整理完成：{candidate.get('save_file_path')}")
        except Exception as exc:
            self.recorder._append_log(f"桌面控制台：录像整理失败，将由任务队列重试：{exc}")
            raise

    def _start_gift_monitor(self, record_name: str) -> None:
        if not hasattr(self, "anchors") or not hasattr(self, "_gift_monitor_lock"):
            return
        anchor_id = self.anchors.find_id_by_name(record_name)
        if not anchor_id:
            self.recorder._append_log(
                f"桌面控制台：{record_name} 礼物统计与本地弹幕归档未启动："
                "录像昵称无法唯一匹配主播资料，请检查主播历史昵称或同名记录"
            )
            return
        try:
            anchor = self.anchors.get(anchor_id)
            room_url = self.anchor_live_url(anchor_id)
            with self._gift_monitor_lock:
                if anchor_id in self._gift_monitors:
                    return
                candidate = self._recording_candidates.get(record_name)
                if not candidate:
                    return
                context = self.gifts.begin(anchor, room_url)
                archive_id = self._chat_call('begin', anchor, 'recording', candidate.get('save_file_path', ''))
                def record_event(event):
                    try:
                        self.gifts.record(event, context)
                    finally:
                        if archive_id:
                            self._chat_call('record', archive_id, event)
                from desktop_douyin import DouyinInteractionManager
                manager = DouyinInteractionManager(on_event=record_event)
                self._gift_monitors[anchor_id] = manager
                manager.start_listening(room_url, room_identity={**anchor})
            self.recorder._append_log(f"桌面控制台：已自动开始 {record_name} 的礼物统计与本地弹幕归档")
        except Exception as exc:
            with self._gift_monitor_lock:
                self._gift_monitors.pop(anchor_id, None)
            self._chat_call('end', anchor_id, 'recording', 'failed')
            self.recorder._append_log(f"桌面控制台：{record_name} 礼物监听启动失败：{exc}")

    def _stop_gift_monitor(self, record_name: str) -> None:
        if not hasattr(self, "anchors") or not hasattr(self, "_gift_monitor_lock"):
            return
        anchor_id = self.anchors.find_id_by_name(record_name)
        with self._gift_monitor_lock:
            manager = self._gift_monitors.pop(anchor_id or "", None)
            if hasattr(self, "_live_chat_monitor_ids"):
                self._live_chat_monitor_ids.discard(anchor_id or "")
        if manager and manager != "shared":
            try:
                manager.stop_listening()
                self.recorder._append_log(f"桌面控制台：已结束 {record_name} 的本场礼物统计")
            except Exception:
                pass
        if anchor_id:
            self._chat_call('end', anchor_id, 'recording')

    def _start_live_chat_monitor(self, anchor: dict, live_room: dict | None = None) -> bool:
        if not getattr(self, "enable_live_chat_monitor", True):
            return False
        if not hasattr(self, "_gift_monitor_lock") or not hasattr(self, "_gift_monitors"):
            return False
        anchor_id = str(anchor.get("id") or "").strip()
        if not anchor_id:
            return False
        record_name = str(anchor.get("name") or "主播").strip() or "主播"
        room_url = str((live_room or {}).get("room_url") or anchor.get("live_url") or "").strip()
        if not room_url and hasattr(self, "anchors"):
            try:
                room_url = self.anchor_live_url(anchor_id)
            except Exception:
                room_url = ""
        if not room_url:
            return False
        try:
            with self._gift_monitor_lock:
                if anchor_id in self._gift_monitors:
                    return False
                context = self.gifts.begin(anchor, room_url)
                archive_id = self._chat_call('begin', anchor, 'recording', '')

                def record_event(event):
                    try:
                        self.gifts.record(event, context)
                    finally:
                        disconnected = (
                            event.get('type') == 'system'
                            and event.get('message') == '弹幕监听已断开，请重新连接'
                        )
                        if disconnected:
                            with self._gift_monitor_lock:
                                if anchor_id in getattr(self, "_live_chat_monitor_ids", set()):
                                    self._gift_monitors.pop(anchor_id, None)
                                    self._live_chat_monitor_ids.discard(anchor_id)
                            self._chat_call('end', anchor_id, 'recording', 'interrupted')
                        elif archive_id:
                            self._chat_call('record', archive_id, event)

                from desktop_douyin import DouyinInteractionManager
                manager = DouyinInteractionManager(on_event=record_event)
                self._gift_monitors[anchor_id] = manager
                if not hasattr(self, "_live_chat_monitor_ids"):
                    self._live_chat_monitor_ids = set()
                self._live_chat_monitor_ids.add(anchor_id)
                manager.start_listening(room_url, room_identity={**anchor})
            self.recorder._append_log(f"桌面控制台：已自动开始 {record_name} 的纯监听弹幕归档与礼物统计（未录视频）")
            return True
        except Exception as exc:
            with self._gift_monitor_lock:
                self._gift_monitors.pop(anchor_id, None)
                if hasattr(self, "_live_chat_monitor_ids"):
                    self._live_chat_monitor_ids.discard(anchor_id)
            self._chat_call('end', anchor_id, 'recording', 'failed')
            self.recorder._append_log(f"桌面控制台：{record_name} 纯监听弹幕归档启动失败：{exc}")
            return False

    def _stop_live_chat_monitor(self, anchor_id: str, record_name: str = "") -> None:
        if not hasattr(self, "_gift_monitor_lock") or not hasattr(self, "_gift_monitors"):
            return
        with self._gift_monitor_lock:
            live_ids = getattr(self, "_live_chat_monitor_ids", None)
            if not live_ids or anchor_id not in live_ids:
                return
            live_ids.discard(anchor_id)
            manager = self._gift_monitors.pop(anchor_id, None)
        if manager and manager != "shared":
            try:
                manager.stop_listening()
                label = record_name or anchor_id
                self.recorder._append_log(f"桌面控制台：{label} 已下播，已结束纯监听弹幕归档与礼物统计")
            except Exception:
                pass
        self._chat_call('end', anchor_id, 'recording')

    def _sync_live_chat_monitor(self, anchor: dict, live_room: dict | None = None) -> None:
        if not getattr(self, "enable_live_chat_monitor", True):
            return
        if not hasattr(self, "_gift_monitor_lock") or not hasattr(self, "_gift_monitors"):
            return
        anchor_id = str(anchor.get("id") or "").strip()
        if not anchor_id:
            return
        record_name = str(anchor.get("name") or "").strip()
        enabled = bool(anchor.get("enabled_recording", True))
        is_live = bool((live_room or {}).get("is_live")) or anchor.get("last_live_status") == "live"
        is_offline = (live_room is not None and live_room.get("is_live") is False) or anchor.get("last_live_status") == "offline"
        if enabled and not self.recorder.is_running and is_live:
            self._start_live_chat_monitor(anchor, live_room)
        elif not enabled or is_offline:
            self._stop_live_chat_monitor(anchor_id, record_name)

    def stop_all_gift_monitors(self) -> None:
        with self._gift_monitor_lock:
            managers = list(self._gift_monitors.values())
            self._gift_monitors.clear()
            if hasattr(self, "_live_chat_monitor_ids"):
                self._live_chat_monitor_ids.clear()
        for manager in managers:
            try:
                manager.stop_listening()
            except Exception:
                pass
        self._chat_call('end', '', 'recording')

    def _merge_and_enqueue_completed_recording(self, candidate: dict, settings: dict) -> None:
        """Finalize only this closed recording batch; uploading is optional."""
        record_name = str(candidate.get("record_name") or "")
        candidate_path = Path(str(candidate.get("save_file_path") or ""))
        candidate_base = re.sub(r"_(?:%0?3d|\d{3,})$", "", candidate_path.stem)
        try:
            groups = self.recording_archive_groups()
            group = next((item for item in groups if any(
                Path(str(segment.get("path") or "")).resolve() == candidate_path.resolve()
                for segment in item.get("segments") or []
            )), None)
            if not group:
                group = next((item for item in groups if (
                    Path(str(item.get("id") or "")).resolve() == (candidate_path.parent / candidate_base).resolve()
                )), None)
            if not group:
                raise RuntimeError('未找到该批次录像文件，保留整理任务等待重试')
            config = self.uploads.load_config()
            auto_upload = bool(config.get('enabled') and config.get('auto_upload'))
            if group and int(group.get("segment_count") or 0) > 1:
                merged = group.get("merged_file") or merge_recording_group(group, minimum_age_seconds=0)
                integrity = self.integrity.inspect(str(merged.get("path") or ""))
                if integrity.get("status") == "failed":
                    raise RuntimeError(f"完整文件校验失败：{integrity.get('error')}")
                if auto_upload:
                    self.uploads.replace_segments_with_merged(
                        str(merged.get("path") or ""),
                        [str(item.get("path") or "") for item in group.get("segments") or []],
                        record_name=record_name,
                        anchor_id=candidate.get("anchor_id"),
                    )
                self._recordings.invalidate()
                self.recorder._append_log(f"桌面控制台：分段本地合并完成{'，已加入上传队列' if auto_upload else ''}：{merged.get('path')}")
                return
            segments = group.get('segments') or []
            for segment in segments:
                integrity = self.integrity.inspect(str(segment.get('path') or ''))
                if integrity.get('status') == 'failed':
                    raise RuntimeError(f"录像完整性检查失败：{integrity.get('error')}")
            if auto_upload:
                self.uploads.enqueue_recording(
                    str(candidate_path), record_name=record_name,
                    save_type=str(settings.get("format") or ""), split_video_by_time=True,
                    converts_to_mp4=bool(settings.get("convert_to_mp4")), source="recording",
                    anchor_id=candidate.get("anchor_id"),
                )
            self._recordings.invalidate()
            self.recorder._append_log(f"桌面控制台：本地录像整理完成，无需合并：{candidate_path.name}")
        except Exception as exc:
            self.recorder._append_log(f"桌面控制台：分段整理失败，原文件已保留，任务将重试：{exc}")
            raise

    def media_library(self) -> dict:
        library = MediaLibrary(self.output_path()).scan()
        results = self.integrity.results()
        for anchor in library.get("anchors", []):
            for item in anchor.get("files", []):
                item["integrity"] = results.get(str(Path(item["path"]).resolve()))
            for session in anchor.get("recording_sessions", []):
                # Session history includes files beyond the media browser's per-anchor limit.
                for item in session.get("files", []):
                    item["integrity"] = results.get(str(Path(item["path"]).resolve()))
                session["gifts"] = self.gifts.stats(
                    anchor_name=str(anchor.get("anchor") or ""),
                    started_at=max(0, float(session.get("started_at") or 0) - 30),
                    ended_at=float(session.get("latest_modified") or 0) + 300,
                )
        return library

    def force_record_anchor(self, anchor_id: str) -> dict:
        if not self.recorder.is_running:
            raise RuntimeError("请先启动录制服务，再对单个主播立即重试")
        if self.storage_status().get('level') == 'critical':
            raise RuntimeError("磁盘空间已达到停止阈值，请释放空间后重试")
        anchor = self.anchors.get(anchor_id)
        resolution_error = ''
        try:
            anchor, _ = self.resolve_anchor(anchor_id)
        except Exception:
            resolution_error = '主页解析失败，使用已保存的房间信息重试'
        if not anchor.get('live_url'):
            raise ValueError("暂无可用直播间地址，请先补全主播信息")
        anchor = self.anchors.update(anchor_id, {'enabled_recording': True})
        self.sync_recording_rooms()
        sent = self.recorder.retry_anchor(anchor, '手动强制检查录制')
        return {'requested': sent, 'message': resolution_error or (
            '已请求立即检查并录制；若主播未开播，将继续监控' if sent else '该主播正在正常录制，或已在重试冷却期内')}

    def check_anchors_live_status(self, enabled_only: bool = False) -> dict:
        results = []
        def check(anchor):
            anchor_id = anchor.get("id", "")
            live_room = None
            try:
                updated, live_room = self.resolve_anchor(anchor_id)
                return {"anchor": updated, "live_room": live_room, "ok": True}
            except Exception as exc:
                updates = {"last_resolved_at": int(time.time()), "last_live_status": "error", "last_check_error": str(exc)}
                try:
                    updated = self.anchors.update(anchor_id, updates)
                except Exception:
                    updated = anchor
                return {"anchor": updated, "live_room": None, "ok": False, "error": str(exc)}
        anchors = [anchor for anchor in self.anchors.list()
                   if not enabled_only or anchor.get('enabled_recording', True)]
        with ThreadPoolExecutor(max_workers=4, thread_name_prefix='anchor-check') as pool:
            for future in as_completed([pool.submit(check, anchor) for anchor in anchors]):
                item = future.result()
                results.append(item)
                if item['ok']:
                    if self.recorder.is_running and item['anchor'].get('enabled_recording', True):
                        self.sync_recording_rooms()
                        self.recorder.observe_anchor(item['anchor'])
                    self._sync_live_chat_monitor(item['anchor'], item.get('live_room'))
        self.sync_recording_rooms()
        return {"results": results, "anchors": self.anchors.list(), "rooms": self.rooms.list(), "checked_at": int(time.time())}

    def start_anchor_refresh(self, initial_delay: float = 8, interval: float = 30) -> None:
        """Continuously refresh rotating Douyin room identities in the background."""
        with self._anchor_refresh_lock:
            if self._anchor_refresh_started:
                return
            self._anchor_refresh_started = True

        def refresh_loop() -> None:
            time.sleep(max(0, initial_delay))
            while True:
                try:
                    self.storage_status(enforce=True)
                    result = self.check_anchors_live_status()
                    live_count = sum(
                        1 for item in result.get("results", [])
                        if item.get("ok") and (item.get("live_room") or {}).get("is_live")
                    )
                    if live_count:
                        self.recorder._append_log(
                            f"桌面控制台：主播房间信息已自动刷新，检测到 {live_count} 个直播中"
                        )
                except Exception as exc:
                    self.recorder._append_log(f"桌面控制台：主播房间自动刷新失败：{exc}")
                time.sleep(max(30, interval))

        threading.Thread(target=refresh_loop, name="anchor-live-refresh", daemon=True).start()

    def recordings(self, force: bool = False) -> list[dict]:
        settings = self.settings.load()
        root = Path(settings["output_path"]) if settings["output_path"] else PROJECT_ROOT / "downloads"
        return self._recordings.get(root, force=force)

    def recording_archive_groups(self) -> list[dict]:
        return group_recordings(scan_recordings(self.output_path(), limit=None))

    def maybe_reconcile_uploads(self) -> None:
        config = self.uploads.load_config()
        now = time.time()
        if not (config.get("enabled") and config.get("auto_upload")) or now - self._last_upload_reconcile < 60:
            return
        self._last_upload_reconcile = now
        self.uploads.reconcile_files(self.recording_archive_groups(), enqueue=True)

    def output_path(self) -> Path:
        configured = self.settings.load()["output_path"]
        return Path(configured) if configured else PROJECT_ROOT / "downloads"

    def storage_status(self, enforce: bool = False) -> dict:
        settings = self.settings.load()
        target = self.output_path().expanduser()
        probe = target
        while not probe.exists() and probe != probe.parent:
            probe = probe.parent
        usage = shutil.disk_usage(probe)
        free_gb = usage.free / 1024 ** 3
        warning_gb = int(settings.get("disk_warning_gb") or 0)
        stop_gb = int(settings.get("disk_stop_gb") or 0)
        level = "critical" if stop_gb and free_gb <= stop_gb else "warning" if warning_gb and free_gb <= warning_gb else "healthy"
        if enforce and level == "critical" and self.recorder.is_running and not self._disk_stop_triggered:
            self._disk_stop_triggered = True
            self.recorder._append_log(f"桌面控制台：磁盘仅剩 {free_gb:.1f} GB，已触发保护并安全停止录制")
            threading.Thread(target=self.recorder.stop, daemon=True, name="disk-protection-stop").start()
        elif level != "critical":
            self._disk_stop_triggered = False
        return {"path": str(target), "free_bytes": usage.free, "total_bytes": usage.total, "free_gb": round(free_gb, 1), "warning_gb": warning_gb, "stop_gb": stop_gb, "level": level}

def open_in_file_manager(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    if sys.platform == "darwin":
        subprocess.Popen(["open", str(path)])
    elif os.name == "nt":
        os.startfile(str(path))  # type: ignore[attr-defined]
    else:
        subprocess.Popen(["xdg-open", str(path)])


def make_handler(state: AppState, token: str):
    class Handler(BaseHTTPRequestHandler):
        server_version = "LiveRecorderDesktop/1.0"

        def log_message(self, _format: str, *args) -> None:
            return

        def _authorized(self) -> bool:
            query_token = parse_qs(urlparse(self.path).query).get("token", [""])[0]
            return secrets.compare_digest(self.headers.get("X-LiveRecorder-Token", "") or query_token, token)

        def _json(self, payload, status=HTTPStatus.OK) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _body(self) -> dict:
            length = int(self.headers.get("Content-Length", "0"))
            if length > 1_000_000:
                raise ValueError("请求内容过大")
            return json.loads(self.rfile.read(length) or b"{}")

        def _route(self) -> tuple[str, list[str]]:
            path = urlparse(self.path).path.rstrip("/") or "/"
            return path, [part for part in path.split("/") if part]

        def _serve_media_preview(self) -> None:
            media_path = Path(parse_qs(urlparse(self.path).query).get("path", [""])[0]).resolve()
            output_root = state.output_path().resolve()
            if output_root not in media_path.parents or not media_path.is_file():
                raise ValueError("媒体文件不存在或不在录像目录中")
            size = media_path.stat().st_size
            start, end = 0, max(0, size - 1)
            range_header = self.headers.get("Range", "")
            if range_header:
                match = re.match(r"bytes=(\d*)-(\d*)", range_header)
                if match:
                    if match.group(1): start = int(match.group(1))
                    if match.group(2): end = min(end, int(match.group(2)))
            if start > end or start >= size:
                self.send_response(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE)
                self.send_header("Content-Range", f"bytes */{size}")
                self.end_headers()
                return
            length = end - start + 1
            self.send_response(HTTPStatus.PARTIAL_CONTENT if range_header else HTTPStatus.OK)
            self.send_header("Content-Type", mimetypes.guess_type(media_path.name)[0] or "application/octet-stream")
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
            self.send_header("Content-Length", str(length))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            with media_path.open("rb") as handle:
                handle.seek(start)
                remaining = length
                while remaining > 0:
                    chunk = handle.read(min(256 * 1024, remaining))
                    if not chunk: break
                    self.wfile.write(chunk)
                    remaining -= len(chunk)

        def _serve_media_audio_preview(self) -> None:
            query = parse_qs(urlparse(self.path).query)
            media_path = Path(query.get("path", [""])[0]).resolve()
            output_root = state.output_path().resolve()
            if output_root not in media_path.parents or not media_path.is_file():
                raise ValueError("媒体文件不存在或不在录像目录中")
            start = float(query.get('start', ['0'])[0])
            if not 0 <= start <= 7 * 24 * 3600:
                raise ValueError('音频播放时间无效')
            command = media_audio_command(media_path)
            if start:
                position = command.index('-i')
                command[position:position] = ['-ss', str(start)]
            process = subprocess.Popen(
                command,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
            if not process.stdout:
                process.terminate()
                raise RuntimeError("无法读取录像音频")
            first_chunk = process.stdout.read(4096)
            if not first_chunk:
                error = (process.stderr.read() if process.stderr else b"").decode("utf-8", errors="ignore")
                process.wait(timeout=5)
                raise RuntimeError(f"录像中没有可播放的音轨：{error[-300:]}")
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "audio/mpeg")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "close")
            self.end_headers()
            self.close_connection = True
            try:
                self.wfile.write(first_chunk)
                while True:
                    chunk = process.stdout.read(64 * 1024)
                    if not chunk:
                        break
                    self.wfile.write(chunk)
            except (BrokenPipeError, ConnectionResetError, OSError):
                pass
            finally:
                if process.poll() is None:
                    process.terminate()
                    try:
                        process.wait(timeout=2)
                    except subprocess.TimeoutExpired:
                        process.kill()

        def do_GET(self) -> None:
            if not self._authorized():
                self._json({"error": "未授权"}, HTTPStatus.FORBIDDEN)
                return
            path, _ = self._route()
            try:
                if path == "/":
                    body = STATIC_FILE.read_bytes()
                    self.send_response(HTTPStatus.OK)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.send_header("Content-Length", str(len(body)))
                    self.send_header("Cache-Control", "no-store")
                    self.end_headers()
                    self.wfile.write(body)
                elif path == "/api/state":
                    state.maybe_reconcile_uploads()
                    recordings = state.recordings()
                    storage = state.storage_status(enforce=True)
                    self._json({
                        "anchors": state.anchors.list(),
                        "settings": state.settings.load(),
                        "status": state.recorder.status(),
                        "baidupan": state.uploads.status(),
                        "update": state.updates.status(),
                        "interaction": state.interaction.status(),
                        "gifts": state.gifts.stats(),
                        "work_pull": state.work_pull.status(),
                        "recording_tasks": state.recording_tasks.status(),
                        "recordings": recordings,
                        "recording_groups": group_recordings(recordings),
                        "storage": storage,
                    })
                elif path == "/api/logs":
                    query = parse_qs(urlparse(self.path).query)
                    cursor = int(query.get("cursor", ["0"])[0])
                    detailed = query.get("detail", ["0"])[0] == "1"
                    self._json(state.recorder.log_snapshot(cursor, important_only=not detailed))
                elif path == "/api/interaction/events":
                    cursor = int(parse_qs(urlparse(self.path).query).get("cursor", ["0"])[0])
                    self._json(state.interaction.events(cursor))
                elif path == "/api/interaction/audio-stream":
                    stream_id = parse_qs(urlparse(self.path).query).get("id", [""])[0]
                    process = state.interaction.start_audio_stream(stream_id)
                    if not process.stdout:
                        state.interaction.finish_audio_stream(process)
                        raise RuntimeError("无法读取 FFmpeg 音频输出")
                    first_chunk = process.stdout.read(4096)
                    if not first_chunk:
                        state.interaction.finish_audio_stream(process)
                        raise RuntimeError("FFmpeg 未能转换直播音频，请重新获取音频源")
                    self.send_response(HTTPStatus.OK)
                    self.send_header("Content-Type", "audio/mpeg")
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("Connection", "close")
                    self.end_headers()
                    self.close_connection = True
                    try:
                        self.wfile.write(first_chunk)
                        while True:
                            chunk = process.stdout.read(64 * 1024)
                            if not chunk:
                                break
                            self.wfile.write(chunk)
                    except (ConnectionResetError, OSError):
                        pass
                    finally:
                        state.interaction.finish_audio_stream(process)
                elif path == "/api/work-pull/logs":
                    cursor = int(parse_qs(urlparse(self.path).query).get("cursor", ["0"])[0])
                    self._json(state.work_pull.logs(cursor))
                elif path == "/api/baidupan/logs":
                    cursor = int(parse_qs(urlparse(self.path).query).get("cursor", ["0"])[0])
                    self._json(state.uploads.logs_snapshot(cursor))
                elif path == "/api/media-library":
                    library = state.media_library()
                    reconciliation = state.uploads.reconcile_files(state.recording_archive_groups())
                    statuses = {item["path"]: item["status"] for item in reconciliation["files"]}
                    archive_details = {item["path"]: item for item in reconciliation["files"]}
                    for anchor in library.get("anchors", []):
                        for item in anchor.get("files", []):
                            item["upload_status"] = statuses.get(item["path"], "untracked") if item.get("source") == "recording" else "not_applicable"
                            item["archive_detail"] = archive_details.get(item["path"], {})
                    self._json({"library": library, "upload_reconciliation": reconciliation})
                elif path == '/api/chat-archives':
                    self._json(state.chat_archive.sessions())
                elif path.startswith('/api/chat-archives/'):
                    query = parse_qs(urlparse(self.path).query)
                    self._json(state.chat_archive.messages(path.split('/')[-1],
                        query.get('query', [''])[0][:200], int(query.get('cursor', ['0'])[0]),
                        int(query.get('limit', ['100'])[0])))
                elif path == "/api/media/preview":
                    self._serve_media_preview()
                elif path == "/api/media/audio-preview":
                    self._serve_media_audio_preview()
                elif path == "/api/anchors":
                    self._json({"anchors": state.anchors.list(), "duplicate_groups": state.anchors.duplicate_groups()})
                else:
                    self._json({"error": "接口不存在"}, HTTPStatus.NOT_FOUND)
            except Exception as exc:
                self._json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)

        def do_POST(self) -> None:
            if not self._authorized():
                self._json({"error": "未授权"}, HTTPStatus.FORBIDDEN)
                return
            path, parts = self._route()
            try:
                body = self._body()
                if path == '/api/recording-tasks/retry':
                    self._json({'task': state.recording_tasks.retry(str(body.get('task_id') or ''))})
                    return
                if path == '/api/recording-tasks/clear-failed':
                    task_id = str(body.get('task_id') or '').strip()
                    if not task_id and body.get('all') is not True:
                        raise ValueError('请选择失败记录，或明确清除全部失败记录')
                    count = state.recording_tasks.clear_failed(task_id if task_id else None)
                    self._json({'cleared': count})
                    return
                if path == "/api/rooms":
                    state.rooms.add(body.get("value", ""))
                    self._json({"rooms": state.rooms.list()}, HTTPStatus.CREATED)
                elif path == "/api/anchors":
                    resolved_fields = {
                        "platform_user_id": body.get("platform_user_id", ""),
                        "sec_user_id": body.get("sec_user_id", ""),
                        "web_rid": body.get("web_rid", ""),
                        "room_id": body.get("room_id", ""),
                        "last_live_status": body.get("last_live_status", "unknown"),
                        "last_resolved_at": body.get("last_resolved_at"),
                    }
                    candidate = {**body, **resolved_fields}
                    anchor = state.anchors.find_by_identity(candidate)
                    reused = bool(anchor)
                    if anchor:
                        updates = {key: value for key, value in {
                            "name": body.get("name"), "profile_url": body.get("profile_url"),
                            "live_url": body.get("live_url"), **resolved_fields,
                        }.items() if value not in (None, "", "unknown")}
                        anchor = state.anchors.update(str(anchor["id"]), updates)
                    else:
                        anchor = state.anchors.add(
                            str(body.get("name", "")), str(body.get("profile_url", "")), str(body.get("live_url", "")),
                        )
                        if any(value not in (None, "", "unknown") for value in resolved_fields.values()):
                            anchor = state.anchors.update(anchor["id"], resolved_fields)
                    state.sync_recording_rooms()
                    self._json({"anchor": anchor, "reused": reused, "anchors": state.anchors.list(), "rooms": state.rooms.list()}, HTTPStatus.OK if reused else HTTPStatus.CREATED)
                elif path == "/api/anchors/search":
                    self._json(state.interaction.search_users(str(body.get("keyword", "")), int(body.get("limit", 12))))
                elif path == "/api/anchors/merge":
                    if state.recorder.is_running:
                        raise RuntimeError("录制期间不可合并主播身份，请先停止录制服务")
                    duplicate_ids = list(body.get("duplicate_ids") or [])
                    anchor = state.anchors.merge(str(body.get("primary_id", "")), duplicate_ids)
                    state.gifts.remap_anchor(duplicate_ids, str(anchor["id"]), str(anchor.get("name") or ""))
                    state.sync_recording_rooms()
                    self._json({"anchor": anchor, "anchors": state.anchors.list(), "duplicate_groups": state.anchors.duplicate_groups()})
                elif path == "/api/anchors/bulk":
                    items = body.get("anchors") or []
                    if not isinstance(items, list) or len(items) > 2000:
                        raise ValueError("主播集合数据格式不正确")
                    profiles = [str(item.get("profile_url", "")).strip() for item in items if isinstance(item, dict)]
                    if len(profiles) != len(items) or any(not profile for profile in profiles):
                        raise ValueError("每位主播都必须保留主页、分享链接或直播间地址")
                    if len(profiles) != len(set(profiles)):
                        raise ValueError("主播集合中存在重复的主页地址，请修改后再保存")
                    existing_ids = {str(anchor.get("id")) for anchor in state.anchors.list()}
                    if {str(item.get("id")) for item in items} != existing_ids:
                        raise ValueError("主播集合已发生变化，请返回主播库刷新后重试")
                    for item in items:
                        state.anchors.update(str(item.get("id")), {
                            "name": item.get("name", ""), "profile_url": item.get("profile_url", ""),
                            "platform_user_id": item.get("platform_user_id", ""),
                            "sec_user_id": item.get("sec_user_id", ""), "live_url": item.get("live_url", ""),
                            "web_rid": item.get("web_rid", ""), "room_id": item.get("room_id", ""),
                            "default_quality": item.get("default_quality", "原画"), "output_dir": item.get("output_dir", ""),
                            "enabled_recording": bool(item.get("enabled_recording", True)),
                            "anonymous_recording": bool(item.get("anonymous_recording", False)),
                        })
                    state.sync_recording_rooms()
                    self._json({"anchors": state.anchors.list(), "rooms": state.rooms.list()})
                elif path == "/api/anchors/check-live":
                    # Keep collection actions before the generic /api/anchors/{id}
                    # route, otherwise "check-live" is treated as an anchor id.
                    self._json(state.check_anchors_live_status())
                elif len(parts) == 3 and parts[:2] == ["api", "anchors"]:
                    editable = ("name", "profile_url", "platform_user_id", "sec_user_id", "live_url", "web_rid", "room_id", "default_quality", "output_dir", "enabled_recording", "anonymous_recording", "favorite")
                    anchor = state.anchors.update(parts[2], {key: body[key] for key in editable if key in body})
                    state.sync_recording_rooms()
                    self._json({"anchor": anchor, "anchors": state.anchors.list(), "rooms": state.rooms.list()})
                elif len(parts) == 4 and parts[:2] == ["api", "anchors"] and parts[3] == "resolve":
                    anchor_id = parts[2]
                    anchor, live_room = state.resolve_anchor(anchor_id)
                    state.sync_recording_rooms()
                    self._json({"anchor": anchor, "live_room": live_room, "anchors": state.anchors.list(), "rooms": state.rooms.list()})
                elif len(parts) == 4 and parts[:2] == ["api", "anchors"] and parts[3] == "force-record":
                    self._json(state.force_record_anchor(parts[2]))
                elif len(parts) == 4 and parts[:2] == ["api", "anchors"] and parts[3] == "use-recording":
                    anchor_id = parts[2]
                    anchor = next((item for item in state.anchors.list() if item.get("id") == anchor_id), None)
                    if not anchor:
                        raise IndexError("主播不存在")
                    live_url = str(anchor.get("live_url") or "").strip()
                    live_room = None
                    if not live_url:
                        profile_url = str(anchor.get("profile_url") or "").strip()
                        if "live.douyin.com/" in profile_url:
                            live_url = profile_url.split("?")[0]
                            anchor = state.anchors.update(anchor_id, {"live_url": live_url, "last_resolved_at": int(time.time())})
                        else:
                            live_room = state.interaction.resolve_live_room(profile_url)
                            live_url = str(live_room.get("room_url") or "").strip()
                            updates = {
                                "platform_user_id": live_room.get("anchor_id", ""),
                                "sec_user_id": live_room.get("sec_anchor_id", "") or anchor.get("sec_user_id", ""),
                                "live_url": live_url,
                                "web_rid": live_room.get("web_rid", ""),
                                "room_id": live_room.get("room_id", ""),
                                "last_live_status": "live" if live_room.get("is_live") else "offline",
                                "last_resolved_at": int(time.time()),
                            }
                            if live_room.get("nickname"):
                                updates["name"] = live_room["nickname"]
                            anchor = state.anchors.update(anchor_id, updates)
                    if not live_url:
                        raise ValueError("该主播还没有可用直播间地址，请先解析直播间")
                    anchor = state.anchors.update(anchor_id, {"enabled_recording": True})
                    rooms = state.sync_recording_rooms()
                    room = next((item for item in rooms if live_url in item.get("value", "")), None)
                    self._json({"anchor": anchor, "room": room, "rooms": state.rooms.list(), "live_room": live_room})
                elif path == "/api/rooms/bulk":
                    if state.recorder.is_running:
                        raise RuntimeError("录制期间不可批量修改主播集合，请先停止并保存")
                    rooms = body.get("rooms") or []
                    if not isinstance(rooms, list) or len(rooms) > 2000:
                        raise ValueError("录制主播集合格式不正确")
                    self._json({"rooms": state.rooms.replace_all(rooms)})
                elif len(parts) == 3 and parts[:2] == ["api", "rooms"]:
                    if state.recorder.is_running:
                        raise RuntimeError("录制期间不可启用或暂停直播间，请先停止并保存")
                    state.rooms.set_active(int(parts[2]), bool(body.get("active")))
                    self._json({"rooms": state.rooms.list()})
                elif path == "/api/settings":
                    self._json({"settings": state.settings.save(body)})
                elif path == "/api/update/settings":
                    self._json({"update": state.updates.save_config(str(body.get("manifest_url", "")))})
                elif path == "/api/update/check":
                    self._json(state.updates.check(str(body.get("manifest_url", ""))))
                elif path == "/api/update/open-download":
                    self._json(state.updates.open_download(str(body.get("url", ""))))
                elif path == "/api/baidupan/settings":
                    self._json({"baidupan": state.uploads.save_config(body), "status": state.uploads.status()})
                elif path == "/api/baidupan/check":
                    self._json({"check": state.uploads.check_auth(), "baidupan": state.uploads.status()})
                elif path == "/api/baidupan/auth/start":
                    self._json({"auth": state.uploads.start_auth(), "baidupan": state.uploads.status()})
                elif path == "/api/baidupan/auth/submit":
                    self._json({"auth": state.uploads.submit_auth_code(str(body.get("code", ""))), "baidupan": state.uploads.status()})
                elif path == "/api/baidupan/pause":
                    self._json({"baidupan": state.uploads.set_paused(bool(body.get("paused")))})
                elif path == "/api/baidupan/enqueue":
                    item = state.uploads.enqueue_recording(
                        str(body.get("save_file_path", "")),
                        record_name=str(body.get("record_name", "")),
                        save_type=str(body.get("save_type", "")),
                        split_video_by_time=bool(body.get("split_video_by_time")),
                        converts_to_mp4=bool(body.get("converts_to_mp4")),
                        source=str(body.get("source", "manual")),
                    )
                    self._json({"item": item, "baidupan": state.uploads.status()}, HTTPStatus.CREATED)
                elif path == "/api/baidupan/enqueue-archive":
                    self._json(state.uploads.enqueue_archive(state.recording_archive_groups()), HTTPStatus.CREATED)
                elif path == "/api/baidupan/reconcile":
                    self._json(state.uploads.reconcile_files(state.recording_archive_groups(), enqueue=True), HTTPStatus.CREATED)
                elif len(parts) == 4 and parts[:2] == ["api", "baidupan"] and parts[3] == "retry":
                    item = state.uploads.retry(parts[2])
                    self._json({"item": item, "baidupan": state.uploads.status()})
                elif len(parts) == 4 and parts[:2] == ["api", "baidupan"] and parts[3] == "pause":
                    item = state.uploads.pause_item(parts[2])
                    self._json({"item": item, "baidupan": state.uploads.status()})
                elif len(parts) == 4 and parts[:2] == ["api", "baidupan"] and parts[3] == "cancel":
                    item = state.uploads.cancel_item(parts[2])
                    self._json({"item": item, "baidupan": state.uploads.status()})
                elif path == "/api/baidupan/clear-finished":
                    self._json({"baidupan": state.uploads.clear_finished()})
                elif path == "/api/start":
                    state.repair_incomplete_anchors()
                    state.sync_recording_rooms()
                    storage = state.storage_status()
                    if storage.get("level") == "critical":
                        raise RuntimeError(f"磁盘空间仅剩 {storage.get('free_gb')} GB，低于停止录制阈值")
                    if not any(anchor.get("enabled_recording") and (anchor.get("live_url") or "live.douyin.com/" in str(anchor.get("profile_url") or "")) for anchor in state.anchors.list()):
                        raise ValueError("请至少启用一个直播间")
                    state.settings.save(body.get("settings", {}))
                    state.recorder.start()
                    state.start_anchor_refresh()
                    self._json({"status": state.recorder.status()})
                elif path == "/api/stop":
                    state.recorder.stop()
                    state.stop_all_gift_monitors()
                    state._recordings.invalidate()
                    self._json({"status": state.recorder.status()})
                elif path == "/api/open-output":
                    open_in_file_manager(state.output_path())
                    self._json({"ok": True})
                elif path == "/api/open-work-output":
                    target = Path(str(body.get("output_path", "")).strip()).expanduser() if str(body.get("output_path", "")).strip() else state.output_path()
                    open_in_file_manager(target / "douyin_works")
                    self._json({"ok": True})
                elif path == "/api/open-media-folder":
                    folder = Path(str(body.get("folder", "")).strip()).expanduser()
                    if not folder:
                        raise ValueError("目录不能为空")
                    if not folder.exists() or not folder.is_dir():
                        raise ValueError("目录不存在")
                    if sys.platform == "darwin":
                        subprocess.Popen(["open", str(folder)])
                    elif os.name == "nt":
                        os.startfile(str(folder))  # type: ignore[attr-defined]
                    else:
                        subprocess.Popen(["xdg-open", str(folder)])
                    self._json({"ok": True})
                elif path == "/api/show-media-file":
                    media_path = Path(str(body.get("path", ""))).resolve()
                    output_root = state.output_path().resolve()
                    if output_root not in media_path.parents or not media_path.is_file():
                        raise ValueError("媒体文件不存在或不在录像目录中")
                    if sys.platform == "darwin":
                        subprocess.Popen(["open", "-R", str(media_path)])
                    elif os.name == "nt":
                        subprocess.Popen(["explorer", "/select,", str(media_path)])
                    else:
                        subprocess.Popen(["xdg-open", str(media_path.parent)])
                    self._json({"ok": True})
                elif path == "/api/media/merge":
                    group_id = str(body.get("group_id", "")).strip()
                    groups = state.recording_archive_groups()
                    group = next((item for item in groups if item.get("id") == group_id), None)
                    if not group:
                        raise ValueError("找不到该场直播，请刷新媒体库后重试")
                    output_root = state.output_path().resolve()
                    group_path = Path(group_id).resolve()
                    if group_path != output_root and output_root not in group_path.parents:
                        raise ValueError("录像不在当前保存目录中")
                    merged = merge_recording_group(group)
                    integrity = state.integrity.inspect(merged["path"])
                    if integrity.get("status") == "failed":
                        self._json({"merged": merged, "integrity": integrity, "archive": {"item": None, "archived": 0}})
                        return
                    archive = state.uploads.replace_segments_with_merged(
                        merged["path"],
                        [str(item.get("path") or "") for item in group.get("segments") or []],
                        record_name=str(group.get("anchor") or ""),
                    )
                    state._recordings.invalidate()
                    self._json({"merged": merged, "integrity": integrity, "archive": archive})
                elif path == "/api/media/check":
                    media_path = Path(str(body.get("path", ""))).resolve()
                    output_root = state.output_path().resolve()
                    if output_root not in media_path.parents:
                        raise ValueError("只能检查当前录像目录中的文件")
                    self._json({"integrity": state.integrity.inspect(str(media_path), force=True)})
                elif path == "/api/auth/douyin":
                    state.recorder.set_douyin_cookie(str(body.get("cookie", "")))
                    state.interaction.set_auth(
                        str(body.get("cookie", "")), body.get("security") or {},
                        bool(body.get("anonymous_live_access", True)),
                    )
                    state.work_pull.set_auth(str(body.get("cookie", "")))
                    state.start_anchor_refresh()
                    self._json({"connected": state.recorder.has_douyin_session})
                elif path == "/api/auth/live-access":
                    state.interaction.set_live_access_mode(bool(body.get("anonymous", True)))
                    self._json({"interaction": state.interaction.status()})
                elif path == "/api/interaction/start":
                    anchor = state.anchors.get(str(body["anchor_id"])) if body.get("anchor_id") else {"id": "", "name": "临时直播间"}
                    room_url = state.anchor_live_url(str(body["anchor_id"])) if body.get("anchor_id") else str(body.get("room_url", ""))
                    state.gifts.begin(anchor, room_url)
                    room_identity = {
                        key: anchor.get(key, "")
                        for key in ("name", "web_rid", "room_id", "platform_user_id", "sec_user_id")
                    }
                    room_identity["id"] = anchor.get("id", "")
                    state._end_manual_chat()
                    state._manual_chat_anchor = anchor if anchor.get('id') else None
                    if anchor.get('id'):
                        state._chat_call('begin', anchor, 'manual')
                    try:
                        result = state.interaction.start_listening(room_url, room_identity=room_identity)
                    except Exception:
                        state._end_manual_chat()
                        raise
                    self._json({"interaction": result})
                elif path == "/api/interaction/stop":
                    state.gifts.end()
                    self._json({"interaction": state.interaction.stop_listening()})
                    state._end_manual_chat()
                elif path == "/api/interaction/send":
                    self._json(state.interaction.send_chat(str(body.get("content", ""))))
                elif path == "/api/interaction/audio-source":
                    anchor = state.anchors.get(str(body["anchor_id"])) if body.get("anchor_id") else None
                    room_url = state.anchor_live_url(str(body["anchor_id"])) if anchor else str(body.get("room_url", ""))
                    self._json({
                        "audio": state.interaction.audio_source(
                            room_url,
                            str(body.get("quality") or (anchor or {}).get("default_quality") or "原画"),
                            room_identity=anchor,
                        )
                    })
                elif path == "/api/interaction/audio-stop":
                    state.interaction.stop_audio()
                    self._json({"ok": True})
                elif path == "/api/interaction/gift-rank":
                    room_url = state.anchor_live_url(str(body["anchor_id"])) if body.get("anchor_id") else str(body.get("room_url", ""))
                    self._json({"gift_rank": state.interaction.gift_rank(room_url)})
                elif path == "/api/gifts/price":
                    self._json({"gifts": state.gifts.set_price(
                        str(body.get("gift_id") or ""), str(body.get("gift_name") or ""), int(body.get("value") or 0),
                    )})
                elif path == "/api/douyin/resolve-live-room":
                    self._json({"live_room": state.interaction.resolve_live_room(str(body.get("url", "")))})
                elif path == "/api/work-pull/start":
                    user_url = state.anchor_works_url(str(body["anchor_id"])) if body.get("anchor_id") else str(body.get("user_url", ""))
                    self._json({
                        "work_pull": state.work_pull.start(
                            user_url,
                            str(body.get("output_path", "") or state.output_path()),
                            bool(body.get("force")),
                        )
                    }, HTTPStatus.CREATED)
                elif path == "/api/replays/check":
                    anchor = state.anchors.get(str(body.get("anchor_id") or ""))
                    user_url = str(anchor.get("profile_url") or anchor.get("sec_user_id") or "")
                    candidates = state.work_pull.find_replay_candidates(user_url, int(body.get("since") or 0))
                    for candidate in candidates:
                        state._replay_candidates[candidate["id"]] = {**candidate, "anchor_id": anchor["id"], "anchor_name": anchor["name"]}
                    self._json({"candidates": [{key: value for key, value in candidate.items() if key != "url"} for candidate in candidates]})
                elif path == "/api/replays/download":
                    candidate = state._replay_candidates.get(str(body.get("candidate_id") or ""))
                    if not candidate:
                        raise ValueError("回放候选已失效，请重新检查")
                    self._json({"replay": state.work_pull.download_replay(candidate, str(candidate.get("anchor_name") or "主播"))})
                else:
                    self._json({"error": "接口不存在"}, HTTPStatus.NOT_FOUND)
            except Exception as exc:
                self._json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)

        def do_DELETE(self) -> None:
            if not self._authorized():
                self._json({"error": "未授权"}, HTTPStatus.FORBIDDEN)
                return
            _, parts = self._route()
            try:
                if len(parts) == 3 and parts[:2] == ["api", "rooms"]:
                    if state.recorder.is_running:
                        raise RuntimeError("录制期间不可删除直播间，请先停止并保存")
                    state.rooms.delete(int(parts[2]))
                    self._json({"rooms": state.rooms.list()})
                elif len(parts) == 3 and parts[:2] == ["api", "anchors"]:
                    state.anchors.delete(parts[2])
                    state.sync_recording_rooms()
                    self._json({"anchors": state.anchors.list(), "rooms": state.rooms.list()})
                else:
                    self._json({"error": "接口不存在"}, HTTPStatus.NOT_FOUND)
            except Exception as exc:
                self._json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)

    return Handler


def main() -> None:
    parser = argparse.ArgumentParser(description="LiveRecorder 本地可视化控制台")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=17860, help="传入 0 可随机选择空闲端口")
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--ready-file", default="", help="启动完成后写入本地访问 URL")
    args = parser.parse_args()
    if args.host not in {"127.0.0.1", "localhost"}:
        parser.error("桌面控制台仅允许监听本机地址")
    if not STATIC_FILE.exists():
        parser.error(f"缺少 React 界面构建产物：{STATIC_FILE}，请先运行 npm run ui:build")

    token = secrets.token_urlsafe(24)
    state = AppState()
    server = ThreadingHTTPServer((args.host, args.port), make_handler(state, token))
    url = f"http://127.0.0.1:{server.server_port}/?token={token}"
    print(f"LiveRecorder 桌面控制台：{url}", flush=True)
    if args.ready_file:
        ready_path = Path(args.ready_file)
        ready_path.parent.mkdir(parents=True, exist_ok=True)
        temporary = ready_path.with_suffix(ready_path.suffix + ".tmp")
        temporary.write_text(url, encoding="utf-8")
        os.replace(temporary, ready_path)
    if not args.no_browser:
        threading.Timer(0.5, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        state.recorder.stop()
        state.interaction.stop_audio()
        state.interaction.stop_listening()
        state.stop_all_gift_monitors()
        state._end_manual_chat()
        state.recording_tasks.stop()
        server.server_close()


if __name__ == "__main__":
    main()
