from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch
import requests
import media_transport


class DownloadRetryTests(TestCase):
    def test_tls_failure_retries_without_publishing_partial_file(self):
        session = Mock()
        session.exceptions = requests.exceptions
        response = Mock()
        response.iter_content.return_value = [b'image']
        session.get.side_effect = [requests.exceptions.SSLError('offline'), response]
        with TemporaryDirectory() as folder, patch('media_transport.time.sleep'):
            path = Path(folder) / 'photo.jpg'
            media_transport.download(lambda *a: {'file_path': 'photos/x.jpg'}, session,
                                     'test', 'https://api.telegram.org', 'id', path)
            self.assertEqual(path.read_bytes(), b'image')
            self.assertFalse(path.with_name('photo.jpg.part').exists())
            self.assertEqual(session.get.call_count, 2)

    def test_repeated_failure_never_commits_partial(self):
        session = Mock()
        session.exceptions = requests.exceptions
        session.get.side_effect = requests.exceptions.SSLError('offline')
        with TemporaryDirectory() as folder, patch('media_transport.time.sleep'):
            path = Path(folder) / 'photo.jpg'
            with self.assertRaises(requests.exceptions.SSLError):
                media_transport.download(lambda *a: {'file_path': 'photos/x.jpg'}, session,
                                         'test', 'https://api.telegram.org', 'id', path)
            self.assertFalse(path.exists())
