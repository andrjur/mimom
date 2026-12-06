from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
from types import SimpleNamespace
import sys
import json
import bot_lifecycle as lifecycle


class LifecycleTests(unittest.TestCase):
    def test_scheduled_launch_is_not_a_child_of_the_caller(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'task-scheduler-enabled.json').write_text(json.dumps({'task_name':'Gosha Telegram Bot'}))
            (root / 'telegram-bridge.pid').write_text('456')
            process = Mock(pid=456)
            process.cmdline.return_value = ['pythonw.exe', str(root / 'telegram_bridge.py')]
            library = SimpleNamespace(Process=Mock(return_value=process), NoSuchProcess=RuntimeError)
            with patch.object(lifecycle, 'ROOT', root), patch.object(lifecycle.subprocess, 'run', return_value=Mock(returncode=0)) as run, patch.object(lifecycle.subprocess, 'Popen') as popen, patch.object(lifecycle.time, 'sleep'), patch.dict(sys.modules, {'psutil':library}):
                self.assertEqual(lifecycle.launch(['python.exe', 'bridge.py']).pid, 456)
                popen.assert_not_called()
                self.assertEqual(run.call_args_list[-1].args[0], ['schtasks.exe','/Run','/TN','Gosha Telegram Bot'])

    def test_failed_preflight_preserves_diagnostics_and_never_launches(self):
        with tempfile.TemporaryDirectory() as directory:
            result = Mock(returncode=1, stdout='', stderr='ModuleNotFoundError: requests\n')
            with patch.object(lifecycle, 'ROOT', Path(directory)), patch.object(lifecycle.subprocess, 'run', return_value=result), patch.object(lifecycle.subprocess, 'Popen') as popen:
                with self.assertRaises(RuntimeError): lifecycle.preflight(['python.exe', 'bridge.py'])
                self.assertIn('ModuleNotFoundError', (Path(directory) / 'telegram-startup.log').read_text(encoding='utf-8'))
                popen.assert_not_called()

    def test_failed_child_does_not_replace_verified_pid(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'telegram-bridge.pid').write_text('123', encoding='utf-8')
            child = Mock(pid=456)
            child.poll.return_value = 1
            child.returncode = 1
            with patch.object(lifecycle, 'ROOT', root), patch.object(lifecycle.subprocess, 'Popen', return_value=child), patch.object(lifecycle.time, 'sleep'):
                with self.assertRaises(RuntimeError): lifecycle.launch(['python.exe', 'bridge.py'])
                self.assertEqual((root / 'telegram-bridge.pid').read_text(encoding='utf-8'), '123')


if __name__ == '__main__': unittest.main()
