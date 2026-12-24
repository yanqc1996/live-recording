import json
import tempfile
import unittest
import threading
import urllib.request
import urllib.error
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import Mock, patch

from desktop_chat_archive import ChatArchive
from desktop_app import AppState, make_handler


class ChatArchiveTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name) / 'chat_archives'
        self.archive = ChatArchive(self.root)
        self.anchor = {'id':'anchor-a', 'name':'主播甲'}

    def event(self, content='你好', identity='m1'):
        return {'type':'chat','message_id':identity,'content':content,
                'user':{'nickname':'观众一','id':'private-id','sec_uid':'private-sec-id'}}

    def test_sessions_deduplicate_ids_but_not_repeated_words_and_minimize_data(self):
        first = self.archive.begin(self.anchor,'recording','/private/videos/a.mp4')
        self.archive.record(first,self.event())
        self.archive.record(first,self.event())
        self.archive.record(first,self.event(identity='m2'))
        self.archive.record(first,{'type':'gift','content':'not chat'})
        self.archive.end('anchor-a','recording')
        self.archive.record(first,self.event('late','m3'))
        second = self.archive.begin(self.anchor,'recording')
        self.archive.record(second,self.event('下一场'))
        data = self.archive.messages(first)
        self.assertEqual(len(data['messages']),2)
        self.assertEqual(data['session']['count'],2)
        self.assertEqual(data['session']['recording_file'],'a.mp4')
        self.assertNotIn('private-id',json.dumps(data))
        self.assertNotEqual(first,second)
        self.assertEqual(len(self.archive.sessions()['sessions']),2)

    def test_manual_and_recording_listeners_share_active_recording_session(self):
        manual = self.archive.begin(self.anchor,'manual')
        self.archive.record(manual,self.event('手动'))
        recording = self.archive.begin(self.anchor,'recording')
        self.assertNotEqual(manual,recording)
        self.assertEqual(self.archive.messages(manual)['session']['state'],'completed')
        self.assertEqual(self.archive.begin(self.anchor,'manual'),recording)
        self.archive.end('anchor-a','manual')
        self.archive.record(recording,self.event('录制','r1'))
        self.assertEqual(self.archive.messages(recording)['session']['count'],1)
        self.archive.end('anchor-a','recording')
        self.assertNotEqual(self.archive.begin(self.anchor,'manual'),recording)

    def test_pagination_search_and_separate_anchors(self):
        identity=self.archive.begin(self.anchor,'recording')
        other=self.archive.begin({'id':'b','name':'主播乙'},'recording')
        for index in range(7):
            self.archive.record(identity,self.event(f'第 {index} 条',str(index)))
        self.archive.record(other,self.event('其他主播'))
        first=self.archive.messages(identity,limit=3)
        second=self.archive.messages(identity,cursor=first['next_cursor'],limit=3)
        self.assertTrue(first['has_more'])
        self.assertEqual(second['messages'][0]['content'],'第 3 条')
        self.assertEqual(len(self.archive.messages(identity,query='观众一')['messages']),7)
        self.assertEqual(self.archive.messages(identity,query='第 6')['messages'][0]['content'],'第 6 条')
        self.assertEqual(len(self.archive.messages(other)['messages']),1)

    def test_recovery_counts_flushed_lines_and_ignores_truncated_tail(self):
        identity=self.archive.begin(self.anchor,'recording')
        self.archive.record(identity,self.event())
        with (self.root/f'{identity}.jsonl').open('a') as stream:
            stream.write('{broken')
        recovered=ChatArchive(self.root)
        data=recovered.messages(identity)
        self.assertEqual(data['session']['state'],'interrupted')
        self.assertEqual(data['session']['count'],1)
        self.assertEqual(len(data['messages']),1)
        self.assertNotEqual(recovered.begin(self.anchor,'recording'),identity)

    def test_local_text_is_small_and_content_limits_bound_growth(self):
        identity=self.archive.begin(self.anchor,'recording')
        for index in range(1000):
            self.archive.record(identity,self.event('一条普通的中文弹幕',str(index)))
        self.assertLess(self.archive.sessions()['total_bytes'],1024*1024)
        self.archive.record(identity,self.event('x'*10000,'long'))
        self.assertEqual(len(self.archive.messages(identity,query='xxxxx')['messages'][0]['content']),4000)
        self.assertNotIn('cookie',(self.root/f'{identity}.jsonl').read_text())

    def test_invalid_paths_symlinks_and_missing_files_are_not_read(self):
        with self.assertRaises(ValueError):self.archive.messages('../config')
        identity=self.archive.begin(self.anchor,'recording')
        target=Path(self.temporary.name)/'outside';target.write_text('secret')
        (self.root/f'{identity}.jsonl').symlink_to(target)
        with self.assertRaises(ValueError):self.archive.messages(identity)

    def test_disk_failure_isolated_from_recording_and_gifts(self):
        state=AppState.__new__(AppState)
        state.chat_archive=self.archive
        state.gifts=Mock()
        state.recorder=Mock()
        state._manual_chat_anchor=self.anchor
        with patch.object(self.archive,'record',side_effect=OSError('disk full')):
            state._on_interaction_event(self.event())
            state._on_interaction_event(self.event(identity='another'))
        self.assertEqual(state.gifts.record.call_count,2)
        self.assertEqual(state.recorder._append_log.call_count,1)

    def test_manual_archive_is_interrupted_when_listener_disconnects(self):
        state=AppState.__new__(AppState)
        state.chat_archive=self.archive
        state.gifts=Mock()
        state.recorder=Mock()
        state._manual_chat_anchor=self.anchor

        state._on_interaction_event({
            'type':'error',
            'message':'弹幕连接发生网络错误，请检查网络后重试。',
        })
        identity=self.archive.sessions()['sessions'][0]['id']
        state._on_interaction_event({
            'type':'system',
            'message':'弹幕监听已断开，请重新连接',
        })

        session=self.archive.messages(identity)['session']
        self.assertEqual(session['state'],'interrupted')
        self.assertEqual(session['last_error'],'弹幕连接发生网络错误，请检查网络后重试。')
        self.assertIsNone(state._manual_chat_anchor)

    def test_nonterminal_system_event_keeps_manual_archive_active(self):
        state=AppState.__new__(AppState)
        state.chat_archive=self.archive
        state.gifts=Mock()
        state.recorder=Mock()
        state._manual_chat_anchor=self.anchor

        state._on_interaction_event({'type':'system','message':'正在连接直播间弹幕…'})

        self.assertEqual(self.archive.sessions()['sessions'][0]['state'],'recording')
        self.assertEqual(state._manual_chat_anchor,self.anchor)

    def test_recording_monitor_and_manual_listener_archive_same_message_once(self):
        state=AppState.__new__(AppState)
        state.chat_archive=self.archive
        state.anchors=Mock()
        state.anchors.find_id_by_name.return_value='anchor-a'
        state.anchors.get.return_value=self.anchor
        state.anchor_live_url=Mock(return_value='https://live.douyin.com/123')
        state._recording_candidates={'主播甲':{'save_file_path':'/video/one.mp4'}}
        state._gift_monitor_lock=threading.RLock()
        state._gift_monitors={}
        state.gifts=Mock()
        state.recorder=Mock()
        state._manual_chat_anchor=self.anchor
        with patch('desktop_douyin.DouyinInteractionManager') as manager:
            state._start_gift_monitor('主播甲')
            callback=manager.call_args.kwargs['on_event']
            callback(self.event())
            state._on_interaction_event(self.event())
            self.assertEqual(self.archive.sessions()['sessions'][0]['count'],1)
            state._stop_gift_monitor('主播甲')
            manager.return_value.stop_listening.assert_called_once()
        self.assertEqual(self.archive.sessions()['sessions'][0]['state'],'completed')
        self.assertEqual(self.archive.sessions()['sessions'][0]['recording_file'],'one.mp4')

    def test_unmatched_recording_name_reports_archive_was_not_started(self):
        state=AppState.__new__(AppState)
        state.anchors=Mock()
        state.anchors.find_id_by_name.return_value=None
        state.recorder=Mock()
        state._gift_monitor_lock=threading.RLock()

        state._start_gift_monitor('旧昵称')

        state.recorder._append_log.assert_called_once()
        self.assertIn('弹幕归档未启动',state.recorder._append_log.call_args.args[0])

    def test_authenticated_archive_api_lists_and_searches_persisted_sessions(self):
        identity=self.archive.begin(self.anchor,'recording')
        self.archive.record(identity,self.event('API 搜索内容'))
        self.archive.end()
        state=Mock(chat_archive=self.archive)
        server=ThreadingHTTPServer(('127.0.0.1',0),make_handler(state,'test-token'))
        thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        try:
            base=f'http://127.0.0.1:{server.server_port}/api/chat-archives'
            with self.assertRaises(urllib.error.HTTPError) as denied:
                urllib.request.urlopen(base,timeout=5)
            self.assertEqual(denied.exception.code,403);denied.exception.close()
            request=urllib.request.Request(base,headers={'X-LiveRecorder-Token':'test-token'})
            with urllib.request.urlopen(request,timeout=5) as response:
                self.assertEqual(json.load(response)['sessions'][0]['count'],1)
            request=urllib.request.Request(base+f'/{identity}?query=API',headers={'X-LiveRecorder-Token':'test-token'})
            with urllib.request.urlopen(request,timeout=5) as response:
                self.assertEqual(json.load(response)['messages'][0]['content'],'API 搜索内容')
        finally:
            server.shutdown();server.server_close();thread.join(timeout=2)

    def test_monitor_only_live_status_auto_archives_chat_and_stops_on_offline(self):
        state = AppState.__new__(AppState)
        state.enable_live_chat_monitor = True
        anchor = {
            'id': 'anchor-a',
            'name': '主播甲',
            'live_url': 'https://live.douyin.com/123',
            'enabled_recording': True,
            'last_live_status': 'live',
        }
        state.chat_archive = self.archive
        state.anchors = Mock()
        state.anchors.list.return_value = [anchor]
        state.rooms = Mock()
        state.rooms.list.return_value = []
        state.gifts = Mock()
        state.recorder = Mock(is_running=False)
        state._gift_monitor_lock = threading.RLock()
        state._gift_monitors = {}
        state._live_chat_monitor_ids = set()
        state.sync_recording_rooms = Mock()
        state.resolve_anchor = Mock(return_value=(anchor, {'is_live': True, 'room_url': 'https://live.douyin.com/123'}))

        with patch('desktop_douyin.DouyinInteractionManager') as manager:
            state.check_anchors_live_status()
            manager.assert_called_once()
            manager.return_value.start_listening.assert_called_once_with(
                'https://live.douyin.com/123', room_identity={**anchor}
            )
            callback = manager.call_args.kwargs['on_event']
            callback(self.event('纯监听弹幕', 'm-live-1'))
            self.assertEqual(self.archive.sessions()['sessions'][0]['count'], 1)
            self.assertEqual(self.archive.sessions()['sessions'][0]['state'], 'recording')

            # Second poll while still live does not duplicate listener
            state.check_anchors_live_status()
            self.assertEqual(manager.call_count, 1)

            # Anchor goes offline -> stops listener and completes archive
            offline_anchor = {**anchor, 'last_live_status': 'offline'}
            state.anchors.list.return_value = [offline_anchor]
            state.resolve_anchor = Mock(return_value=(offline_anchor, {'is_live': False}))
            state.check_anchors_live_status()
            manager.return_value.stop_listening.assert_called_once()
            self.assertEqual(self.archive.sessions()['sessions'][0]['state'], 'completed')
            self.assertNotIn('anchor-a', state._gift_monitors)

    def test_monitor_only_chat_reconnects_after_disconnect_and_respects_disabled_or_server(self):
        from server_recording import ServerState

        state = AppState.__new__(AppState)
        state.enable_live_chat_monitor = True
        anchor = {
            'id': 'anchor-a',
            'name': '主播甲',
            'live_url': 'https://live.douyin.com/123',
            'enabled_recording': True,
            'last_live_status': 'live',
        }
        state.chat_archive = self.archive
        state.anchors = Mock()
        state.anchors.list.return_value = [anchor]
        state.rooms = Mock()
        state.rooms.list.return_value = []
        state.gifts = Mock()
        state.recorder = Mock(is_running=False)
        state._gift_monitor_lock = threading.RLock()
        state._gift_monitors = {}
        state._live_chat_monitor_ids = set()
        state.sync_recording_rooms = Mock()
        state.resolve_anchor = Mock(return_value=(anchor, {'is_live': True, 'room_url': 'https://live.douyin.com/123'}))

        with patch('desktop_douyin.DouyinInteractionManager') as manager:
            state.check_anchors_live_status()
            callback = manager.call_args.kwargs['on_event']
            callback({'type': 'system', 'message': '弹幕监听已断开，请重新连接'})
            self.assertEqual(self.archive.sessions()['sessions'][0]['state'], 'interrupted')
            self.assertNotIn('anchor-a', state._gift_monitors)

            # Next poll while still live reconnects cleanly
            state.check_anchors_live_status()
            self.assertEqual(manager.call_count, 2)

            # Disabled anchor stops existing monitor-only session
            disabled_anchor = {**anchor, 'enabled_recording': False}
            state.anchors.list.return_value = [disabled_anchor]
            state.resolve_anchor = Mock(return_value=(disabled_anchor, {'is_live': True, 'room_url': 'https://live.douyin.com/123'}))
            state.check_anchors_live_status()
            self.assertNotIn('anchor-a', state._gift_monitors)

        # Default AppState and ServerState both keep monitor-only auto chat disabled
        for cls in (AppState, ServerState):
            passive_state = cls.__new__(cls)
            passive_state.recorder = Mock(is_running=False)
            passive_state._gift_monitor_lock = threading.RLock()
            passive_state._gift_monitors = {}
            passive_state._live_chat_monitor_ids = set()
            with patch('desktop_douyin.DouyinInteractionManager') as manager:
                passive_state._sync_live_chat_monitor(anchor, {'is_live': True, 'room_url': 'https://live.douyin.com/123'})
                manager.assert_not_called()

    def test_server_chat_archive_backup_uploads_finished_sessions_once_and_keeps_local(self):
        from server_recording import _NoopGiftLedger, sync_chat_archives_to_baidupan

        noop_gifts = _NoopGiftLedger()
        self.assertIsNone(noop_gifts.begin(self.anchor, 'https://live.douyin.com/123'))
        self.assertIsNone(noop_gifts.record({'type': 'gift', 'gift_name': '火箭'}))

        # Active session should NOT be uploaded yet
        active_id = self.archive.begin({'id': 'anc-1', 'name': '主播甲'}, 'recording', '/v/live.ts')
        self.archive.record(active_id, self.event('还在播', 'm1'))

        # Finished empty session should NOT be uploaded
        empty_id = self.archive.begin({'id': 'anc-2', 'name': '主播乙'}, 'recording')
        self.archive.end('anc-2', 'recording')

        # Finished non-empty session SHOULD be uploaded and kept locally
        done_id = self.archive.begin({'id': 'anc-3', 'name': '主播丙'}, 'recording')
        self.archive.record(done_id, self.event('测试弹幕', 'm2'))
        self.archive.end('anc-3', 'recording')

        state = Mock()
        state.chat_archive = self.archive
        state.uploads.load_config.return_value = {
            'enabled': True, 'auto_upload': True, 'paused': False, 'remote_dir': '/apps/LiveRecorder',
        }
        sync_file = Path(self.temporary.name) / 'chat_baidupan_sync.json'
        uploads = []
        mkdirs = []

        def fake_upload(local_path, remote_path):
            uploads.append((local_path.name, remote_path))
            return True, ''

        count1 = sync_chat_archives_to_baidupan(
            state, sync_path=sync_file, upload_fn=fake_upload, mkdir_fn=mkdirs.append,
        )
        self.assertEqual(count1, 1)
        self.assertEqual(mkdirs, ['/apps/LiveRecorder/anchor-anc-3/chat'])
        self.assertEqual(len(uploads), 2)
        self.assertTrue(uploads[0][1].startswith('/apps/LiveRecorder/anchor-anc-3/chat/主播丙_'))
        self.assertTrue(uploads[0][1].endswith('.jsonl'))
        self.assertTrue(uploads[1][1].endswith('.json'))
        # Local files must remain intact
        self.assertTrue((self.root / f'{done_id}.jsonl').exists())
        self.assertTrue((self.root / f'{done_id}.json').exists())

        # Second run is idempotent
        count2 = sync_chat_archives_to_baidupan(
            state, sync_path=sync_file, upload_fn=fake_upload, mkdir_fn=mkdirs.append,
        )
        self.assertEqual(count2, 0)
        self.assertEqual(len(uploads), 2)


if __name__=='__main__':unittest.main()
