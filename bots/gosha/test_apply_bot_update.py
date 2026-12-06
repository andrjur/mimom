from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
import apply_bot_update as update
from task_queue import TaskQueue


class Gone(Exception): pass
class Zombie(Exception): pass


class UpdateTests(unittest.TestCase):
    def test_failed_preflight_never_stops_running_bot(self):
        process = Mock()
        process.username.return_value = 'PC\\Huawei'
        process.cmdline.return_value = ['python.exe', 'bridge.py']
        with patch.object(update, 'find_bot_processes', return_value=[process]), patch.object(update, 'preflight', side_effect=RuntimeError('Imports failed')), patch.object(update, 'launch') as launch:
            api = Mock(); api.Process.return_value.username.return_value = 'PC\\Huawei'
            with self.assertRaises(RuntimeError): update.apply(api)
            process.terminate.assert_not_called()
            launch.assert_not_called()

    def test_active_task_prevents_restart(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            queue = TaskQueue(root / 'telegram-queue.sqlite3')
            queue.enqueue(1, [1, 'work'])
            queue.claim()
            process = Mock()
            process.username.return_value = 'PC\\Huawei'
            process.cmdline.return_value = ['python.exe', str(root / 'telegram_bridge.py')]
            with patch.object(update, 'ROOT', root), patch.object(update, 'find_bot_processes', return_value=[process]), patch.object(update, 'preflight'), patch.object(update, 'launch') as launch:
                api = Mock(); api.Process.return_value.username.return_value = 'PC\\Huawei'
                with self.assertRaises(RuntimeError): update.apply(api)
                process.terminate.assert_not_called()
                launch.assert_not_called()

    def test_live_unverified_registered_pid_blocks_new_process(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'telegram-bridge.pid').write_text('123', encoding='utf-8')
            api = SimpleNamespace(process_iter=lambda fields: [], Process=lambda pid: SimpleNamespace(is_running=lambda: True), NoSuchProcess=Gone, ZombieProcess=Zombie)
            with patch.object(update, 'ROOT', root):
                with self.assertRaises(RuntimeError): update.find_bot_processes(api)


if __name__ == '__main__': unittest.main()
