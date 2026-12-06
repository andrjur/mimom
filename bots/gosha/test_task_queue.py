import ast
import concurrent.futures
import pathlib
import re
import tempfile
import threading
import unittest
from task_queue import TaskQueue
from proactive import Proactive
from receipt_images import Receipts
import voice_preferences
import gonka_agents
import calendar_bot


class QueueTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = pathlib.Path(self.tmp.name) / 'queue.sqlite3'
        self.q = TaskQueue(self.path)

    def tearDown(self):
        self.tmp.cleanup()

    def test_internal_jobs_do_not_reserve_future_telegram_updates(self):
        self.q.enqueue(900, [42, 'real'])
        internal, _ = self.q.enqueue(None, [42, 'internal'])
        for _ in range(3):
            reopened = TaskQueue(self.path)
        with reopened.connect() as db:
            self.assertEqual(db.execute('SELECT update_id FROM task_updates ORDER BY update_id').fetchall(), [(900,)])
        real, _ = reopened.enqueue(901, [42, 'new real'])
        self.assertNotEqual(real, internal)

    def test_database_guard_blocks_old_worker_null_mapping(self):
        internal, _ = self.q.enqueue(None, [42, 'internal'])
        with self.q.connect() as db:
            db.execute('INSERT INTO task_updates VALUES (?,?)', (None, internal))
            self.assertEqual(db.execute('SELECT count(*) FROM task_updates').fetchone()[0], 0)

    def test_legacy_phantom_update_is_removed_on_restart(self):
        internal, _ = self.q.enqueue(None, [42, 'internal'])
        with self.q.connect() as db:
            db.execute('DROP TRIGGER task_updates_no_internal')
            db.execute('INSERT INTO task_updates VALUES (?,?)', (901, internal))
        reopened = TaskQueue(self.path)
        real, _ = reopened.enqueue(901, [42, 'real'])
        self.assertNotEqual(real, internal)

    def test_busy_voice_is_saved_and_survives_restart(self):
        self.q.enqueue(100, [42, 'первая', None, False])
        first = self.q.claim()
        source = pathlib.Path(__file__).with_name('telegram_bridge.py').read_text(encoding='utf-8')
        tree = ast.parse(source)
        handler = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == 'process_update')
        state = {'owner': 42, 'profiles': {}, 'user_labels': {}}
        env = dict(state=state, authorized=lambda uid: uid == 42,
                   proactive=Proactive(pathlib.Path(self.tmp.name) / 'proactive.sqlite3'),
                   receipts=Receipts(pathlib.Path(self.tmp.name)),
                   voice_preferences=voice_preferences,
                   rusgpt_accounts=__import__('rusgpt_accounts'),
                   gonka_agents=gonka_agents,
                   calendar_bot=calendar_bot,
                   audit_incoming=lambda update, authorized: None,
                   profile=lambda uid: state['profiles'].setdefault(str(uid), {}),
                   save=lambda: None, log_poll=lambda text: None,
                   re=re, pathlib=pathlib, time=__import__('time'),
                   enqueue=lambda uid, payload, **kw: self.q.enqueue(uid, payload, **kw))
        exec(compile(ast.Module(body=[handler], type_ignores=[]), '<handler>', 'exec'), env)
        env['process_update']({'update_id': 101, 'message': {'from': {'id': 42},
            'chat': {'id': 42, 'type': 'private'}, 'voice': {'file_id': 'voice-id', 'file_size': 123}}})
        reopened = TaskQueue(self.path)
        self.assertEqual(reopened.count(), 2)
        reopened.finish(first[0])
        task_id, payload = reopened.claim()
        self.assertEqual(payload[2], ['voice-id', 'voice.ogg', 'voice', 123])
        self.assertTrue(payload[3])

    def test_retry_and_parallel_delivery_do_not_duplicate(self):
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            list(pool.map(lambda n: self.q.enqueue(200, [42, 'same']), range(30)))
        self.assertEqual(self.q.count(), 1)
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            claimed = list(pool.map(lambda n: self.q.claim(), range(8)))
        self.assertEqual(sum(row is not None for row in claimed), 1)

    def test_interrupted_job_is_not_replayed_pending_keeps_order(self):
        for n in range(3): self.q.enqueue(n, [42, str(n)])
        self.q.claim()
        reopened = TaskQueue(self.path)
        self.assertEqual(len(reopened.recover()), 1)
        self.assertEqual(reopened.claim()[1][1], '1')
        self.assertEqual(reopened.claim()[1][1], '2')
        self.assertIsNone(reopened.claim())

    def test_publication_confirmation_is_single_use(self):
        args = [42, 'publish', None, False, {'nonce': 'one-time'}]
        self.q.enqueue(300, args)
        self.q.enqueue(301, args)
        self.assertEqual(self.q.count(), 1)


if __name__ == '__main__':
    unittest.main()
