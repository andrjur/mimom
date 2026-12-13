from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch
import requests
import media_transport


class DownloadRetryTests(TestCase):
    def test_size_limit_has_typed_error_before_any_request(self):
        api, session = Mock(), Mock()
        with self.assertRaises(media_transport.MediaTooLarge):
            media_transport.download(api, session, 'secret', 'https://api.telegram.org',
                                     'id', Path('unused.mp4'), 55_000_000, 'video')
        api.assert_not_called()
        session.get.assert_not_called()

    def test_getfile_size_rejection_has_same_typed_error(self):
        response = Mock(status_code=400)
        response.json.return_value = {'description': 'Bad Request: file is too big'}
        api = Mock(side_effect=requests.HTTPError(response=response))
        with self.assertRaises(media_transport.MediaTooLarge):
            media_transport.download(api, Mock(), 'secret', 'https://api.telegram.org',
                                     'id', Path('unused.mp4'), None, 'video')

    def test_other_bad_requests_keep_the_original_failure(self):
        response = Mock(status_code=400)
        response.json.return_value = {'description': 'Bad Request: wrong file identifier'}
        failure = requests.HTTPError(response=response)
        with self.assertRaises(requests.HTTPError) as caught:
            media_transport.download(Mock(side_effect=failure), Mock(), 'secret',
                                     'https://api.telegram.org', 'id', Path('unused.mp4'))
        self.assertIs(caught.exception, failure)

    def test_local_api_can_copy_large_video_without_cloud_limit(self):
        with TemporaryDirectory() as folder:
            source, target = Path(folder) / 'source.mp4', Path(folder) / 'target.mp4'
            source.write_bytes(b'local video')
            media_transport.download(lambda *args: {'file_path': str(source)}, Mock(),
                                     'secret', 'http://127.0.0.1:8081', 'id', target,
                                     55_000_000, 'video')
            self.assertEqual(target.read_bytes(), source.read_bytes())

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
