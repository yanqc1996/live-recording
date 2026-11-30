import json
import tempfile
import time
import unittest
import threading
from pathlib import Path

from desktop_tasks import RecordingTaskQueue


class RecordingTaskQueueTest(unittest.TestCase):
    def test_clear_endpoint_requires_auth_and_explicit_scope(self):
        from desktop_app import make_handler
        from http.server import ThreadingHTTPServer
        from types import SimpleNamespace
        from unittest.mock import Mock
        from urllib.request import Request, urlopen
        from urllib.error import HTTPError
        tasks=Mock()
        tasks.clear_failed.return_value=2
        handler=make_handler(SimpleNamespace(recording_tasks=tasks),'fixture-token')
        server=ThreadingHTTPServer(('127.0.0.1',0),handler)
        worker=threading.Thread(target=server.serve_forever,daemon=True)
        worker.start()
        url=f'http://127.0.0.1:{server.server_port}/api/recording-tasks/clear-failed'
        def post(body,authorized=True):
            headers={'Content-Type':'application/json'}
            if authorized:headers['X-LiveRecorder-Token']='fixture-token'
            return urlopen(Request(url,data=json.dumps(body).encode(),headers=headers),timeout=3)
        try:
            with self.assertRaises(HTTPError) as denied:post({'all':True},False)
            self.assertEqual(denied.exception.code,403)
            with self.assertRaises(HTTPError):post({})
            tasks.clear_failed.assert_not_called()
            with post({'task_id':'failed-1'}) as response:self.assertEqual(json.load(response)['cleared'],2)
            tasks.clear_failed.assert_called_with('failed-1')
            with post({'all':True}) as response:self.assertEqual(response.status,200)
            tasks.clear_failed.assert_called_with(None)
        finally:
            server.shutdown();server.server_close();worker.join(timeout=3)

    def test_clear_failed_only_removes_metadata(self):
        with tempfile.TemporaryDirectory() as directory:
            video=Path(directory)/'recording.mp4'
            video.write_bytes(b'unchanged-video')
            queue=RecordingTaskQueue.__new__(RecordingTaskQueue)
            queue.path=Path(directory)/'tasks.json'
            queue._lock=threading.RLock()
            queue._save([{'id':status,'status':status,'payload':{'path':str(video)}} for status in ['failed','pending','running','success']])
            with self.assertRaises(ValueError):queue.clear_failed('running')
            with self.assertRaises(ValueError):queue.clear_failed('missing')
            self.assertEqual(queue.clear_failed('failed'),1)
            self.assertEqual(queue.clear_failed(),0)
            self.assertEqual([t['status'] for t in queue._load()],['pending','running','success'])
            self.assertEqual(video.read_bytes(),b'unchanged-video')

    def test_bulk_clear_includes_failures_outside_display_limit(self):
        with tempfile.TemporaryDirectory() as directory:
            queue=RecordingTaskQueue.__new__(RecordingTaskQueue)
            queue.path=Path(directory)/'tasks.json'
            queue._lock=threading.RLock()
            queue._save([{'id':str(i),'status':'failed','created_at':i} for i in range(100)])
            self.assertEqual(len(queue.status()['tasks']),80)
            self.assertEqual(queue.clear_failed(),100)
            self.assertEqual(queue.status()['failed'],0)

    def test_interrupted_task_is_recovered_after_restart(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "tasks.json"
            path.write_text(json.dumps([{
                "id": "task-1", "kind": "finalize_recording", "payload": {}, "status": "running",
                "attempts": 1, "max_attempts": 3, "created_at": 1, "updated_at": 1,
            }]), encoding="utf-8")
            completed = []
            queue = RecordingTaskQueue(path, lambda task: completed.append(task["id"]), retry_delay=0)
            deadline = time.time() + 2
            while time.time() < deadline and not completed:
                time.sleep(0.01)
            queue.stop()

            self.assertEqual(["task-1"], completed)
            saved = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual("success", saved[0]["status"])

    def test_enqueue_deduplicates_completed_recording(self):
        with tempfile.TemporaryDirectory() as directory:
            queue = RecordingTaskQueue(Path(directory) / "tasks.json", lambda _task: None)
            first = queue.enqueue("finalize_recording", {"path": "/tmp/a.ts"}, dedupe_key="/tmp/a.ts")
            second = queue.enqueue("finalize_recording", {"path": "/tmp/a.ts"}, dedupe_key="/tmp/a.ts")
            queue.stop()

            self.assertEqual(first["id"], second["id"])
