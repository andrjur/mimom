import concurrent.futures
import json
from pathlib import Path
import tempfile
import unittest

from message_batch import prepare, DEFAULT_PROMPT, NeedsInput, input_warning
from media_transport import MediaTooLarge
from task_queue import TaskQueue


def item(chat=42, text='Сделай инфографику', attachment=None):
    return [chat, text, attachment, bool(attachment), None, False, [], False, None, None]


class BatchTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.now = 1000.0
        self.q = TaskQueue(self.root / 'queue.db', batch_window=10, clock=lambda: self.now)

    def tearDown(self):
        self.tmp.cleanup()

    def test_text_then_voice_waits_for_quiet_and_keeps_both(self):
        first = self.q.enqueue(1, item(), source_time=100)
        self.assertIsNone(self.q.claim())
        self.now += 9
        second = self.q.enqueue(2, item(text=DEFAULT_PROMPT, attachment=['v', 'voice.ogg', 'voice', 10]), source_time=109)
        self.assertEqual(first, second)
        self.now += 9.99
        self.assertIsNone(self.q.claim())
        self.now += .01
        payload = self.q.claim()[1]
        self.assertEqual(len(payload[10]), 2)
        self.assertEqual(payload[10][0][1], 'Сделай инфографику')
        self.assertEqual(payload[10][1][2][0], 'v')
        self.assertTrue(payload[3])

    def test_over_window_is_separate(self):
        a = self.q.enqueue(1, item(), source_time=100)
        b = self.q.enqueue(2, item(text='другая'), source_time=111)
        self.assertNotEqual(a[0], b[0])
        self.assertEqual(self.q.claim()[0], a[0])

    def test_minute_chain_waits_from_last_message_and_can_span_minutes(self):
        q = TaskQueue(self.root / 'minute.db', batch_window=60, clock=lambda: self.now)
        first = q.enqueue(1, item(text='Изучи эту воронку'), source_time=self.now)
        self.now += 55
        second = q.enqueue(2, item(text='Скриншот', attachment=['p', 'photo.jpg', 'photo', 10]), source_time=self.now)
        self.now += 55
        third = q.enqueue(3, item(text='А вот видео', attachment=['v', 'video.mp4', 'video', 20]), source_time=self.now)
        self.assertEqual(first, second)
        self.assertEqual(first, third)
        self.now += 59.99
        self.assertIsNone(q.claim())
        self.now += .01
        task_id, payload = q.claim()
        self.assertEqual(task_id, first[0])
        self.assertEqual(len(payload[10]), 3)
        self.assertEqual([x[1] for x in payload[10]], ['Изучи эту воронку', 'Скриншот', 'А вот видео'])
        self.assertIsNone(q.claim())

    def test_sixty_seconds_inclusive_and_sixty_one_separate(self):
        q = TaskQueue(self.root / 'boundary.db', batch_window=60, clock=lambda: self.now)
        first = q.enqueue(1, item(), source_time=self.now)
        self.now += 60
        second = q.enqueue(2, item(text='Продолжение'), source_time=self.now)
        self.assertEqual(first, second)
        self.now += 61
        third = q.enqueue(3, item(text='Следующая задача'), source_time=self.now)
        self.assertNotEqual(first[0], third[0])

    def test_live_config_and_restart_preserve_minute_chain(self):
        config = self.root / 'config.json'
        config.write_text(json.dumps({'quiet_seconds': 60}))
        path = self.root / 'config.db'
        q = TaskQueue(path, config_path=config, clock=lambda: self.now)
        first = q.enqueue(1, item(), source_time=self.now)
        self.now += 50
        reopened = TaskQueue(path, config_path=config, clock=lambda: self.now)
        self.assertEqual(reopened.enqueue(2, item(text='Второе'), source_time=self.now), first)
        self.now += 59
        self.assertIsNone(reopened.claim())
        self.now += 1
        self.assertEqual(len(reopened.claim()[1][10]), 2)
        config.write_text(json.dumps({'quiet_seconds': 120}))
        self.assertEqual(q.window(), 120)

    def test_different_users_never_merge(self):
        a = self.q.enqueue(1, item(chat=42), source_time=100)
        b = self.q.enqueue(2, item(chat=43), source_time=101)
        self.assertNotEqual(a[0], b[0])

    def test_batch_survives_restart_and_all_updates_are_idempotent(self):
        first = self.q.enqueue(1, item(), source_time=100)
        self.q.enqueue(2, item(text='вторая'), source_time=101)
        reopened = TaskQueue(self.root / 'queue.db', batch_window=10, clock=lambda: self.now)
        self.assertEqual(reopened.enqueue(2, item(text='вторая'), source_time=101), first)
        self.now += 10
        payload = reopened.claim()[1]
        self.assertEqual(len(payload[10]), 2)

    def test_chain_uses_gap_between_neighbors_not_total_span(self):
        for index in range(4):
            self.now += 9
            self.q.enqueue(index, item(text=str(index)), source_time=100 + 9 * index)
        self.assertEqual(self.q.count(), 1)
        self.now += 10
        self.assertEqual(len(self.q.claim()[1][10]), 4)

    def test_commands_and_approvals_are_barriers(self):
        for special in (item(text='/scope Напарник'), item(text='/audio "C:/a.wav"'),
                        [42, 'publish', None, False, {'nonce': 'approved'}]):
            with self.subTest(command=special[1]):
                q = TaskQueue(self.root / (str(abs(hash(special[1]))) + '.db'), batch_window=10, clock=lambda: self.now)
                ids = [q.enqueue(1, item(), source_time=100)[0],
                       q.enqueue(2, special, source_time=101)[0],
                       q.enqueue(3, item(text='после команды'), source_time=102)[0]]
                self.assertEqual(len(set(ids)), 3)

    def test_running_request_is_not_mutated(self):
        a = self.q.enqueue(1, item(), source_time=100)
        self.now += 10
        self.q.claim()
        b = self.q.enqueue(2, item(), source_time=101)
        self.assertNotEqual(a[0], b[0])

    def test_parallel_duplicates_do_not_duplicate_merged_members(self):
        self.q.enqueue(1, item(), source_time=100)
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            list(pool.map(lambda _: self.q.enqueue(2, item(text='уточнение'), source_time=101), range(16)))
        self.now += 10
        self.assertEqual(len(self.q.claim()[1][10]), 2)

    def test_every_attachment_and_transcript_reaches_single_prompt(self):
        downloads = []
        def download(file_id, path, size, category):
            downloads.append((file_id, path.name))
            path.write_bytes(b'data')
        messages = [item(text='Оформи это'), item(text=DEFAULT_PROMPT, attachment=['v1', 'voice.ogg', 'voice', 5]),
                    item(text=DEFAULT_PROMPT, attachment=['v2', 'voice.ogg', 'voice', 6]),
                    item(text='Референс', attachment=['p1', 'photo.jpg', 'photo', 7])]
        prompt, scope = prepare(messages, self.root, self.root / 'transcripts', download,
                                lambda path, folder: 'Текст из ' + path.name)
        self.assertEqual(len(downloads), 3)
        self.assertEqual(len({name for _, name in downloads}), 3)
        for expected in ('Оформи это', '02-voice.ogg', '03-voice.ogg', '04-photo.jpg', 'Текст из'):
            self.assertIn(expected, prompt)
        self.assertIn('Оформи это', scope)
        self.assertLess(prompt.index('Сообщение 1:'), prompt.index('Сообщение 4:'))

    def test_failed_transcription_retains_source_and_other_messages(self):
        def fail(*args):
            raise RuntimeError('ASR unavailable')
        prompt, _ = prepare([item(attachment=['v', 'voice.ogg', 'voice', 5]), item(text='Продолжение')],
                            self.root, self.root / 't', lambda *args: None, fail)
        self.assertIn('01-voice.ogg', prompt)
        self.assertIn('Продолжение', prompt)
        self.assertIn('распознать речь не удалось', prompt)

    def test_large_video_does_not_hide_following_workbook_or_text(self):
        attempts = []
        def download(file_id, path, size, category):
            attempts.append(file_id)
            if category == 'video':
                raise MediaTooLarge('Облачный предел 20 МБ')
            path.write_bytes(b'workbook')
        messages = [item(text='Собери курс'),
                    item(text=DEFAULT_PROMPT, attachment=['large', 'lesson.mp4', 'video', 55_000_000]),
                    item(text=DEFAULT_PROMPT, attachment=['small', 'workbook.docx', 'document', 54_263]),
                    item(text='Это текст с уточнениями')]
        prompt, scope = prepare(messages, self.root, self.root / 'transcription', download,
                                lambda *args: self.fail('Missing video must not be transcribed'))
        self.assertEqual(attempts, ['large', 'small'])
        self.assertIn('03-workbook.docx', prompt)
        self.assertIn('Это текст с уточнениями', scope)
        self.assertIn('НЕ получено и НЕ изучено', prompt)
        self.assertIn('Не публикуй', prompt)
        self.assertNotIn('Пользователь приложил файл: ' + str(self.root / '02-lesson.mp4'), prompt)
        manifest = json.loads((self.root / 'input-manifest.json').read_text(encoding='utf-8'))
        self.assertEqual(manifest['state'], 'partial')
        self.assertEqual([x['status'] for x in manifest['attachments']], ['unavailable', 'available'])
        self.assertNotIn('large', json.dumps(manifest))
        self.assertIn('lesson.mp4', input_warning(self.root))

    def test_all_attachments_unavailable_stops_before_model(self):
        def unavailable(*args):
            raise MediaTooLarge('20 МБ')
        with self.assertRaises(NeedsInput):
            prepare([item(attachment=['large', 'video.mp4', 'video', 55_000_000])],
                    self.root, self.root / 't', unavailable, lambda *args: None)
        self.assertIn('video.mp4', input_warning(self.root))

    def test_network_and_unexpected_failures_are_not_partial_successes(self):
        for error in (TimeoutError('private token URL'), ValueError('invalid metadata')):
            with self.subTest(error=type(error).__name__):
                def unavailable(*args):
                    raise error
                with self.assertRaises(type(error)):
                    prepare([item(attachment=['private-id', 'file.docx', 'document', 20])],
                            self.root, self.root / 't', unavailable, lambda *args: None)
                stored = (self.root / 'input-manifest.json').read_text(encoding='utf-8')
                self.assertNotIn('private', stored)
                self.assertEqual(json.loads(stored)['state'], 'interrupted')

    def test_complete_packet_has_no_warning_and_retains_raw_file_on_asr_failure(self):
        def download(file_id, path, *args):
            path.write_bytes(b'audio')
        prepare([item(attachment=['voice', 'voice.ogg', 'voice', 5])],
                self.root, self.root / 't', download, lambda *args: None)
        self.assertEqual(input_warning(self.root), '')
        manifest = json.loads((self.root / 'input-manifest.json').read_text(encoding='utf-8'))
        self.assertEqual(manifest['state'], 'complete')
        self.assertEqual(manifest['attachments'][0]['speech'], 'unavailable')


if __name__ == '__main__':
    unittest.main()
