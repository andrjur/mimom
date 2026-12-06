import datetime as dt
import json
from pathlib import Path
import tempfile
import threading
import unittest

from proactive import MSK, Proactive
from prompt_lessons import configure, next_run, recent_tasks, dispatch
from task_queue import TaskQueue


class PromptLessonTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.planner = Proactive(self.root / 'schedule.db')
        self.now = dt.datetime(2026, 11, 7, 12, tzinfo=MSK).timestamp()

    def tearDown(self):
        self.tmp.cleanup()

    def test_daily_owner_weekly_others_idempotent_and_pause_preserved(self):
        state = {'owner': 11, 'authorized_users': {'22': {}, '33': {}}}
        ids = configure(self.planner, state, now=self.now)
        self.planner.command(22, '/proactive off ' + str(ids[1]), 11)
        self.assertEqual(ids, configure(self.planner, state, now=self.now))
        with self.planner.db() as db:
            rows = db.execute('SELECT * FROM rules ORDER BY id').fetchall()
        self.assertEqual(len(rows), 3)
        self.assertEqual(json.loads(rows[0]['config'])['cadence'], 'daily')
        self.assertEqual(json.loads(rows[1]['config'])['cadence'], 'weekly')
        self.assertEqual(rows[1]['enabled'], 0)
        weekly = dt.datetime.fromtimestamp(rows[2]['next_run'], MSK)
        self.assertEqual((weekly.weekday(), weekly.hour), (0, 10))

    def test_monday_after_clock_skips_to_next_week(self):
        monday = dt.datetime(2026, 11, 9, 11, tzinfo=MSK).timestamp()
        result = next_run({'clock': '10:00', 'cadence': 'weekly'}, monday)
        self.assertEqual(dt.datetime.fromtimestamp(result, MSK).day, 16)

    def test_no_backlog_flood_and_durable_dispatch_no_batching(self):
        configure(self.planner, {'owner': 11}, others=False, now=self.now)
        later = self.now + 10 * 86400
        self.planner.due(later)
        item = self.planner.claim()
        queue = TaskQueue(self.root / 'tasks.db', batch_window=10)
        wake = threading.Event()
        rule = {'cadence': 'daily'}
        first = dispatch(self.root, queue, wake, item, rule)
        self.assertEqual(first, dispatch(self.root, queue, wake, item, rule))
        self.assertTrue(wake.is_set())
        claimed = queue.claim()
        self.assertIsNotNone(claimed)
        self.assertEqual(claimed[1][0], 11)
        self.assertIn('сразу содержательный ответ', claimed[1][1])
        self.assertIsNone(queue.claim())
        self.planner.due(later)
        self.assertIsNone(self.planner.claim())
        with self.planner.db() as db:
            self.assertGreater(db.execute('SELECT next_run FROM rules').fetchone()[0], later)

    def test_history_is_recipient_bound_recent_and_excludes_synthetic(self):
        events = self.root / 'telegram-events.jsonl'
        rows = [
            {'user': '11', 'kind': 'task_start', 'time': '2026-11-06T12:00:00', 'request': 'Напиши пост для моего блога'},
            {'user': '22', 'kind': 'task_start', 'time': '2026-11-06T12:00:00', 'request': 'PRIVATE OTHER ACCOUNT'},
            {'user': '11', 'kind': 'task_start', 'time': '2026-11-06T12:00:00', 'request': '/prompt-lesson old'},
            {'user': '11', 'kind': 'task_start', 'time': '2025-01-01T12:00:00', 'request': 'STALE'},
        ]
        events.write_text('\n'.join(json.dumps(r) for r in rows), encoding='utf-8')
        selected = recent_tasks(events, 11, now=dt.datetime.fromtimestamp(self.now, MSK))
        self.assertEqual([r['request'] for r in selected], ['Напиши пост для моего блога'])


if __name__ == '__main__':
    unittest.main()
