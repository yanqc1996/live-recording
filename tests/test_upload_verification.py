import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from desktop_baidupan import BaiduPanUploadManager
from scripts.upload_to_baidu_netdisk import verify_remote_file


class RemoteVerificationTest(unittest.TestCase):
    def test_partial_segment_upload_never_authorizes_cleanup_of_other_segments(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            files = [root / 'record_000.mp4', root / 'record_001.mp4']
            for file in files:
                file.write_bytes(b'video')
            manager = BaiduPanUploadManager(root, root)
            item = manager.enqueue_recording(str(root / 'record_%03d.mp4'))
            claimed = manager._claim_pending_items(1)[0]
            with patch('desktop_baidupan.subprocess.Popen') as process, patch('desktop_baidupan.subprocess.run') as remote:
                process.return_value.stdout = iter([f'[baidupan] uploaded: {files[0]} -> /archive\n'])
                process.return_value.wait.return_value = 0
                manager._run_item(claimed)
                remote.assert_not_called()
            self.assertEqual(manager._load_queue()[0]['status'], 'failed')
            self.assertTrue(all(file.exists() for file in files))

    def test_script_requires_file_marker_and_exact_size_not_just_exit_zero(self):
        cases = [('VERIFY|F|5\n', 0, True), ('Error 31066', 0, False),
                 ('VERIFY|D|5\n', 0, False), ('VERIFY|F|4\n', 0, False),
                 ('VERIFY|F|5\n', 1, False)]
        for stdout, code, accepted in cases:
            with self.subTest(stdout=stdout, code=code), tempfile.TemporaryDirectory() as folder:
                file = Path(folder) / 'record.mp4'
                file.write_bytes(b'video')
                with patch('scripts.upload_to_baidu_netdisk.run_command', return_value=SimpleNamespace(stdout=stdout, returncode=code)), patch('scripts.upload_to_baidu_netdisk.time.sleep'):
                    if accepted:
                        verify_remote_file('__python_module_bypy__', file, '/archive', 1)
                    else:
                        with self.assertRaises(SystemExit):
                            verify_remote_file('__python_module_bypy__', file, '/archive', 1)

    def test_worker_does_not_trust_successful_process_exit(self):
        for output in ('Error 31066', 'CLEANUP|F|99\n', 'CLEANUP|F|5\n'):
            with self.subTest(output=output), tempfile.TemporaryDirectory() as folder:
                root = Path(folder)
                file = root / 'record.mp4'
                file.write_bytes(b'video')
                manager = BaiduPanUploadManager(root, root)
                item = manager.enqueue_recording(str(file))
                claimed = manager._claim_pending_items(1)[0]
                with patch('desktop_baidupan.subprocess.Popen') as process, patch('desktop_baidupan.subprocess.run', return_value=SimpleNamespace(returncode=0, stdout=output)):
                    process.return_value.stdout = iter([])
                    process.return_value.wait.return_value = 0
                    manager._run_item(claimed)
                saved = manager._load_queue()[0]
                self.assertEqual(saved['status'], 'success' if output == 'CLEANUP|F|5\n' else 'failed')
                self.assertEqual(file.exists(), output != 'CLEANUP|F|5\n')

    def test_changed_local_file_during_remote_verification_is_retained(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            file = root / 'record.mp4'
            file.write_bytes(b'video')
            manager = BaiduPanUploadManager(root, root)
            item = manager.enqueue_recording(str(file))
            claimed = manager._claim_pending_items(1)[0]
            def mutate(*args, **kwargs):
                file.write_bytes(b'new recording')
                return SimpleNamespace(returncode=0, stdout='CLEANUP|F|5\n')
            with patch('desktop_baidupan.subprocess.Popen') as process, patch('desktop_baidupan.subprocess.run', side_effect=mutate):
                process.return_value.stdout = iter([])
                process.return_value.wait.return_value = 0
                manager._run_item(claimed)
            self.assertEqual(manager._load_queue()[0]['status'], 'failed')
            self.assertEqual(file.read_bytes(), b'new recording')

    def test_retry_discards_previous_verification_and_cleanup_plan(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            file = root / 'record.mp4'
            file.write_bytes(b'video')
            manager = BaiduPanUploadManager(root, root)
            manager.save_config({'keep_local_days': 1})
            item = manager.enqueue_recording(str(file))
            manager._finish_item(item['id'], 'success', '', True, [str(file)])
            self.assertIn(item['id'], manager._load_cleanup())
            retried = manager.retry(item['id'])
            self.assertFalse(retried['remote_verified'])
            self.assertEqual(retried['file_snapshots'], {})
            self.assertNotIn(item['id'], manager._load_cleanup())
            self.assertTrue(file.exists())

    def test_task_snapshot_preserves_retention_after_queue_is_cleared(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            file = root / 'record.mp4'
            file.write_bytes(b'video')
            manager = BaiduPanUploadManager(root, root)
            manager.save_config({'keep_local_days': 1})
            item = manager.enqueue_recording(str(file))
            manager._finish_item(item['id'], 'success', '', True, [str(file)])
            manager.clear_finished()
            tasks = manager.status()['tasks']
            self.assertEqual(len(tasks), 1)
            self.assertEqual(tasks[0]['phase'], '保留期内，到期后复核清理')
            self.assertFalse(tasks[0]['active'])

    def test_task_snapshot_uses_live_progress_not_missing_queue_progress(self):
        with tempfile.TemporaryDirectory() as folder:
            manager = BaiduPanUploadManager(Path(folder), Path(folder))
            manager._progresses['a'] = {'percent': 73, 'speed_bps': 1024, 'stage': '正在核对网盘文件与本地指纹'}
            task = manager.task_snapshot([{'id': 'a', 'status': 'uploading', 'save_file_path': 'a.mp4'}], {})[0]
            self.assertEqual(task['percent'], 73)
            self.assertIn('核对', task['phase'])
            self.assertTrue(task['active'])
