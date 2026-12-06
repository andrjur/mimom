import json
from pathlib import Path
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
import rusgpt_accounts as accounts
import text_providers
import knyazev_fallback


def cipher(value, decrypt=False):
    return bytes(x ^ 87 for x in value)


class PersonalKeyTests(unittest.TestCase):
    def test_expensive_generation_blocked_before_post_even_with_modified_profile(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root/'private').mkdir()
            (root/'private/rusgpt-api-key.txt').write_text('shared-key')
            session = Mock()
            with patch.object(text_providers, 'requires_personal', return_value=True):
                with self.assertRaises(ValueError):
                    knyazev_fallback.generate(77, {'text_engine':'rusgpt', 'rusgpt_model':'anthropic/claude-opus-5.5'},
                        'private request', 'job', root, session, root)
            session.post.assert_not_called()

    def test_key_connection_is_encrypted_bound_to_sender_and_removed(self):
        with tempfile.TemporaryDirectory() as folder:
            account = {}
            accounts.command(folder, 11, account, '/rusgpt connect')
            key = 'rusgpt-test-secret-123456'
            session = Mock()
            session.get.return_value = SimpleNamespace(status_code=200, json=lambda:{'data':[]})
            answer = accounts.command(folder, 11, account, key, session, cipher)
            self.assertNotIn(key, answer)
            self.assertNotIn('rusgpt_connect_until', account)
            self.assertFalse(session.get.call_args.kwargs['allow_redirects'])
            self.assertEqual(accounts.personal_key(folder,11,cipher), key)
            self.assertIsNone(accounts.personal_key(folder,12,cipher))
            self.assertNotIn(key.encode(), next(Path(folder).rglob('*.bin')).read_bytes())
            accounts.command(folder,11,account,'/rusgpt disconnect')
            self.assertFalse(accounts.exists(folder,11))

    def test_invalid_key_is_not_persisted_and_never_echoed(self):
        with tempfile.TemporaryDirectory() as folder:
            session = Mock()
            session.get.return_value = SimpleNamespace(status_code=401)
            key = 'rusgpt-test-secret-123456'
            answer = accounts.command(folder,1,{},key,session,cipher)
            self.assertNotIn(key, answer)
            self.assertFalse(accounts.exists(folder,1))

    def test_expensive_unknown_and_stale_prices_fail_closed(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/'rusgpt-prices.json'
            def prices(cost, observed=None):
                path.write_text(json.dumps({'observed_at':time.time() if observed is None else observed,
                    'prices':{'model':{'currency':'RUB','input':1,'output':cost,'units':{'input':'mtok','output':'mtok'}}}}))
            prices(600)
            self.assertFalse(text_providers.requires_personal('model',folder))
            prices(600.01)
            self.assertTrue(text_providers.requires_personal('model',folder))
            prices(10, time.time()-3700)
            self.assertTrue(text_providers.requires_personal('model',folder))
            self.assertTrue(text_providers.requires_personal('unknown',folder))

    def test_expensive_model_never_receives_shared_key(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root/'private').mkdir()
            (root/'private/rusgpt-api-key.txt').write_text('shared-key')
            with patch.object(text_providers,'requires_personal',return_value=True):
                with self.assertRaises(ValueError):
                    text_providers.settings(root,'rusgpt',user=9)
                accounts.save_key(root,9,'personal-key',cipher)
                with patch.object(accounts,'personal_key',side_effect=lambda r,u: cipher(accounts._path(r,u).read_bytes(),True).decode() if accounts.exists(r,u) else None):
                    self.assertEqual(text_providers.settings(root,'rusgpt',user=9)['key'], 'personal-key')
                    with self.assertRaises(ValueError):
                        text_providers.settings(root,'rusgpt',user=10)

    def test_decrypt_failure_does_not_fall_back_to_shared_key(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)
            (root/'private').mkdir()
            (root/'private/rusgpt-api-key.txt').write_text('shared-key')
            with patch.object(accounts,'personal_key',side_effect=RuntimeError('decrypt failed')):
                with self.assertRaises(RuntimeError):
                    text_providers.settings(root,'rusgpt',user=9)


if __name__ == '__main__':
    unittest.main()
