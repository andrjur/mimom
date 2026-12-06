import ast
import concurrent.futures
import datetime as dt
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock
from proactive import Proactive, MSK


class ProactiveTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / 'rules.sqlite3'
        self.p = Proactive(self.path)
        self.now = dt.datetime(2026, 11, 6, 8, 0, tzinfo=MSK).timestamp()

    def tearDown(self): self.tmp.cleanup()

    def test_daily_timezone_and_no_restart_flood(self):
        self.p.command(1, '/schedule daily 09:00 Доброе утро', 1, self.now)
        self.p.due(self.now + 3599)
        self.assertIsNone(self.p.claim())
        restarted = Proactive(self.path)
        restarted.due(self.now + 4 * 86400)
        item = restarted.claim()
        self.assertEqual(item['text'], 'Доброе утро')
        restarted.due(self.now + 4 * 86400)
        self.assertIsNone(restarted.claim())
        with restarted.db() as db:
            following = db.execute('SELECT next_run FROM rules').fetchone()[0]
        self.assertGreater(following, self.now + 4 * 86400)

    def test_reminder_once_and_same_update_deduplicated(self):
        for n in range(2): self.p.command(1, '/remind 1 Проверить', 1, self.now, update_id=123)
        self.p.due(self.now + 60)
        self.assertEqual(self.p.claim()['text'], 'Проверить')
        self.p.due(self.now + 600)
        self.assertIsNone(self.p.claim())

    def event(self, uid=2, username='natalia_abeliar', text='PRIVATE CODE'):
        return {'update_id': 55, 'message': {'from': {'id': uid, 'username': username, 'first_name': 'Наталия'},
                'chat': {'type': 'private', 'id': uid}, 'text': text, 'date': self.now}}

    def test_sender_filter_keyword_and_no_private_content(self):
        self.p.command(1, '/watch @natalia_abeliar заявка', 1)
        self.p.observe(self.event(text='Нет совпадения'), 1)
        self.assertIsNone(self.p.claim())
        event = self.event(text='PRIVATE CODE: заявка')
        self.p.observe(event, 1)
        self.p.observe(event, 1)
        item = self.p.claim()
        self.assertIn('natalia_abeliar', item['text'])
        self.assertNotIn('PRIVATE CODE', item['text'])
        self.assertIsNone(self.p.claim())

    def test_only_owner_may_watch_other_users(self):
        with self.assertRaises(ValueError): self.p.command(2, '/watch others', 1)
        self.p.command(1, '/watch others', 1)
        self.p.observe(self.event(uid=1), 1)
        self.assertIsNone(self.p.claim())
        self.p.observe(self.event(uid=2), 1)
        self.assertEqual(self.p.claim()['recipient'], 1)

    def test_group_updates_do_not_trigger_private_watch(self):
        self.p.command(1, '/watch others', 1)
        event = self.event(); event['message']['chat']['type'] = 'group'
        self.p.observe(event, 1)
        self.assertIsNone(self.p.claim())

    def test_pause_resume_delete_scoped_to_recipient(self):
        self.p.command(1, '/remind 1 X', 1, self.now)
        with self.assertRaises(ValueError): self.p.command(2, '/proactive off 1', 1)
        self.p.command(1, '/proactive off 1', 1)
        self.p.due(self.now + 60)
        self.assertIsNone(self.p.claim())
        self.p.command(1, '/proactive on 1', 1)
        self.p.due(self.now + 60)
        self.p.command(1, '/proactive remove 1', 1)
        self.assertIsNone(self.p.claim())

    def test_interrupted_delivery_never_replayed(self):
        self.p.command(1, '/remind 1 X', 1, self.now)
        self.p.due(self.now + 60)
        self.p.claim()
        restored = Proactive(self.path)
        restored.recover()
        self.assertIsNone(restored.claim())
        with restored.db() as db:
            self.assertEqual(db.execute('SELECT status FROM deliveries').fetchone()[0], 'unconfirmed')

    def test_concurrent_claim_once(self):
        self.p.command(1, '/remind 1 X', 1, self.now)
        self.p.due(self.now + 60)
        with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
            result = list(pool.map(lambda n: self.p.claim(), range(6)))
        self.assertEqual(sum(item is not None for item in result), 1)

    def test_bad_times_and_missing_body_are_rejected(self):
        for command in ('/schedule daily 24:00 X', '/schedule daily 09:00', '/remind 0 X', '/schedule once 2000-01-01 09:00 X'):
            with self.assertRaises(ValueError): self.p.command(1, command, 1, self.now)

    def test_once_date_uses_moscow(self):
        self.p.command(1, '/schedule once 2026-11-06 09:00 Проверка', 1, self.now)
        self.p.due(self.now + 3600)
        self.assertEqual(self.p.claim()['text'], 'Проверка')

    def test_unauthorized_message_still_notifies_owner_without_creating_task(self):
        source = Path(__file__).with_name('telegram_bridge.py').read_text(encoding='utf-8')
        node = next(n for n in ast.parse(source).body if isinstance(n, ast.FunctionDef) and n.name == 'process_update')
        self.p.command(1, '/watch others', 1)
        enqueue = Mock()
        env = dict(proactive=self.p, state={'owner': 1}, authorized=lambda uid: False,
                   audit_incoming=lambda *args: None, log_poll=lambda text: None,
                   time=__import__('time'), hashlib=__import__('hashlib'), enqueue=enqueue)
        exec(compile(ast.Module(body=[node], type_ignores=[]), '<handler>', 'exec'), env)
        env['process_update'](self.event())
        self.assertEqual(self.p.claim()['recipient'], 1)
        enqueue.assert_not_called()


if __name__ == '__main__': unittest.main()
