"""Run the desktop recording and archive pipeline without a GUI."""

import signal
import threading

from desktop_app import AppState


class ServerState(AppState):
    enable_live_chat_monitor = False

    def _start_gift_monitor(self, record_name: str) -> None:
        pass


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
            storage = state.storage_status(enforce=True)
            if not state.recorder.is_running and storage["level"] != "critical":
                state.recorder.start()
                print("Recording worker started", flush=True)
            stopping.wait(15)
    finally:
        state.recorder.stop()
        state.recording_tasks.stop()


if __name__ == "__main__":
    main()
