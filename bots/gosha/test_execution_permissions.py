import unittest
from execution_permissions import command, sandbox_for


class ExecutionPermissionsTests(unittest.TestCase):
    def test_only_known_owner_gets_full_execution(self):
        self.assertEqual(sandbox_for(123, '123'), 'danger-full-access')
        for user, owner in [(124, 123), (None, None), (123, None), (None, 123)]:
            self.assertEqual(sandbox_for(user, owner), 'workspace-write')

    def test_new_and_resumed_commands_explicitly_set_permissions(self):
        for thread in (None, 'thread-id'):
            for user, mode in [(123, 'danger-full-access'), (456, 'workspace-write')]:
                args = command('codex.exe', 'root', 'answer.txt', user, 123, thread, 'photo.png')
                self.assertIn('sandbox_mode="' + mode + '"', args)
                self.assertIn('approval_policy="never"', args)
                self.assertFalse(any('bypass' in arg for arg in args))
                self.assertEqual(args[-1], '-')
                self.assertEqual(args[args.index('-i') + 1], 'photo.png')
                self.assertEqual('resume' in args, bool(thread))
                self.assertEqual('-C' in args, not bool(thread))


if __name__ == '__main__':
    unittest.main()
