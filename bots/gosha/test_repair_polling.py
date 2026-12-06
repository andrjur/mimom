import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
import repair_telegram_polling as repair


class RepairTests(unittest.TestCase):
    def test_service_account_never_stops_bot(self):
        with patch.object(repair.psutil,'Process',return_value=Mock(username=lambda:'host\\codexsandboxonline')),patch.object(repair.apply_bot_update,'apply') as apply:
            with self.assertRaises(RuntimeError):repair.repair(True)
            apply.assert_not_called()

    def test_webhook_removal_preserves_updates(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);(root/'telegram-bot-token.txt').write_text('fake-token')
            (root/'telegram-polling.log').write_text('2099-01-01T00:00:00 polling ok\n')
            gateway=Mock(side_effect=[{'url':'https://example.com/hook','pending_update_count':3},True,{'url':''}])
            with patch.object(repair,'ROOT',root),patch.object(repair.psutil,'Process',return_value=Mock(username=lambda:'host\\Huawei')),patch.object(repair.apply_bot_update,'find_bot_processes',return_value=[]),patch.object(repair.apply_bot_update,'preflight'),patch.object(repair.apply_bot_update,'apply'),patch.object(repair,'telegram',gateway),patch.object(repair.time,'sleep'):
                result=repair.repair(True)
            self.assertEqual(result['polling'],'ok')
            gateway.assert_any_call('deleteWebhook','fake-token',{'drop_pending_updates':'false'})

    def test_no_mode_change_without_explicit_flag(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);(root/'telegram-bot-token.txt').write_text('fake-token')
            with patch.object(repair,'ROOT',root),patch.object(repair.psutil,'Process',return_value=Mock(username=lambda:'host\\Huawei')),patch.object(repair.apply_bot_update,'find_bot_processes',return_value=[]),patch.object(repair.apply_bot_update,'preflight'),patch.object(repair.apply_bot_update,'apply') as apply,patch.object(repair,'telegram',return_value={'url':'https://example.com/hook'}) as gateway:
                with self.assertRaises(RuntimeError):repair.repair(False)
                apply.assert_not_called();self.assertEqual(gateway.call_count,1)


if __name__=='__main__':unittest.main()
