import json
from contextlib import closing
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

if sys.platform == 'win32':
    sys.modules.setdefault('resource', SimpleNamespace(RUSAGE_SELF=0, getrusage=lambda _: SimpleNamespace(ru_maxrss=0)))
import bot


class SavvaTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.store = bot.Store(self.tmp.name)
        self.env = {'ADMIN_ID': '1', 'RUS_GPT_API_KEY': 'PRIVATE', 'GONKA_API_KEY': 'PRIVATE'}

    def tearDown(self): self.tmp.cleanup()

    def job(self, text='Привет', ident=1, chat='1'):
        self.store.accept({'update_id': ident, 'message': {'chat': {'id': int(chat), 'type': 'private'},
            'from': {'id': int(chat)}, 'text': text}})
        with self.store.tx() as c: return c.execute('SELECT * FROM jobs WHERE id=?', (ident,)).fetchone()

    def test_owner_identity_and_private_chat_required(self):
        message = {'chat': {'id': 1, 'type': 'private'}, 'from': {'id': 1}}
        self.assertTrue(bot.authorized(message, self.env))
        for chat, sender, kind in [(1, 2, 'private'), (2, 2, 'private'), (1, 1, 'group')]:
            self.assertFalse(bot.authorized({'chat': {'id': chat, 'type': kind}, 'from': {'id': sender}}, self.env))

    def test_duplicate_update_and_scope_preserve_history(self):
        self.job('/new', 1); self.job('/new', 1)
        bot.dispatch(self.store, self.env, self.job('/scope работа', 2), Mock())
        third = self.job('Следующий вопрос', 3)
        self.assertEqual(third['scope'], 'работа')
        with self.store.tx() as c: self.assertEqual(c.execute('SELECT count(*) FROM jobs').fetchone()[0], 3)

    def test_three_gonka_failures_use_rusgpt_and_track_every_attempt(self):
        api = Mock()
        api.json.side_effect = [bot.RemoteError(429), bot.RemoteError(503), bot.RemoteError(500), {'choices': [{'message': {'content': 'Готово'}}],
            'usage': {'prompt_tokens': 100, 'completion_tokens': 20, 'prompt_tokens_details': {'cached_tokens': 50},
                      'completion_tokens_details': {'reasoning_tokens': 3}}}]
        self.assertEqual(bot.generate(self.store, self.env, self.job(), 'Привет', api), 'Готово')
        self.assertIn('rus-gpt.com', api.json.call_args.args[0])
        self.assertEqual([call.args[1]['model'] for call in api.json.call_args_list],
            ['deepseek-v4-flash', 'glm-5.3-flash', 'minimax-2.7', 'qwen/qwen3.8-flash'])
        report = self.store.stats()
        self.assertIn('Вход: 100', report)
        self.assertNotIn('PRIVATE', report)
        # Failed requests have unknown usage: do not invent a complete cache split.
        self.assertIn('Вход: 100', self.store.last_stats())
        self.assertNotIn('+ кэш', self.store.last_stats())
        self.assertIn('RemoteError', self.store.last_stats())

    def test_usage_equation_matches_owner_format(self):
        rows=[dict(input_tokens=1545864,cached_tokens=1521024,output_tokens=2054)]
        self.assertEqual(bot.token_lines(rows),['Вход: 24.8k + кэш 1.521M = 1.546M txt','Выход: 2.1k txt'])
        self.assertEqual(bot.token_lines([dict(input_tokens=40,cached_tokens=None,output_tokens=10)]),['Вход: 40 txt','Выход: 10 txt'])

    def test_meta_uses_successful_route_and_provider_reported_model(self):
        api=Mock();api.json.side_effect=[bot.RemoteError(503),{
            'model':'upstream/glm-5.3-flash','choices':[{'message':{'content':'Готово'}}],
            'usage':{'prompt_tokens':100,'completion_tokens':20}}]
        bot.generate(self.store,self.env,self.job(),'Привет',api)
        report=self.store.model_report('1')
        self.assertIn('ИИ: Gonka / Knyazev AI · glm-5.3-flash',report)
        self.assertIn('API: upstream/glm-5.3-flash',report)
        self.assertIn('deepseek-v4-flash [ошибка] → glm-5.3-flash [ответ]',report)
        self.assertIn('glm-5.3-flash',self.store.last_stats())
        self.assertNotIn('glm',self.store.model_report('2'))
        self.assertNotIn('PRIVATE',report)

    def test_meta_commands_and_typo_question_use_no_paid_request(self):
        api=Mock();api.json.return_value={'choices':[{'message':{'content':'Да'}}]}
        bot.generate(self.store,self.env,self.job(),'Привет',api)
        with patch.object(bot,'generate') as generate:
            for ident,text in enumerate(['/meta','/model last','Это диасик сейчас был на гонке?','На какой модели ты работаешь?','/cache'],2):
                reply=bot.dispatch(self.store,self.env,self.job(text,ident),Mock())
                self.assertIn('deepseek-v4-flash',reply)
            generate.assert_not_called()
        for text in ['Сравни DeepSeek и Qwen','Ты можешь написать модель станка?','Это дипсик? Объясни его архитектуру']:
            self.assertFalse(bot.model_question(text))

    def test_metadata_footer_stays_out_of_model_history(self):
        def fake_generate(store,env,job,content):
            bot.record_usage(store,job['id'],'gonka','deepseek-v4-flash',0,'completed',{'prompt_tokens':10,'completion_tokens':2})
            return 'Содержательный ответ'
        with patch.object(bot,'generate',side_effect=fake_generate):
            reply=bot.dispatch(self.store,self.env,self.job(),Mock())
        self.assertIn('ИИ: Gonka / Knyazev AI · deepseek-v4-flash',reply)
        self.assertIn('Вход: 10 txt',reply)
        with self.store.tx() as c:
            saved=c.execute("SELECT content FROM history WHERE role='assistant'").fetchone()[0]
        self.assertEqual(saved,'Содержательный ответ')

    def test_cache_supports_native_and_compatible_usage_without_inventing_hits(self):
        job=self.job()
        bot.record_usage(self.store,job['id'],'gonka','deepseek-v4-flash',0,'completed',{
            'prompt_tokens':100,'completion_tokens':10,'prompt_cache_hit_tokens':80})
        self.assertIn('Кэш входа: 80 из 100 (80.0%)',self.store.cache_report('1'))
        self.assertNotIn('80',self.store.cache_report('2'))
        bot.record_usage(self.store,job['id'],'rusgpt','qwen/qwen3.8-flash',0,'completed',{
            'input_tokens':100,'output_tokens':10,'input_tokens_details':{'cached_tokens':0}})
        self.assertIn('Кэш входа: 0 из 100',self.store.cache_report('1'))
        bot.record_usage(self.store,job['id'],'gonka','test',0,'completed',{
            'prompt_tokens':100,'prompt_tokens_details':{'cached_tokens':101}})
        self.assertIn('API не передал',self.store.cache_report('1'))

    def test_existing_usage_schema_migrates_without_losing_rows(self):
        import sqlite3
        folder=Path(self.tmp.name)/'legacy';folder.mkdir()
        with closing(sqlite3.connect(folder/'savva.sqlite3')) as c,c:
            c.execute('CREATE TABLE calls(id INTEGER PRIMARY KEY,job INTEGER,provider TEXT,model TEXT,created REAL,duration REAL,status TEXT,input_tokens INTEGER,output_tokens INTEGER,cached_tokens INTEGER,reasoning_tokens INTEGER,cost REAL)')
            c.execute("INSERT INTO calls(id,provider,model,status) VALUES(1,'gonka','old','completed')")
        store=bot.Store(folder)
        with store.tx() as c:
            row=c.execute('SELECT model,response_model FROM calls').fetchone()
        self.assertEqual(tuple(row),('old',None))

    def test_economical_order_manual_override_and_image_routing(self):
        self.assertEqual(bot.model_order(), ['deepseek','glm','minimax','qwen','omni'])
        self.assertEqual(bot.model_order('gonka'), bot.model_order())
        self.assertEqual(bot.model_order('glm'), ['glm','deepseek','minimax','qwen','omni'])
        self.assertIn('Авто:', bot.dispatch(self.store,self.env,self.job('/model auto'),Mock()))
        api=Mock();api.json.return_value={'choices':[{'message':{'content':'Фотография'}}]}
        content=[{'type':'text','text':'Что здесь?'},{'type':'image_url','image_url':{'url':'data:image/jpeg;base64,abc'}}]
        bot.generate(self.store,self.env,self.job(ident=2),content,api)
        self.assertEqual(api.json.call_args.args[1]['model'],'qwen/qwen3.8-flash')
        self.assertEqual(api.json.call_args.args[1]['messages'][-1]['content'][:len(content)],content)

    def test_history_and_notes_do_not_cross_users(self):
        with self.store.tx() as c:
            c.execute('INSERT INTO history(chat,scope,role,content,created) VALUES (?,?,?,?,?)', ('2', 'основная', 'user', 'OTHER_PRIVATE', 0))
            c.execute('INSERT INTO notes(chat,content,created) VALUES (?,?,?)', ('2', 'OTHER_NOTE', 0))
        api = Mock(); api.json.return_value = {'choices': [{'message': {'content': 'Да'}}]}
        bot.generate(self.store, self.env, self.job(), 'Привет', api)
        payload = json.dumps(api.json.call_args.args[1])
        self.assertNotIn('OTHER_PRIVATE', payload); self.assertNotIn('OTHER_NOTE', payload)

    def test_sent_time_not_processing_time_controls_recent_originals(self):
        job=self.job()
        raw=json.loads(job['raw']);raw['date']=10000
        with self.store.tx() as c:
            c.execute('UPDATE jobs SET raw=? WHERE id=?',(json.dumps(raw),job['id']))
            c.executemany('INSERT INTO history(chat,scope,role,content,created,sent_at) VALUES (?,?,?,?,?,?)',[
                ('1','основная','user','Свежий точный оригинал',999999,9999),
                ('1','основная','user','Старый '+('я'*5000),999999,1),
                ('1','основная','user','FUTURE_MESSAGE',999999,10001)])
            job=c.execute('SELECT * FROM jobs WHERE id=?',(job['id'],)).fetchone()
        api=Mock();api.json.return_value={'choices':[{'message':{'content':'Да'}}]}
        bot.generate(self.store,self.env,job,'Новый вопрос',api)
        messages=api.json.call_args.args[1]['messages']
        self.assertIn({'role':'user','content':'Свежий точный оригинал'},messages)
        self.assertNotIn('Старый '+('я'*5000),str(messages))
        self.assertNotIn('FUTURE_MESSAGE',str(messages))

    def test_last_usage_uses_compact_thresholds_without_reasoning_noise(self):
        job=self.job()
        import time
        bot.record_usage(self.store,job['id'],'gonka','test',time.monotonic(),'completed',
            {'prompt_tokens':40000,'completion_tokens':20,
             'completion_tokens_details':{'reasoning_tokens':5}})
        text=self.store.last_stats(job['id'])
        self.assertIn('Вход: 40k txt',text)
        self.assertNotIn('ответ модели I/O',text)
        self.assertNotIn('рассужден',text)

    def test_huge_archive_bounded_and_preserved_with_same_packet_on_fallback(self):
        with self.store.tx() as c:
            c.executemany('INSERT INTO history(chat,scope,role,content,created) VALUES (?,?,?,?,?)',
                [('1', 'основная', 'user' if i%2 == 0 else 'assistant', str(i)+'я'*14000, i) for i in range(100)])
        api = Mock(); api.json.side_effect = [bot.RemoteError(429), {'choices': [{'message': {'content': 'Да'}}]}]
        bot.generate(self.store, self.env, self.job(), 'Привет', api)
        bodies = [call.args[1] for call in api.json.call_args_list]
        self.assertEqual(bodies[0]['messages'], bodies[1]['messages'])
        with self.store.tx() as c:
            self.assertEqual(c.execute('SELECT count(*) FROM history').fetchone()[0], 100)
            metadata = json.loads(c.execute('SELECT metadata FROM context_packets').fetchone()[0])
        self.assertLessEqual(metadata['text_bytes'], 16000)
        self.assertIn('16 000', self.store.context_report('1'))
        self.assertNotIn('PRIVATE', self.store.context_report('1'))

    def test_ping_and_context_commands_do_not_invoke_models(self):
        for i, command in enumerate(('/ping', '/context'), 1):
            self.assertTrue(bot.dispatch(self.store, self.env, self.job(command, i), Mock()))
        with self.store.tx() as c: self.assertEqual(c.execute('SELECT count(*) FROM calls').fetchone()[0], 0)

    def test_long_current_file_is_not_silently_truncated(self):
        path=Path(self.tmp.name)/'long.txt';text='я'*55000;path.write_text(text,encoding='utf-8')
        job=dict(self.job());job['media']=str(path)
        content, _=bot.material(self.store,job,{'document':{'file_size':path.stat().st_size}},Mock())
        self.assertIn(text,content)
        api=Mock()
        with self.assertRaises(bot.context_budget.ContextTooLarge): bot.generate(self.store,self.env,job,content,api)
        api.json.assert_not_called()

    def test_invalid_answer_usage_counted_once_before_fallback(self):
        api=Mock();api.json.side_effect=[{'choices':[{'message':{'content':''}}],
            'usage':{'prompt_tokens':100,'completion_tokens':20}},
            {'choices':[{'message':{'content':'Да'}}],'usage':{'prompt_tokens':90,'completion_tokens':2}}]
        bot.generate(self.store,self.env,self.job(),'Привет',api)
        with self.store.tx() as c: rows=c.execute('SELECT input_tokens,status FROM calls ORDER BY id').fetchall()
        self.assertEqual([r[0] for r in rows],[100,90])
        self.assertEqual([r[1] for r in rows],['ValueError','completed'])

    def test_unknown_delivery_is_never_retried_after_restart(self):
        job = self.job()
        with self.store.tx() as c: c.execute("UPDATE jobs SET response='Ответ' WHERE id=1")
        with self.store.tx() as c: job = c.execute('SELECT * FROM jobs').fetchone()
        telegram = Mock(); telegram.call.side_effect = TimeoutError
        bot.deliver(self.store, job, telegram)
        self.store.recover()
        self.assertFalse(bot.work_once(self.store, self.env, telegram))
        self.assertEqual(telegram.call.call_count, 1)
        with self.store.tx() as c: self.assertEqual(c.execute('SELECT status FROM jobs').fetchone()[0], 'unknown')

    def test_verified_delivery_not_repeated_and_message_id_saved(self):
        self.job('/ping')
        telegram = Mock(); telegram.call.return_value = {'message_id': 123}
        self.assertTrue(bot.work_once(self.store, self.env, telegram))
        self.assertFalse(bot.work_once(self.store, self.env, telegram))
        with self.store.tx() as c:
            self.assertEqual(c.execute('SELECT message_id FROM sent').fetchone()[0], 123)
        payload=telegram.call.call_args.args[1]
        self.assertEqual(payload['parse_mode'],'HTML')

    def test_legacy_partial_response_keeps_original_chunk_boundaries(self):
        self.job()
        with self.store.tx() as c:
            c.execute("UPDATE jobs SET response=?,next_chunk=1 WHERE id=1", ('**'+('a'*4000)+'**',))
            job=c.execute('SELECT * FROM jobs WHERE id=1').fetchone()
        telegram=Mock(); telegram.call.return_value={'message_id':124}
        bot.deliver(self.store,job,telegram)
        payload=telegram.call.call_args.args[1]
        self.assertNotIn('parse_mode',payload)
        self.assertEqual(payload['text'],job['response'][3500:])

    def test_interrupted_generation_recovers_but_sending_becomes_unknown(self):
        self.job(ident=1); self.job(ident=2)
        with self.store.tx() as c:
            c.execute("UPDATE jobs SET status='generating'")
            c.execute("UPDATE jobs SET delivery='sending' WHERE id=2")
        self.store.recover()
        with self.store.tx() as c: rows = c.execute('SELECT status FROM jobs ORDER BY id').fetchall()
        self.assertEqual([r[0] for r in rows], ['pending', 'unknown'])

    def test_scope_command_updates_messages_already_waiting_in_queue(self):
        first = self.job('/scope новая', 1); second = self.job('Привет', 2)
        bot.dispatch(self.store, self.env, first, Mock())
        original = bot.generate
        try:
            bot.generate = Mock(return_value='Да')
            bot.dispatch(self.store, self.env, second, Mock())
            self.assertEqual(bot.generate.call_args.args[2]['scope'], 'новая')
        finally: bot.generate = original

    def test_failed_generation_can_be_explicitly_retried_after_notice_delivery(self):
        self.job(ident=1)
        with self.store.tx() as c: c.execute("UPDATE jobs SET generation_failed=1,response='Ошибка',status='failed',next_chunk=1 WHERE id=1")
        reply = bot.dispatch(self.store, self.env, self.job('/retry 1', 2), Mock())
        self.assertIn('разрешён', reply)
        with self.store.tx() as c: job = c.execute('SELECT * FROM jobs WHERE id=1').fetchone()
        self.assertIsNone(job['response']); self.assertEqual(job['next_chunk'], 0)
        self.assertEqual(job['status'], 'pending')


if __name__ == '__main__': unittest.main()
