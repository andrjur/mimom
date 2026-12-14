import concurrent.futures
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock,patch
import demo_assistant as demo


class DemoTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.now=2000000;self.store=demo.Demo(self.tmp.name,lambda:self.now)

    def seed(self,count,uid='2',start=1,created=None):
        with self.store.db() as c:
            for n in range(count):c.execute("INSERT INTO jobs(id,uid,created,prompt,status) VALUES (?,?,?,'text','sent')",
                (start+n,uid,self.now-100 if created is None else created))

    def test_ten_requests_and_rolling_window(self):
        self.seed(10)
        self.assertIn('10 запросов',self.store.submit(11,2,'text'))
        self.now+=demo.WEEK
        self.assertIn('Принял',self.store.submit(11,2,'text'))
        self.assertIsNone(self.store.submit(11,2,'text'))

    def test_atomic_last_slot(self):
        self.seed(9)
        with concurrent.futures.ThreadPoolExecutor(4) as pool:
            list(pool.map(lambda ident:self.store.submit(ident,2,'text'),range(10,14)))
        with self.store.db() as c:self.assertEqual(c.execute('SELECT count(*) FROM jobs').fetchone()[0],10)

    def test_global_admission_and_budget(self):
        for n in range(20):self.seed(1,str(n+1),n+1)
        self.assertIn('Общий',self.store.submit(99,99,'text'))
        self.assertIn('Принял',self.store.submit(100,1,'text'))

    def test_prompt_is_bounded_and_current_preserved(self):
        current='Я'*2500
        history=[{'role':'user' if n%2==0 else 'assistant','content':'я'*20000} for n in range(40)]
        messages=demo.packet(current,history)
        self.assertEqual(messages[-1]['content'],current)
        self.assertLessEqual(sum(len(m['content'].encode()) for m in messages),12000)
        self.assertLessEqual(len(messages),7)

    def response(self,usage=None):
        return Mock(status_code=200,json=lambda:{'choices':[{'message':{'content':'Готовый текст'}}],
                                                'usage':usage or {}})

    def run_model(self,http,send=None):
        cfg={'base':'https://example.test/v1','key':'SECRET','model':demo.MODEL}
        with patch('text_providers.settings',return_value=cfg):
            return self.store.work_once(send or Mock(),http)

    def test_isolation_and_exact_usage(self):
        with self.store.db() as c:
            c.execute("INSERT INTO history(uid,role,content) VALUES ('999','user','OTHER_PRIVATE')")
        self.store.submit(1,2,'Мой текст')
        http=Mock();http.post.return_value=self.response({'prompt_tokens':83,'completion_tokens':19})
        send=Mock();self.run_model(http,send)
        body=http.post.call_args.kwargs['json']
        self.assertNotIn('OTHER_PRIVATE',str(body));self.assertNotIn('tools',body)
        self.assertFalse(body['enable_thinking']);self.assertEqual(body['max_tokens'],800)
        self.assertFalse(http.post.call_args.kwargs['allow_redirects'])
        self.assertIn('Вход: 83',send.call_args.args[1]);self.assertIn('Выход: 19',send.call_args.args[1])
        self.assertNotIn('SECRET',send.call_args.args[1]);self.assertIn('9/10',send.call_args.args[1])

    def test_missing_usage_is_explicit_estimate(self):
        self.store.submit(1,2,'Мой текст');http=Mock();http.post.return_value=self.response()
        send=Mock();self.run_model(http,send)
        self.assertIn('Вход: ~',send.call_args.args[1]);self.assertIn('включает оценки',self.store.stats())

    def test_exact_input_is_not_marked_approximate_when_output_missing(self):
        self.store.submit(1,2,'Мой текст');http=Mock()
        http.post.return_value=self.response({'prompt_tokens':83,'prompt_tokens_details':{'cached_tokens':40}})
        send=Mock();self.run_model(http,send)
        self.assertIn('Вход: 43 + кэш 40 = 83',send.call_args.args[1])
        self.assertIn('Выход: ~',send.call_args.args[1])

    def test_quota_totals_are_private_and_not_reset_with_context(self):
        self.seed(3,'2');self.seed(4,'3',10)
        self.assertIn('3 запросов',self.store.stats(2))
        self.assertIn('7 запросов',self.store.stats())
        msg={'update_id':123,'message':{'chat':{'id':2,'type':'private'},'from':{'id':2},'text':'/demo reset'}}
        with patch('demo_assistant.service',return_value=(self.store,Mock())):
            demo.route(self.tmp.name,msg,lambda _:False,Mock(),1)
        self.assertIn('3 запросов',self.store.stats(2))

    def test_failures_never_retry_or_switch_to_paid_provider(self):
        self.store.submit(1,2,'text');http=Mock();http.post.side_effect=TimeoutError('SECRET URL')
        self.run_model(http);self.run_model(http)
        self.assertEqual(http.post.call_count,1)
        self.assertNotIn('SECRET',self.store.stats())
        with self.store.db() as c:
            row=c.execute('SELECT * FROM jobs').fetchone()
        self.assertEqual(row['status'],'failed');self.assertEqual(row['error_kind'],'TimeoutError')

    def test_unknown_delivery_and_interrupted_call_are_not_repeated(self):
        self.store.submit(1,2,'text');http=Mock();http.post.return_value=self.response()
        self.run_model(http,Mock(side_effect=TimeoutError()))
        self.store.recover();self.assertFalse(self.run_model(http));self.assertEqual(http.post.call_count,1)
        with self.store.db() as c:c.execute("UPDATE jobs SET status='running'")
        self.store.recover()
        with self.store.db() as c:self.assertEqual(c.execute('SELECT status FROM jobs').fetchone()[0],'unknown')

    def test_oversized_input_is_not_silently_truncated(self):
        self.assertIn('Слишком длинный',self.store.submit(1,2,'я'*4000))
        with self.store.db() as c:self.assertEqual(c.execute('SELECT count(*) FROM jobs').fetchone()[0],0)

    def test_routing_cannot_upgrade_user_or_use_tools(self):
        send,wake=Mock(),Mock()
        def update(text,photo=False):
            msg={'from':{'id':2},'chat':{'id':2,'type':'private'},'text':text}
            if photo:msg['photo']=[{'file_id':'PRIVATE'}]
            return {'update_id':123,'message':msg}
        with patch('demo_assistant.service',return_value=(self.store,wake)):
            for text in ('/invite','/engine codex','/tools','/admin 2'):
                self.assertTrue(demo.route(self.tmp.name,update(text),lambda _:False,send,1))
            demo.route(self.tmp.name,update('read this',True),lambda _:False,send,1)
            self.assertFalse(demo.route(self.tmp.name,update('/start invite'),lambda _:False,send,1))
            self.assertFalse(demo.route(self.tmp.name,update('full'),lambda _:True,send,1))
        with self.store.db() as c:self.assertEqual(c.execute('SELECT count(*) FROM jobs').fetchone()[0],0)

    def test_owner_can_disable_demo(self):
        with self.store.db() as c:c.execute("INSERT INTO settings VALUES ('enabled','off')")
        self.assertIn('выключено',self.store.submit(1,2,'text'))

if __name__=='__main__':unittest.main()
