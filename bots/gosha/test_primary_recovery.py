import json
import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
import primary_recovery as recovery
from task_queue import TaskQueue


class PrimaryRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.now = 1000

    def test_exhausted_windows_require_latest_reset(self):
        windows = {'primary': {'usedPercent': 100, 'resetsAt': 2000},
                   'secondary': {'usedPercent': 100, 'resetsAt': 9000}}
        self.assertEqual(recovery.reset_plan(windows, self.now), (9030, True))
        windows['secondary']['usedPercent'] = 99
        self.assertEqual(recovery.reset_plan(windows, self.now), (2030, True))

    def test_rate_rpc_reads_only_limits_without_model_turn_or_reset_consumption(self):
        process = Mock()
        process.stdin = io.StringIO()
        process.stdout = io.StringIO(json.dumps({'id': 0, 'result': {}}) + '\n' + json.dumps({
            'id': 1, 'result': {'rateLimits': {'primary': {'usedPercent': 100, 'resetsAt': 2000}},
                              'accountId': 'PRIVATE', 'rateLimitResetCredits': {'id': 'DO_NOT_SPEND'}}}) + '\n')
        process.poll.return_value = None
        class KeepInput(io.StringIO):
            def close(self): self.saved = self.getvalue()
        process.stdin = KeepInput()
        with patch('runtime_paths.codex_executable', return_value='codex.exe'), patch.object(recovery.subprocess, 'Popen', return_value=process):
            result = recovery.read_limits()
        sent = process.stdin.saved
        self.assertIn('account/rateLimits/read', sent)
        self.assertNotIn('turn/start', sent)
        self.assertNotIn('consume', sent)
        self.assertNotIn('PRIVATE', json.dumps(result))
        self.assertEqual(result['primary']['resetsAt'], 2000)

    def test_missing_or_stale_reset_never_invents_time(self):
        self.assertEqual(recovery.reset_plan({}, self.now), (1900, False))
        self.assertEqual(recovery.reset_plan({'primary': {'usedPercent': 100, 'resetsAt': 999}}, self.now), (1900, False))
        label = recovery.reserve_label(1900, False)
        self.assertIn('РЕЗЕРВНЫЙ ДВИЖОК', label)
        self.assertIn('точное время сброса пока недоступно', label)

    def test_limits_reader_failure_does_not_prevent_saved_retry(self):
        reader = Mock(side_effect=RuntimeError('offline'))
        self.assertEqual(recovery.plan(self.root, now=self.now, reader=reader), (1900, False))

    def test_followup_persists_exact_payload_and_is_created_once(self):
        path = self.root / 'queue.db'
        q = TaskQueue(path, clock=lambda: self.now)
        payload = [42, 'Сделай схему', ['file', 'voice.ogg', 'voice', 20], False,
                   None, False, [], False, None, None,
                   [[42, 'Первое сообщение', None, False], [42, 'Уточнение', None, False]]]
        parent = q.enqueue(1, payload)[0]
        q.claim()
        first = q.schedule_primary(parent, 2000, True)
        self.assertEqual(q.schedule_primary(parent, 3000, True), first)
        q.finish(parent)
        reopened = TaskQueue(path, clock=lambda: self.now)
        self.assertIsNone(reopened.claim())
        self.now = 2000
        task, received = reopened.claim()
        self.assertEqual(received, payload)
        self.assertEqual(reopened.primary_followup(task), (parent,))
        reopened.defer_primary(task, 5000, True)
        self.assertIsNone(reopened.claim())
        self.now = 5000
        self.assertEqual(reopened.claim()[0], task)
        with reopened.connect() as db:
            self.assertEqual(db.execute('select count(*) from primary_followups').fetchone()[0], 1)

    def test_publication_cannot_be_automatically_scheduled(self):
        q = TaskQueue(self.root / 'queue.db')
        parent = q.enqueue(1, [42, 'publish', None, False, {'nonce': 'n'}])[0]
        with self.assertRaises(ValueError): q.schedule_primary(parent, 1000, True)

    def test_primary_wait_does_not_block_new_messages(self):
        q = TaskQueue(self.root / 'queue.db', clock=lambda: self.now)
        parent = q.enqueue(1, [42, 'old', None, False])[0]
        q.claim(); q.schedule_primary(parent, 10000, True); q.finish(parent)
        new = q.enqueue(2, [43, 'new', None, False])[0]
        self.assertEqual(q.claim()[0], new)


if __name__ == '__main__': unittest.main()
