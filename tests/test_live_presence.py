import unittest
from unittest.mock import Mock, patch
from desktop_app import AppState
from desktop_douyin import DouyinInteractionManager, LiveRoomInfo


class LivePresenceTests(unittest.TestCase):
    def setUp(self):
        self.anchor = {'id':'a', 'name':'fixture', 'live_url':'https://live.douyin.com/123',
                       'web_rid':'123', 'room_id':'old', 'sec_user_id':'sec', 'platform_user_id':'owner'}

    @patch('desktop_douyin._refresh_saved_live_room_info')
    def test_live_room_overrides_offline_profile_without_manual_listening(self, refresh):
        refresh.return_value = LiveRoomInfo('123','current','viewer','title','2',sec_anchor_id='sec')
        proof = DouyinInteractionManager().confirm_live_presence(self.anchor)
        self.assertTrue(proof['is_live'])
        self.assertEqual(proof['room_id'], 'current')

    @patch('desktop_douyin._refresh_saved_live_room_info')
    def test_wrong_creator_and_offline_room_are_not_positive_evidence(self, refresh):
        manager=DouyinInteractionManager()
        for status,owner in [('2','other'),('4','sec'),('cached','sec')]:
            refresh.return_value=LiveRoomInfo('123','current','viewer','title',status,sec_anchor_id=owner)
            self.assertIsNone(manager.confirm_live_presence(self.anchor))

    @patch('desktop_douyin._refresh_saved_live_room_info',return_value=None)
    @patch('desktop_douyin.time.time',return_value=100)
    def test_recent_messages_are_scoped_expire_and_ignore_old_sessions(self, now, refresh):
        manager=DouyinInteractionManager()
        manager._append_live_event({'type':'system'},0,'a')
        manager._append_live_event({'type':'gift_rank_snapshot'},0,'a')
        self.assertIsNone(manager.confirm_live_presence(self.anchor))
        manager._append_live_event({'type':'chat','content':'fixture'},0,'a')
        self.assertTrue(manager.confirm_live_presence(self.anchor)['is_live'])
        self.assertIsNone(manager.confirm_live_presence({**self.anchor,'id':'b'}))
        now.return_value=161
        self.assertIsNone(manager.confirm_live_presence(self.anchor))
        manager._presence_generation+=1
        manager._append_live_event({'type':'chat'},0,'a')
        self.assertIsNone(manager.confirm_live_presence(self.anchor))
        manager.stop_listening()
        self.assertEqual(manager._live_activity_at,0)

    def test_resolve_anchor_persists_live_status_for_recorder_and_menu(self):
        state=AppState.__new__(AppState)
        state.anchors=Mock()
        state.anchors.get.return_value=self.anchor
        state.anchors.update.side_effect=lambda _id,updates:{**self.anchor,**updates}
        state.interaction=Mock()
        state.interaction.resolve_live_room.return_value={
            'is_live':False,'room_url':self.anchor['live_url'],'web_rid':'123','sec_anchor_id':'sec'}
        state.interaction.confirm_live_presence.return_value={
            'is_live':True,'room_url':self.anchor['live_url'],'web_rid':'123','room_id':'current','sec_anchor_id':'sec'}
        anchor,_=state.resolve_anchor('a')
        self.assertEqual(anchor['last_live_status'],'live')
        self.assertEqual(anchor['room_id'],'current')
