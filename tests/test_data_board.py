import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from desktop_app import AppState


class DataBoardTests(unittest.TestCase):
    def test_session_integrity_is_not_limited_to_media_browser_file_limit(self):
        old_file = {"path": "/fixture/old.mp4"}
        library = {"anchors": [{"anchor": "fixture", "files": [], "recording_sessions": [
            {"started_at": 1, "latest_modified": 2, "files": [old_file]}
        ]}]}
        measured = {"status": "healthy", "duration_seconds": 123}
        state = SimpleNamespace(
            output_path=lambda: Path('/fixture'),
            integrity=SimpleNamespace(results=lambda: {str(Path(old_file['path']).resolve()): measured}),
            gifts=SimpleNamespace(stats=lambda **kwargs: {}),
        )
        with patch('desktop_app.MediaLibrary') as media:
            media.return_value.scan.return_value = library
            result = AppState.media_library(state)
        self.assertEqual(result['anchors'][0]['recording_sessions'][0]['files'][0]['integrity'], measured)
