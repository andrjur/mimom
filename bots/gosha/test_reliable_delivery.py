import json
from pathlib import Path
import tempfile
import unittest
import ast
import threading
from types import SimpleNamespace
from reliable_delivery import Delivery
from task_queue import TaskQueue


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.root = Path(self.folder.name)

    def test_confirmed_chunks_survive_restart(self):
        path = self.root / 'delivery.json'
        calls = []
        def invoke():
            calls.append(1)
            return {'message_id': 42}
        Delivery(path).call('sendMessage', {'text': 'answer'}, None, invoke)
        result = Delivery(path).call('sendMessage', {'text': 'answer'}, None, invoke)
        self.assertEqual(len(calls), 1)
        self.assertEqual(result['message_id'], 42)

    def test_failed_send_remains_retryable(self):
        path = self.root / 'delivery.json'
        with self.assertRaises(TimeoutError):
            Delivery(path).call('sendMessage', {}, None, lambda: (_ for _ in ()).throw(TimeoutError()))
        result = Delivery(path).call('sendMessage', {}, None, lambda: {'message_id': 7})
        self.assertEqual(result['message_id'], 7)

    def test_only_missing_chunks_are_sent(self):
        path = self.root / 'delivery.json'
        first = Delivery(path)
        first.call('sendMessage', {'text': 'one'}, None, lambda: 1)
        second = Delivery(path)
        second.call('sendMessage', {'text': 'one'}, None, lambda: self.fail('Duplicate'))
        self.assertEqual(second.call('sendMessage', {'text': 'two'}, None, lambda: 2), 2)

    def test_restart_recovers_job_but_not_publication(self):
        path = self.root / 'queue.db'
        q = TaskQueue(path)
        q.enqueue(1, [1, 'translate', None, False])
        q.enqueue(2, [1, 'publish', None, False, {'nonce': 'secret'}])
        q.claim(); q.claim()
        q = TaskQueue(path)
        q.recover_retryable()
        self.assertEqual(q.claim()[0], 1)
        self.assertIsNone(q.claim())
        with q.connect() as db:
            self.assertEqual(db.execute('select status from tasks where id=2').fetchone()[0], 'needs_review')

    def test_retry_delay_persists_and_does_not_block_new_work(self):
        path = self.root / 'queue.db'
        now = [1000]
        q = TaskQueue(path, clock=lambda: now[0])
        q.enqueue(1, [1, 'first', None, False])
        q.claim()
        self.assertEqual(q.retry(1, 'offline'), 30)
        q.enqueue(2, [1, 'second', None, False])
        self.assertEqual(q.claim()[0], 2)
        q.finish(2)
        q = TaskQueue(path, clock=lambda: now[0])
        self.assertIsNone(q.claim())
        now[0] += 30
        self.assertEqual(q.claim()[0], 1)
        self.assertEqual(q.retry(1, 'offline'), 120)

    def test_ready_result_skips_download_and_model_after_restart(self):
        import reliable_delivery
        source = Path(__file__).with_name('telegram_bridge.py').read_text(encoding='utf-8')
        tree = ast.parse(source)
        function = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == 'run')
        job = self.root / 'queue-7'
        job.mkdir()
        (job / 'answer.txt').write_text('Stored answer', encoding='utf-8')
        (job / 'ready.json').write_text(json.dumps({'voice_reply': False, 'scope_input': 'translate'}), encoding='utf-8')
        calls = []
        reliable_delivery.local.task_id = 7
        self.addCleanup(lambda: setattr(reliable_delivery.local, 'task_id', None))
        env = dict(profile=lambda chat: {}, prompt_lessons=SimpleNamespace(MARKER='lesson'),
                   ROOT=self.root, usage_stats=SimpleNamespace(safe_begin=lambda *a: None, safe_finish=lambda *a: None),
                   state={'owner': None},
                   reliable_delivery=reliable_delivery, JOBROOT=self.root, json=json,
                   topic=lambda text: 'test', record=lambda *a, **kw: None, log_poll=lambda *a: None,
                   redact=str, deliver_result=lambda *a: calls.append(a))
        exec(compile(ast.Module(body=[function], type_ignores=[]), '<run>', 'exec'), env)
        self.assertEqual(env['run'](1, 'translate', ('file-id', 'image.png', 'photo', 1)), 'Выполнено')
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][1], job)
        (job / 'input-manifest.json').write_text(json.dumps({'attachments': [
            {'name': 'large.mp4', 'status': 'unavailable'}]}), encoding='utf-8')
        self.assertEqual(env['run'](1, 'translate'), 'Ожидает материалов')
        self.assertEqual(len(calls), 2)

    def test_partial_delivery_always_warns_and_never_offers_publication(self):
        import re
        import reliable_delivery
        from unittest.mock import Mock
        source = Path(__file__).with_name('telegram_bridge.py').read_text(encoding='utf-8')
        fn = next(node for node in ast.parse(source).body
                  if isinstance(node, ast.FunctionDef) and node.name == 'deliver_result')
        (self.root / 'output').mkdir()
        (self.root / 'answer.txt').write_text('Черновик курса', encoding='utf-8')
        (self.root / 'publish-request.json').write_text('{}', encoding='utf-8')
        (self.root / 'input-manifest.json').write_text(json.dumps({'attachments': [
            {'name': 'lesson.mp4', 'status': 'unavailable'}]}), encoding='utf-8')
        rich = Mock(return_value=set())
        publication = Mock()
        env = dict(reliable_delivery=reliable_delivery, re=re, deliver_rich=rich,
                   offer_publication=publication, api=Mock(), send=Mock(), upload=Mock())
        exec(compile(ast.Module(body=[fn], type_ignores=[]), '<delivery>', 'exec'), env)
        env['deliver_result'](42, self.root, {}, None, False, 'Собери курс')
        delivered = rich.call_args.args[1]
        self.assertTrue(delivered.startswith('Неполный комплект материалов'))
        self.assertIn('lesson.mp4', delivered)
        self.assertIn('Черновик курса', delivered)
        publication.assert_not_called()
        self.assertIsNone(reliable_delivery.local.delivery)

    def test_needs_input_is_not_automatically_retried_after_restart(self):
        q = TaskQueue(self.root / 'queue.db', batch_window=0)
        task_id, _ = q.enqueue(1, [42, 'Собери курс', None, False])
        self.assertEqual(q.claim()[0], task_id)
        q.finish(task_id, 'needs_input')
        reopened = TaskQueue(self.root / 'queue.db', batch_window=0)
        reopened.recover_retryable()
        self.assertIsNone(reopened.claim())

    def test_scheduled_text_lesson_avoids_source_fetch_and_codex(self):
        from unittest.mock import Mock
        import reliable_delivery
        source=Path(__file__).with_name('telegram_bridge.py').read_text(encoding='utf-8')
        fn=next(node for node in ast.parse(source).body if isinstance(node,ast.FunctionDef) and node.name=='run')
        reliable_delivery.local.task_id=8
        self.addCleanup(lambda:setattr(reliable_delivery.local,'task_id',None))
        reserve=Mock(return_value='Готовый учебный текст')
        sources=Mock()
        env=dict(profile=lambda chat:{},prompt_lessons=SimpleNamespace(MARKER='/prompt-lesson'),
            ROOT=self.root,JOBROOT=self.root,state={'owner':None},reliable_delivery=reliable_delivery,
            usage_stats=SimpleNamespace(safe_begin=lambda *a:None,safe_finish=lambda *a:None),
            record=Mock(),topic=lambda text:'lesson',log_poll=Mock(),redact=str,
            knyazev_fallback=SimpleNamespace(engine=lambda *a:'auto'),reserve_result=reserve,
            youtube_sources=sources,vk_sources=sources,subprocess=Mock())
        exec(compile(ast.Module(body=[fn],type_ignores=[]),'<lesson-route>','exec'),env)
        self.assertEqual(env['run'](1,'/prompt-lesson\nData'),'Выполнено')
        reserve.assert_called_once();sources.prepare.assert_not_called();env['subprocess'].run.assert_not_called()


if __name__ == '__main__':
    unittest.main()
