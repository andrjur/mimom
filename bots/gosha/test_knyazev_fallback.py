import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
import knyazev_fallback as fallback


class FallbackTests(unittest.TestCase):
    def test_quota_is_not_forbidden_or_out_of_memory(self):
        for message in ('usage_limit_reached',"You've hit your usage limit",'HTTP 429','rate_limit_exceeded',
                        'Your subscription has expired','Your access token has expired. Please sign in again.'):
            self.assertTrue(fallback.quota_error(message),message)
        for message in ('403 Forbidden','memory allocation of 33554432 bytes failed','TimeoutError'):
            self.assertFalse(fallback.quota_error(message),message)

    def test_other_accounts_must_opt_in_and_threads_survive(self):
        a={'thread':'same'}
        self.assertEqual(fallback.engine(a,1,1),'auto')
        self.assertEqual(fallback.engine(a,2,1),'codex')
        fallback.command(a,'/engine gonka',2,1)
        self.assertEqual(a['thread'],'same')
        self.assertEqual(fallback.engine(a,2,1),'gonka')

    def test_context_is_one_thread_and_no_developer_or_tool_payloads(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);thread='11111111-1111-4111-8111-111111111111'
            def entry(role,text):
                return json.dumps({'type':'response_item','payload':{'type':'message','role':role,
                    'content':[{'type':'input_text','text':text}]}},ensure_ascii=False)
            (root/('rollout-'+thread+'.jsonl')).write_text('\n'.join([
                entry('developer','PRIVATE_DEVELOPER'),entry('user','Моя задача'),entry('assistant','Мой ответ')]),encoding='utf-8')
            (root/'rollout-22222222-2222-4222-8222-222222222222.jsonl').write_text(entry('user','OTHER_USER'),encoding='utf-8')
            result=fallback.session_messages(thread,root)
            self.assertEqual(len(result),2)
            self.assertNotIn('PRIVATE_DEVELOPER',str(result));self.assertNotIn('OTHER_USER',str(result))
            self.assertEqual(fallback.session_messages('../',root),[])
            self.assertLessEqual(sum(len(x['content']) for x in fallback.session_messages(thread,root,5)),5)

    def test_text_only_request_and_personal_ledger_roundtrip(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);(root/'knyazev-api-key.txt').write_text('fake-test-key')
            session=Mock()
            session.post.return_value=SimpleNamespace(status_code=200,json=lambda:{'choices':[{'message':{'content':'Ответ'}}]})
            reply=fallback.generate(1,{},'Запрос','job1',root,session,root)
            self.assertEqual(reply,'Ответ')
            self.assertNotIn('tools',session.post.call_args.kwargs['json'])
            self.assertFalse(session.post.call_args.kwargs['allow_redirects'])
            self.assertIn('Запрос',fallback.continuity(1,root))
            self.assertEqual(fallback.continuity(2,root),'')
            fallback.generate(1,{},'Запрос','job1',root,session,root)
            self.assertEqual(session.post.call_count,1)

    def test_missing_key_does_not_send_request(self):
        with tempfile.TemporaryDirectory() as directory:
            session=Mock()
            with self.assertRaises(ValueError):fallback.generate(1,{},'x','j',directory,session,directory)
            session.post.assert_not_called()

    def test_combined_history_is_bounded_and_audit_has_no_content_or_key(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);(root/'knyazev-api-key.txt').write_text('fake-test-key')
            session=Mock();session.post.return_value=SimpleNamespace(status_code=200,
                json=lambda:{'choices':[{'message':{'content':'Ответ'}}]})
            history=[{'role':'user','content':str(i)+'я'*30000} for i in range(20)]
            with patch.object(fallback,'session_messages',return_value=history), patch.object(fallback,'recent',return_value=history):
                fallback.generate(1,{},'Текущий вопрос','job',root,session,root)
            with fallback.ledger(root) as db:
                metadata=json.loads(db.execute('SELECT metadata FROM context_packets').fetchone()[0])
            self.assertLessEqual(metadata['text_bytes'],16000)
            self.assertNotIn('fake-test-key',json.dumps(metadata))
            self.assertEqual(session.post.call_args.kwargs['json']['messages'][-1]['content'],'Текущий вопрос')

    def test_skill_selection_uses_current_request_not_old_context(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);(root/'knyazev-api-key.txt').write_text('fake-test-key')
            session=Mock();session.post.return_value=SimpleNamespace(status_code=200,
                json=lambda:{'choices':[{'message':{'content':'Привет'}}]})
            with patch.object(fallback.text_skill_library,'bundle',return_value=('',[])) as bundle:
                fallback.generate(1,{},'Привет. Старые заметки: оффер и прогрев.','j',root,session,root,skill_query='Привет')
                bundle.assert_called_once_with({},'Привет')

    def test_provider_errors_do_not_leak_secret_or_reply_body(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);(root/'knyazev-api-key.txt').write_text('secret-test-key')
            session=Mock();session.post.return_value=SimpleNamespace(status_code=402)
            with self.assertRaises(RuntimeError) as error:fallback.generate(1,{},'x','j',root,session,root)
            self.assertNotIn('secret-test-key',str(error.exception));self.assertIn('402',str(error.exception))

    def test_tool_requests_are_not_executed(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);(root/'knyazev-api-key.txt').write_text('fake-test-key')
            session=Mock();session.post.return_value=SimpleNamespace(status_code=200,
                json=lambda:{'choices':[{'message':{'content':'','tool_calls':[{'name':'execute'}]}}]})
            with self.assertRaises(RuntimeError):fallback.generate(1,{},'x','j',root,session,root)



    def test_compact_lesson_skips_skill_library_and_conversation_archive(self):
        import prompt_lessons
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);(root/'knyazev-api-key.txt').write_text('fake-test-key')
            api=Mock();api.post.return_value=SimpleNamespace(status_code=200,json=lambda:{
                'choices':[{'message':{'content':'Готовый учебный ответ'}}],
                'usage':{'prompt_tokens':416,'completion_tokens':349}})
            prompt=prompt_lessons.MARKER+'\nГлавный акцент сегодня: факт. /proactive off 6\nНедавние запросы только получателя: '+json.dumps([{'request':'Моя задача'}])
            with patch.object(fallback.text_skill_library,'bundle',side_effect=AssertionError('No full skill library')):
                result=fallback.generate(1,{},prompt,'lesson-1',root,api)
            self.assertTrue(result.startswith('Готовый учебный ответ'))
            self.assertTrue(result.endswith('Отключить: /proactive off 6'))
            packet=api.post.call_args.kwargs['json']
            self.assertLess(sum(len(m['content'].encode()) for m in packet['messages']),5000)
            self.assertEqual(len(packet['messages']),2)
            self.assertIn('Моя задача',packet['messages'][-1]['content'])
            self.assertIn('Проверочный шаг',packet['messages'][0]['content'])

if __name__=='__main__':unittest.main()
