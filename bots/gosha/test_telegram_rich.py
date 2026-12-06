import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock
from types import SimpleNamespace
from telegram_rich import deliver, parts


class RichTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.photo = self.root / 'first photo.jpg'
        self.photo.write_bytes(b'image')
        self.text = '# План\n\nНачало\n\n![Первый](<' + str(self.photo) + '>)\n\nСередина\n\n![Второй](https://example.com/image.jpg)\n\nКонец'

    def tearDown(self):
        self.tmp.cleanup()

    def test_native_message_keeps_image_order_and_attachments(self):
        api, send, upload = Mock(), Mock(), Mock()
        consumed = deliver(42, self.text, self.root, api, send, upload)
        method, data, files = api.call_args.args
        self.assertEqual(method, 'sendRichMessage')
        rich = json.loads(data['rich_message'])
        self.assertEqual(len(rich['media']), 2)
        self.assertLess(rich['markdown'].index('image_0'), rich['markdown'].index('Середина'))
        self.assertLess(rich['markdown'].index('Середина'), rich['markdown'].index('image_1'))
        self.assertNotIn(str(self.root), rich['markdown'])
        self.assertIn('image_0', files)
        self.assertEqual(consumed, {self.photo.resolve()})
        send.assert_not_called()
        upload.assert_not_called()

    def test_explicit_rejection_falls_back_in_original_order(self):
        events = []
        def api(method, data, files=None):
            if method == 'sendRichMessage':
                error = RuntimeError('Rejected')
                error.response = SimpleNamespace(status_code=400)
                raise error
            events.append(('remote', data['photo']))
        deliver(42, self.text, self.root, api,
                lambda chat, text: events.append(('text', text)),
                lambda chat, path, kind: events.append(('local', path.name)))
        self.assertEqual([kind for kind, value in events], ['text', 'local', 'text', 'text', 'remote', 'text', 'text'])
        self.assertEqual(events[-1], ('text', 'Конец'))

    def test_network_timeout_is_not_retried(self):
        api, send, upload = Mock(side_effect=TimeoutError()), Mock(), Mock()
        with self.assertRaises(TimeoutError):
            deliver(42, self.text, self.root, api, send, upload)
        send.assert_not_called()
        upload.assert_not_called()

    def test_no_upload_outside_outbox_or_from_code_example(self):
        text = '![x](<../private.jpg>)\n\n```markdown\n![example](https://example.com/test.jpg)\n```'
        blocks, consumed = parts(text, self.root)
        self.assertTrue(all(block[0] == 'text' for block in blocks))
        self.assertFalse(consumed)


if __name__ == '__main__': unittest.main()
