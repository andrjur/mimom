import ast
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from unittest.mock import Mock

import telegram_incoming_log as incoming
import bot_log_report as report


class IncomingAuditTests(unittest.TestCase):
    def sample(self):
        return {'update_id': 123, 'message': {'message_id': 45,
                'from': {'id': 77, 'first_name': 'Test', 'last_name': 'Visitor',
                         'username': 'test_guest'},
                'chat': {'id': 77, 'type': 'private'}, 'text': 'PRIVATE SECRET'}}

    def test_rejected_sender_is_identified_without_body(self):
        with patch.object(incoming, 'record') as save:
            incoming.audit_incoming(self.sample(), lambda uid: False)
        kind, = save.call_args.args
        event = save.call_args.kwargs
        self.assertEqual(kind, 'message_received')
        self.assertEqual(event['name'], 'Test Visitor')
        self.assertEqual(event['username'], 'test_guest')
        self.assertFalse(event['access_allowed'])
        self.assertNotIn('PRIVATE SECRET', json.dumps(event))

    def test_callback_logs_the_person_who_clicked(self):
        event = {'update_id': 2, 'callback_query': {'from': {'id': 88, 'first_name': 'Clicker'},
                 'data': 'PRIVATE NONCE', 'message': self.sample()['message']}}
        with patch.object(incoming, 'record') as save:
            incoming.audit_incoming(event, lambda uid: uid == 88)
        self.assertEqual(save.call_args.kwargs['user'], '88')
        self.assertEqual(save.call_args.kwargs['incoming_type'], 'callback')
        self.assertNotIn('PRIVATE NONCE', json.dumps(save.call_args.kwargs))

    def test_missing_sender_and_logging_failure_do_not_block(self):
        with patch.object(incoming, 'record', side_effect=OSError):
            incoming.audit_incoming({}, lambda uid: False)
            incoming.audit_incoming(self.sample(), lambda uid: False)

    def test_audit_runs_before_unauthorized_message_is_rejected(self):
        source = Path(__file__).with_name('telegram_bridge.py').read_text(encoding='utf-8-sig')
        node = next(n for n in ast.parse(source).body if isinstance(n, ast.FunctionDef)
                    and n.name == 'process_update')
        self.assertIsInstance(node.body[0], ast.Expr)
        self.assertEqual(node.body[0].value.func.id, 'audit_incoming')
        events = []
        env = {'audit_incoming': lambda *a: events.append(a[0]),
               'proactive': Mock(),
               'authorized': lambda uid: False, 'log_poll': lambda *a: None,
               'state': {'owner': 1}, 'time': __import__('time'),
               'hashlib': __import__('hashlib'), 'ROOT': Path(__file__).parent, 'send': Mock()}
        exec(compile(ast.Module(body=[node], type_ignores=[]), '<isolated>', 'exec'), env)
        with patch('demo_assistant.route',return_value=False):
            env['process_update'](self.sample())
        self.assertEqual(len(events), 1)

    def test_report_includes_visitor_without_granting_access(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'telegram-jobs').mkdir()
            (root / 'telegram-state.json').write_text('{"owner": 1}', encoding='utf8')
            (root / 'telegram-polling.log').write_text('', encoding='utf8')
            (root / 'telegram-error.log').write_text('', encoding='utf8')
            (root / 'telegram-events.jsonl').write_text(json.dumps({
                'kind': 'message_received', 'time': '2026-11-05T20:00:00',
                'user': '77', 'name': 'Test Visitor', 'username': 'test_guest',
                'access_allowed': False}) + '\n', encoding='utf8')
            with patch.object(report, 'ROOT', root), patch.object(report, 'EVENTS', root / 'telegram-events.jsonl'), patch.object(report, 'OUT', root / 'report.html'):
                page = report.build().read_text(encoding='utf8')
            self.assertIn('test_guest', page)
            self.assertIn('Test Visitor', page)
            self.assertEqual(json.loads((root / 'telegram-state.json').read_text())['owner'], 1)


if __name__ == '__main__':
    unittest.main()
