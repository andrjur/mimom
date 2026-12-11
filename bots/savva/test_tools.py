import json
from pathlib import Path
import socket
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
if sys.platform=='win32':sys.modules.setdefault('resource',SimpleNamespace(RUSAGE_SELF=0,getrusage=lambda _:SimpleNamespace(ru_maxrss=0)))
import bot
import assistant_tools
import knowledge
import web_reader


class ToolsTests(unittest.TestCase):
    def setUp(self):
        self.tmp=TemporaryDirectory()
        self.store=bot.Store(self.tmp.name)
        self.env={'ADMIN_ID':'1','GONKA_API_KEY':'PRIVATE'}
        self.store.accept({'update_id':1,'message':{'chat':{'id':1},'from':{'id':1},'text':'https://example.org/article','date':100}})
        with self.store.tx() as c:self.job=c.execute('SELECT * FROM jobs WHERE id=1').fetchone()

    def tearDown(self):self.tmp.cleanup()

    def test_preview_raw_url_and_telegram_wrappers(self):
        value='https://htmlpreview.github.io/?https://raw.githubusercontent.com/westbise/Signal-faq/refs/heads/main/Signal_faq.html'
        self.assertEqual(web_reader.urls('('+value+')')[0],'https://raw.githubusercontent.com/westbise/Signal-faq/refs/heads/main/Signal_faq.html')

    def test_rejects_non_public_dns_and_credentials(self):
        with patch.object(socket,'getaddrinfo',return_value=[(0,0,0,'',('127.0.0.1',80))]):
            with self.assertRaisesRegex(ValueError,'non_public'):web_reader.public_addresses('example.org',80)
        for value in ('file:///etc/passwd','http://name:password@example.org','https://example.org:9000'):
            with self.assertRaises(ValueError):web_reader.canonical(value)

    def test_mixed_public_private_answers_rejected(self):
        with patch.object(socket,'getaddrinfo',return_value=[(0,0,0,'',('93.184.216.34',443)),(0,0,0,'',('10.0.0.1',443))]):
            with self.assertRaises(ValueError):web_reader.public_addresses('example.org',443)

    def test_redirect_to_private_network_is_not_followed(self):
        response=Mock();response.status=302
        response.getheader.return_value='http://127.0.0.1/private'
        connection=Mock();connection.getresponse.return_value=response
        def resolver(host,port):
            if host=='127.0.0.1':raise ValueError('non_public_address')
            return ['93.184.216.34']
        with patch.object(web_reader,'PinnedHTTPS',return_value=connection):
            with self.assertRaisesRegex(ValueError,'non_public'):web_reader.fetch('https://example.org/',resolver=resolver)
        self.assertEqual(connection.request.call_count,1)

    def test_extracts_article_without_navigation_and_scripts(self):
        parser=web_reader.PageText()
        body='Actual article text. '*20
        parser.feed('<html><title>A title</title><nav>ignore</nav><main><article><p>'+body+'</p><script>do not include</script></article></main></html>')
        title,text=parser.result()
        self.assertEqual(title,'A title');self.assertIn(body.strip(),text)
        self.assertNotIn('ignore',text);self.assertNotIn('do not include',text)

    def test_tool_runs_once_for_all_fallback_models(self):
        api=Mock();api.json.side_effect=[bot.RemoteError(503),{'choices':[{'message':{'content':'Article summary'}}]}]
        with patch.object(web_reader,'fetch',return_value={'status':'ok','text':'Actual source '*100,'url':'https://example.org/article','http_status':200}) as reader:
            bot.generate(self.store,self.env,self.job,'Read https://example.org/article',api)
            self.assertEqual(reader.call_count,1)
        packets=[c.args[1]['messages'] for c in api.json.call_args_list]
        self.assertEqual(packets[0],packets[1]);self.assertIn('Actual source',json.dumps(packets[0]))
        report=assistant_tools.report(self.store,'1')
        self.assertIn('web.read',report);self.assertIn('LLM I/O 0/0',report)
        self.assertNotIn('web.read',assistant_tools.report(self.store,'2'))

    def test_browser_fallback_evidence_is_real_and_audited(self):
        api=Mock();api.json.return_value={'status':'ok','text':'Rendered source '*30,'method':'chromium_sandbox','url':'https://example.org/article'}
        env={**self.env,'BROWSER_ENDPOINT':'http://127.0.0.1:18761/render'}
        with patch.object(web_reader,'fetch',return_value={'status':'insufficient_text','text':''}):
            packet=assistant_tools.prepare(self.store,env,self.job,'https://example.org/article',api)
        self.assertIn('Rendered source',packet)
        report=assistant_tools.report(self.store,'1')
        self.assertIn('browser.read',report);self.assertIn('insufficient_text',report)

    def test_failed_page_cannot_be_reported_as_read(self):
        with patch.object(web_reader,'fetch',side_effect=TimeoutError('SECRET URL')):
            packet=assistant_tools.prepare(self.store,self.env,self.job,'https://example.org/article',Mock())
        self.assertIn('TimeoutError',packet);self.assertNotIn('SECRET URL',packet)
        self.assertIn('"status": "error"',packet)

    def test_retry_reuses_completed_tool_result(self):
        with patch.object(web_reader,'fetch',return_value={'status':'ok','text':'Source '*100}) as reader:
            for _ in range(2):assistant_tools.prepare(self.store,self.env,self.job,'https://example.org/article',Mock())
            self.assertEqual(reader.call_count,1)

    def test_explicit_save_persists_external_source_as_data(self):
        with patch.object(web_reader,'fetch',return_value={'status':'ok','text':'Some external source '*20}):
            assistant_tools.prepare(self.store,self.env,self.job,'Сохрани https://example.org/article',Mock())
        self.assertTrue(knowledge.Knowledge(self.store.folder/'knowledge.sqlite3').status('1')['ready'])
        self.assertIn('memory.save',assistant_tools.report(self.store,'1'))

    def test_hybrid_scope_dates_and_dimension(self):
        kb=knowledge.Knowledge(Path(self.tmp.name)/'knowledge.sqlite3')
        a=[1.0]+[0.0]*383;b=[0.0,1.0]+[0.0]*382
        base={'owner':'1','source':'gosha:1','title':'Блог','kind':'gosha','role':'owner_request','sent_at':1,'position':0}
        kb.put([{**base,'text':'Авторский блог и рилсы','vector':a},
                {**base,'owner':'2','text':'Авторский блог другого пользователя','vector':a},
                {**base,'source':'future','sent_at':500,'text':'Авторский блог будущего','vector':a},
                {**base,'source':'other','text':'Морские парусники','vector':b}])
        rows,meta=kb.search('1','Авторский блог',embedder=lambda _:a,before=100)
        self.assertEqual(meta['mode'],'hybrid');self.assertEqual(rows[0]['source'],'gosha:1')
        self.assertTrue(all(r['owner']=='1' and r['sent_at']<=100 for r in rows))
        rows,meta=kb.search('1','Авторский блог',embedder=lambda _:[0.0],before=100)
        self.assertEqual(meta['mode'],'lexical');self.assertEqual(meta['encoder_error'],'ValueError')

    def test_zero_counter_and_unknown_are_not_confused(self):
        kb=knowledge.Knowledge(Path(self.tmp.name)/'absent.sqlite3')
        rows,meta=kb.search('1','Блог')
        self.assertEqual(meta['status'],'not_imported');self.assertEqual(rows,[])

    def test_known_secrets_are_not_sent_as_tool_evidence(self):
        key='test-private-api-value-123456'
        packet=assistant_tools.prepare(self.store,{**self.env,'GONKA_API_KEY':key},self.job,'My API is '+key,Mock())
        self.assertNotIn(key,packet);self.assertIn('[SECRET_REMOVED]',packet)

    def test_own_greeting_does_not_load_archival_context(self):
        packet=assistant_tools.prepare(self.store,self.env,self.job,'как сам?',Mock())
        self.assertIn('Режим поиска этого запроса: none',packet)
        self.assertIn('not_needed',assistant_tools.report(self.store,'1'))

    def test_paid_empty_answer_usage_and_finish_reason_preserved(self):
        api=Mock();api.json.side_effect=[{'choices':[{'finish_reason':'length','message':{'content':''}}],
            'usage':{'prompt_tokens':1053,'completion_tokens':2500}}, {'choices':[{'finish_reason':'stop','message':{'content':'Done'}}]}]
        bot.generate(self.store,self.env,self.job,'Привет',api)
        with self.store.tx() as c:row=c.execute('SELECT * FROM calls ORDER BY id LIMIT 1').fetchone()
        self.assertEqual(row['output_tokens'],2500);self.assertEqual(row['failure_code'],'empty_answer_length')


if __name__=='__main__':unittest.main()
