import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
import browser_sources
import knyazev_fallback as fallback
import primary_recovery
import text_providers


class ProviderTests(unittest.TestCase):
    def setUp(self):
        # These tests cover routing, not live price-cache freshness. The
        # personal-key / expensive-model policy has its own account tests.
        policy = patch.object(text_providers, 'requires_personal', return_value=False)
        policy.start()
        self.addCleanup(policy.stop)

    def test_models_are_personal_and_default_can_be_restored(self):
        first, second = {'thread': 'keep'}, {}
        model = 'deepseek/deepseek-v4.1-flash-1017'
        fallback.command(first, '/engine rusgpt '+model, 1, 1)
        self.assertEqual(first['rusgpt_model'], model)
        self.assertNotIn('rusgpt_model', second)
        self.assertEqual(first['thread'], 'keep')
        fallback.command(first, '/engine codex', 1, 1)
        fallback.command(first, '/engine rusgpt', 1, 1)
        self.assertEqual(first['rusgpt_model'], model)
        fallback.command(first, '/engine rusgpt default', 1, 1)
        self.assertNotIn('rusgpt_model', first)
        self.assertEqual(text_providers.model_for(first, fallback.ROOT), 'qwen/qwen3.8-flash')

    def test_invalid_model_does_not_change_account_and_list_is_read_only(self):
        account = {'text_engine': 'codex', 'thread': 'keep'}
        before = dict(account)
        with self.assertRaises(ValueError):
            fallback.command(account, '/engine rusgpt https://evil.invalid', 1, 1)
        self.assertEqual(account, before)
        self.assertIn('qwen/qwen3.8-flash', fallback.command(account, '/engine models', 1, 1))
        self.assertEqual(account, before)

    def test_personal_model_is_used_by_provider(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root/'private').mkdir()
            (root/'private/rusgpt-api-key.txt').write_text('test-key')
            session = Mock()
            session.post.return_value = SimpleNamespace(status_code=200, json=lambda: {
                'choices': [{'message': {'content': 'answer'}}]})
            model = 'deepseek/deepseek-v4.1-flash-1017'
            fallback.generate(1, {'text_engine':'rusgpt', 'rusgpt_model':model}, 'x', 'job', root, session, root)
            self.assertEqual(session.post.call_args.kwargs['json']['model'], model)

    def test_dotenv_key_is_read_without_executing_or_loading_other_variables(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {'RUSGPT_API_KEY': ''}):
            root = Path(directory)
            path = root/'.env'
            path.write_text('# local secret\nOTHER=value\nRUSGPT_API_KEY="test-secret"\n')
            self.assertEqual(text_providers.settings(root, 'rusgpt')['key'], 'test-secret')
            path.write_text('RUSGPT_API_KEY=new-secret\n')
            self.assertEqual(text_providers.settings(root, 'rusgpt')['key'], 'new-secret')

    def test_rusgpt_endpoint_key_context_and_no_redirects(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root/'private').mkdir()
            (root/'private/rusgpt-api-key.txt').write_text('test-rus-secret')
            (root/'knyazev-api-key.txt').write_text('test-other-secret')
            session = Mock()
            session.post.return_value = SimpleNamespace(status_code=200, json=lambda: {
                'choices': [{'message': {'content': 'answer'}}]})
            account = {'text_engine': 'rusgpt', 'thread': 'same'}
            fallback.generate(2, account, 'user-two-request', 'job', root, session, root)
            call = session.post.call_args
            self.assertEqual(call.args[0], 'https://rus-gpt.com/api/v1/chat/completions')
            self.assertEqual(call.kwargs['headers']['Authorization'], 'Bearer test-rus-secret')
            self.assertFalse(call.kwargs['allow_redirects'])
            self.assertNotIn('tools', call.kwargs['json'])
            self.assertEqual(account['thread'], 'same')
            self.assertEqual(fallback.recent(1, root), [])
            self.assertIn('user-two-request', str(fallback.recent(2, root)))

    def test_missing_key_does_not_use_knyazev_key_for_rusgpt(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {'RUSGPT_API_KEY': ''}):
            root = Path(directory)
            (root/'knyazev-api-key.txt').write_text('wrong-provider-key')
            session = Mock()
            with self.assertRaises(ValueError):
                fallback.generate(1, {'text_engine': 'rusgpt'}, 'x', 'job', root, session, root)
            session.post.assert_not_called()

    def test_configuration_cannot_redirect_secret(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root/'private').mkdir()
            (root/'private/rusgpt-api-key.txt').write_text('secret')
            (root/'rusgpt-config.json').write_text(json.dumps({'base_url':'https://evil.invalid'}))
            self.assertEqual(text_providers.settings(root, 'rusgpt')['base'], 'https://rus-gpt.com/api/v1')

    def test_selection_and_reserve_label(self):
        account = {'thread': 'keep'}
        fallback.command(account, '/engine rusgpt', 1, 1)
        self.assertEqual(account, {'thread': 'keep', 'text_engine': 'rusgpt'})
        label = primary_recovery.reserve_label(1800000000, True, 'RusGPT')
        self.assertIn('RusGPT', label)
        self.assertNotIn('Knyazev', label)

    def test_vk_wall_and_documents_get_browser_recovery(self):
        for url in ('https://vk.ru/wall113253124_9048', 'https://vk.com/doc1_2'):
            result = browser_sources.context('download '+url)
            self.assertIn('Codex In-app Browser', result)
            self.assertIn('папку загрузок', result)
        for url in ('https://vk.ru.evil.invalid/wall1_2', 'https://vk.ru@evil.invalid/wall1_2', 'no link'):
            self.assertEqual(browser_sources.context(url), '')


if __name__ == '__main__':
    unittest.main()
