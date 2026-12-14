import ast
import copy
import hashlib
from pathlib import Path
import threading
import unittest
from unittest.mock import Mock
import direct_commands as commands


class CommandTests(unittest.TestCase):
    def setUp(self):
        self.state={'owner':1,'authorized_users':{'2':{'name':'Admin','role':'admin'},'3':{'name':'User'}},
                    'profiles':{'3':{'thread':'keep'}}}
        self.save=Mock()

    def run_command(self,text,uid=1):
        return commands.handle(self.state,uid,uid,'private',text,self.save)

    def test_help_is_static_and_role_specific(self):
        self.assertIn('/invite',self.run_command('/help'))
        self.assertNotIn('/admin ID',self.run_command('/help',2))
        self.assertNotIn('/invite',self.run_command('/help',3))
        self.assertEqual(self.run_command('/help@GoshaBot'),self.run_command('/help'))
        self.save.assert_not_called()

    def test_unrelated_task_is_not_intercepted(self):
        self.assertFalse(commands.handles('Сделай справочник'))
        self.assertFalse(commands.handles('/start one-time-invite'))
        self.assertTrue(commands.handles('/start'))
        self.assertIsNone(self.run_command('Сделай справочник'))

    def test_denial_never_changes_state(self):
        before=copy.deepcopy(self.state)
        for uid in (3,99):
            for text in ('/invite','/users','/admins','/admin 3','/unadmin 2','/revoke 3'):
                self.run_command(text,uid)
        self.assertEqual(self.state,before);self.save.assert_not_called()
        self.assertEqual(commands.handle(self.state,1,100,'group','/invite',self.save),'')
        self.assertEqual(commands.handle(self.state,1,2,'private','/invite',self.save),'')

    def test_admin_can_invite_but_cannot_grant_admin(self):
        reply=self.run_command('/invite',2)
        code=reply.splitlines()[0].split(': ')[1]
        self.assertEqual(self.state['invite']['hash'],hashlib.sha256(code.encode()).hexdigest())
        self.assertNotIn(code,str(self.state));self.assertEqual(self.state['invite']['issuer'],2)
        self.assertTrue(commands.valid_invite(self.state,self.state['invite']))
        self.run_command('/admin 3',2)
        self.assertNotIn('role',self.state['authorized_users']['3'])

    def test_owner_promotes_only_connected_account(self):
        self.run_command('/admin 99');self.assertNotIn('99',self.state['authorized_users'])
        self.run_command('/admin 3');self.assertEqual(commands.role(self.state,3),'admin')
        self.run_command('/unadmin 3');self.assertEqual(commands.role(self.state,3),'user')
        self.run_command('/revoke 1');self.assertEqual(self.state['owner'],1)

    def test_revocation_preserves_history_and_protects_admins(self):
        self.run_command('/revoke 2',2);self.assertEqual(commands.role(self.state,2),'admin')
        self.run_command('/revoke 3',2);self.assertIsNone(commands.role(self.state,3))
        self.assertEqual(self.state['profiles']['3']['thread'],'keep')

    def test_demoted_admin_cannot_redeem_old_invite(self):
        self.run_command('/invite',2);invite=copy.deepcopy(self.state['invite'])
        self.run_command('/unadmin 2')
        self.assertNotIn('invite',self.state)
        self.assertFalse(commands.valid_invite(self.state,invite))
        self.assertTrue(commands.valid_invite(self.state,{}))

    def test_admin_cannot_cancel_other_issuer_invite(self):
        self.run_command('/invite');before=copy.deepcopy(self.state['invite'])
        self.run_command('/invite cancel',2);self.assertEqual(self.state['invite'],before)
        self.run_command('/invite cancel');self.assertNotIn('invite',self.state)

    def test_help_and_admin_commands_bypass_all_queue_and_model_paths(self):
        source=Path(__file__).with_name('telegram_bridge.py').read_text(encoding='utf-8-sig')
        node=next(n for n in ast.parse(source).body if isinstance(n,ast.FunctionDef) and n.name=='process_update')
        send,record=Mock(),Mock()
        env=dict(audit_incoming=Mock(),authorized=Mock(),state=self.state,state_lock=threading.RLock(),
                 save=self.save,send=send,record=record)
        # No queue, Codex, profile, proactive or tool objects exist in this isolated environment.
        exec(compile(ast.Module(body=[node],type_ignores=[]),'<fast-commands>','exec'),env)
        for text in ('/help','/tools','/invite','/users','/admins','/admin 3','/unadmin 3','/revoke 3'):
            env['process_update']({'update_id':5,'message':{'chat':{'id':1,'type':'private'},'from':{'id':1},'text':text}})
        self.assertEqual(send.call_count,8)
        self.assertNotIn('Одноразовый код',str(record.call_args_list))

    def test_pre_update_queued_help_also_bypasses_codex(self):
        source=Path(__file__).with_name('telegram_bridge.py').read_text(encoding='utf-8-sig')
        tree=ast.parse(source)
        worker=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=='queue_worker')
        branch=next(n for n in ast.walk(worker) if isinstance(n,ast.If)
                    and 'direct_commands.handles(args[1])' in ast.unparse(n.test))
        env=dict(args=[1,'/help',None],direct_commands=commands,state=self.state,
                 state_lock=threading.RLock(),save=self.save,send=Mock())
        exec(compile(ast.Module(body=[branch],type_ignores=[]),'<queued-help>','exec'),env)
        self.assertIn('Гоша: справка',env['send'].call_args.args[1])

if __name__=='__main__':unittest.main()
