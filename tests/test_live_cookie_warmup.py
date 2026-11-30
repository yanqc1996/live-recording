import unittest
from unittest.mock import MagicMock, patch
from desktop_douyin import DouyinAuthState, _warm_live_room_cookies


class LiveCookieWarmupTests(unittest.TestCase):
    @patch('desktop_douyin.requests.Session')
    def test_missing_room_cookie_falls_back_to_public_homepage(self, factory):
        session = factory.return_value.__enter__.return_value
        jar = {}
        session.cookies.get_dict.side_effect = lambda: dict(jar)
        def get(url, **kwargs):
            if url == 'https://live.douyin.com/':
                jar['ttwid'] = 'fixture-public-token'
            response = MagicMock()
            response.cookies.get_dict.return_value = {}
            return response
        session.get.side_effect = get
        auth = DouyinAuthState.from_cookie('')
        _warm_live_room_cookies(auth, '123')
        self.assertEqual(session.get.call_count, 2)
        self.assertIn('ttwid=fixture-public-token', auth.cookie_str)
        self.assertFalse(auth.connected)

    @patch('desktop_douyin.requests.Session')
    def test_existing_public_cookie_does_not_need_extra_request(self, factory):
        session = factory.return_value.__enter__.return_value
        session.cookies.get_dict.return_value = {'ttwid':'fixture-token'}
        session.get.return_value.cookies.get_dict.return_value = {}
        _warm_live_room_cookies(DouyinAuthState.from_cookie(''), '123')
        self.assertEqual(session.get.call_count, 1)
