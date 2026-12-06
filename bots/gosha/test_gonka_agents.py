import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import gonka_agents as agents


class Response:
    status_code = 200

    def __init__(self, text='Заметки по источнику', tools=False):
        self.text = text
        self.tools = tools

    def json(self):
        message = {'content': self.text}
        if self.tools:
            message['tool_calls'] = [{'name': 'fake_tool'}]
        return {'choices': [{'message': message}],
                'usage': {'prompt_tokens': 30, 'completion_tokens': 5, 'total_tokens': 35,
                          'unexpected': 'private text'}}


class Session:
    def __init__(self, responses=None):
        self.calls = []
        self.responses = list(responses or [Response(), Response()])

    def post(self, url, **kwargs):
        self.calls.append((url, kwargs))
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response


class HelpersTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.root_patch = patch.object(agents, 'ROOT', self.root)
        self.root_patch.start()
        self.key = 'TEST_PRIVATE_PROVIDER_KEY'
        (self.root / 'knyazev-api-key.txt').write_text(self.key, encoding='utf-8')
        self.job = self.root / 'job'

    def tearDown(self):
        self.root_patch.stop()
        self.temp.cleanup()

    def enrich(self, session, user=1, account=None, transcript='Исходная расшифровка'):
        return agents.enrich(user, account if account is not None else {'gonka_agents_mode': 'on'},
                             'Сделай конспект', transcript, self.job, session)

    def test_default_off_and_empty_source_have_no_requests(self):
        session = Session()
        self.assertEqual(self.enrich(session, account={}), '')
        self.assertEqual(self.enrich(session, transcript=' '), '')
        self.assertEqual(session.calls, [])

    def test_two_roles_cache_and_usage_only_audit(self):
        session = Session()
        first = self.enrich(session)
        self.assertIn('Аналитик:', first)
        self.assertIn('Проверка:', first)
        self.assertEqual(len(session.calls), 2)
        self.assertEqual(self.enrich(session), first)
        self.assertEqual(len(session.calls), 2)
        audit = (self.root / 'telegram-gonka-agents.jsonl').read_text(encoding='utf-8')
        self.assertNotIn(self.key, audit)
        self.assertNotIn('Исходная расшифровка', audit)
        self.assertNotIn('private text', audit)
        self.assertEqual(json.loads(audit.splitlines()[0])['usage']['total_tokens'], 35)

    def test_no_history_or_other_accounts_and_user_cache_isolation(self):
        session = Session([Response() for _ in range(4)])
        self.enrich(session, account={'gonka_agents_mode': 'on', 'thread': 'SECRET_THREAD',
                                    'other_user': {'notes': 'ANOTHER_PERSON'}})
        self.enrich(session, user=2)
        self.assertEqual(len(session.calls), 4)
        for url, kwargs in session.calls:
            self.assertEqual(url, agents.BASE + '/chat/completions')
            body = json.dumps(kwargs['json'])
            self.assertNotIn('SECRET_THREAD', body)
            self.assertNotIn('ANOTHER_PERSON', body)
            self.assertNotIn('tools', kwargs['json'])
            self.assertFalse(kwargs['allow_redirects'])

    def test_model_input_and_output_config_limits_and_fingerprint(self):
        config = {'model': 'minimax-2.7', 'max_input_chars': 1000, 'max_tokens': 99999,
                  'timeout_seconds': 9999}
        (self.root / 'gonka-agents-config.json').write_text(json.dumps(config), encoding='utf-8')
        session = Session([Response() for _ in range(4)])
        self.assertIn('частично', self.enrich(session, transcript='x' * 2000))
        call = session.calls[0][1]
        self.assertEqual(len(json.loads(call['json']['messages'][1]['content'])['transcript']), 1000)
        self.assertEqual(call['json']['max_tokens'], 1800)
        self.assertEqual(call['timeout'], (10, 120))
        self.enrich(session, transcript='y' * 2000)
        self.assertEqual(len(session.calls), 4)

    def test_provider_failure_does_not_leak_or_run_reviewer(self):
        session = Session([RuntimeError(self.key)])
        self.assertEqual(self.enrich(session), '')
        self.assertEqual(len(session.calls), 1)
        self.assertNotIn(self.key, (self.root / 'telegram-gonka-agents.jsonl').read_text())

    def test_reviewer_failure_preserves_analyst_cache_for_retry(self):
        session = Session([Response(), RuntimeError('offline')])
        self.assertIn('не проверены', self.enrich(session))
        retry = Session([Response('Ошибок нет')])
        self.assertIn('Ошибок нет', self.enrich(retry))
        self.assertEqual(len(retry.calls), 1)

    def test_key_redaction_tool_rejection_and_missing_key(self):
        session = Session([Response(self.key), Response()])
        self.assertNotIn(self.key, self.enrich(session))
        for path in (self.job / 'gonka-agents').glob('*.json'):
            self.assertNotIn(self.key, path.read_text())
        self.assertEqual(self.enrich(Session([Response(tools=True)]), user=3), '')
        (self.root / 'knyazev-api-key.txt').unlink()
        self.assertEqual(self.enrich(Session(), user=4), '')

    def test_commands_are_personal_and_no_side_effect_on_unrelated_text(self):
        account = {'thread': 'unchanged'}
        self.assertIsNone(agents.command(account, '/engine'))
        self.assertIn('off', agents.command(account, '/agents status'))
        self.assertIn('on', agents.command(account, '/agents on'))
        self.assertEqual(account['gonka_agents_mode'], 'on')
        self.assertIn('off', agents.command(account, '/agents off'))
        self.assertEqual(account['thread'], 'unchanged')


if __name__ == '__main__':
    unittest.main()
