import json
from pathlib import Path
import tempfile
import unittest

from personal_corpus import prompt_context
from receipt_images import Receipts
from task_queue import TaskQueue


class ReceiptTests(unittest.TestCase):
    def test_safe_default_for_everyone_and_personal_switches(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            folder = root / 'receipt-images'
            folder.mkdir()
            for name in ('safe.jpg', 'adult.jpg', 'unknown.jpg'):
                (folder / name).write_bytes(b'photo')
            (folder / 'manifest.json').write_text(json.dumps([
                {'file':'safe.jpg', 'rating':'safe'}, {'file':'adult.jpg', 'rating':'adult'},
                {'file':'unknown.jpg', 'rating':'unknown'}, {'file':'../outside.jpg', 'rating':'safe'}]))
            receipts = Receipts(root)
            for user in ('Andrew', 'Natalia', 'Vladimir'):
                self.assertEqual(receipts.choose(user)[1].name, 'safe.jpg')
            receipts.command('Andrew', '/receipts off')
            self.assertEqual(receipts.choose('Andrew'), ('off', None))
            self.assertEqual(receipts.mode('Natalia'), 'safe')
            receipts.command('Vladimir', '/receipts text')
            self.assertEqual(Receipts(root).choose('Vladimir'), ('text', None))
            with self.assertRaises(ValueError):
                receipts.command('Natalia', '/receipts anything')

    def test_no_immediate_repeat(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); folder = root / 'receipt-images'; folder.mkdir()
            entries = []
            for i in range(3):
                name = str(i) + '.jpg'; (folder / name).write_bytes(b'photo')
                entries.append({'file':name, 'rating':'safe'})
            (folder / 'manifest.json').write_text(json.dumps(entries))
            receipts = Receipts(root)
            last = None
            for _ in range(20):
                chosen = receipts.choose(1)[1]
                self.assertNotEqual(chosen, last)
                last = chosen


class CorpusTests(unittest.TestCase):
    def test_all_scopes_same_owner_only_and_forwarded_attribution(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); folder = root / '840028108'; folder.mkdir()
            (folder / 'index.json').write_text(json.dumps({'user_id':'840028108', 'name':'Владимир',
                'posts':[{'id':1, 'date':'2026-01-01', 'text':'Метанавыки и стресс', 'forwarded_from':'Автор'}]}), encoding='utf-8')
            first = prompt_context(840028108, 'Напарник, метанавыки', root)
            second = prompt_context(840028108, 'Помощница, стресс', root)
            self.assertIn('Метанавыки', first); self.assertIn('Метанавыки', second)
            self.assertIn('переслано: Автор', first)
            self.assertEqual(prompt_context(954230772, 'метанавыки', root), '')
            self.assertEqual(prompt_context('../840028108', 'метанавыки', root), '')

    @unittest.skipUnless((Path(__file__).parent/'personal-context'/'840028108'/'index.json').exists(), 'Private corpus is intentionally not published')
    def test_real_export_import_is_complete(self):
        root = Path(__file__).parent / 'personal-context' / '840028108'
        data = json.loads((root / 'index.json').read_text(encoding='utf-8'))
        self.assertEqual(len(data['posts']), 433)
        self.assertEqual(sum(bool(p['forwarded_from']) for p in data['posts']), 32)
        self.assertNotIn(chr(0x2014), (root / 'texts.txt').read_text(encoding='utf-8'))

    def test_actual_neighbor_timing_is_one_job_after_quiet_window(self):
        with tempfile.TemporaryDirectory() as directory:
            now = [100.0]
            queue = TaskQueue(Path(directory) / 'queue.sqlite3', batch_window=10, clock=lambda: now[0])
            first = queue.enqueue(40, [1, 'Первое сообщение', None, False], source_time=1794055276)
            now[0] += .412
            second = queue.enqueue(41, [1, 'Продолжение', None, False], source_time=1794055276)
            self.assertEqual(first, second)
            self.assertIsNone(queue.claim())
            now[0] += 10
            task, payload = queue.claim()
            self.assertEqual(task, first[0]); self.assertEqual(len(payload[10]), 2)


if __name__ == '__main__':
    unittest.main()
