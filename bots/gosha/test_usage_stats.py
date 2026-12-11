import ast
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
import usage_stats as stats
import backfill_usage_stats as backfill
import codex_usage_session as sessions


class UsageTests(unittest.TestCase):
    def setUp(self):
        self.tmp=TemporaryDirectory();self.root=Path(self.tmp.name)
    def tearDown(self):
        stats.LOCAL.run_id=None;self.tmp.cleanup()

    def test_numeric_whitelist_and_inclusive_cached_tokens(self):
        use=stats.normalize({'prompt_tokens':100,'completion_tokens':20,
            'prompt_tokens_details':{'cached_tokens':70,'secret':'do-not-store'},
            'completion_tokens_details':{'reasoning_tokens':5}, 'token':'PRIVATE_KEY'})
        self.assertEqual(use,dict(input_tokens=100,output_tokens=20,cached_tokens=70,reasoning_tokens=5,total_tokens=120))
        self.assertIsNone(stats.normalize({'input_tokens':True,'output_tokens':-1})['input_tokens'])
        self.assertNotIn('PRIVATE',json.dumps(use))

    def test_canonical_usage_roundtrip_preserves_cache_and_reasoning(self):
        value=stats.normalize({'input_tokens':100,'output_tokens':20,'cached_input_tokens':70,'reasoning_output_tokens':5})
        stats.record_call(self.root,'queue-1',1,'codex','test',value)
        with stats.db(self.root) as con:row=con.execute('SELECT * FROM calls').fetchone()
        self.assertEqual(row['cached_tokens'],70);self.assertEqual(row['reasoning_tokens'],5)

    def test_known_api_after_unbilled_failed_primary_has_only_exact_usage(self):
        stats.record_call(self.root,'queue-295',1,'codex','unknown',None,status='failed')
        stats.record_call(self.root,'queue-295',1,'gonka','deepseek',dict(prompt_tokens=10288,completion_tokens=330,cached_tokens=0))
        self.assertEqual(stats.task_report(self.root,'queue-295'),'Вход: 10.3k txt\nВыход: 330 txt')

    def test_capture_records_failed_and_successful_calls(self):
        output=json.dumps({'type':'turn.completed','usage':{'input_tokens':100,'output_tokens':7}})
        handle=stats.begin(self.root,'queue-1',1)
        response=SimpleNamespace(stdout=output,returncode=0)
        self.assertIs(stats.capture_codex(self.root,'queue-1',1,lambda:response),response)
        with self.assertRaises(TimeoutError):
            stats.capture_codex(self.root,'queue-1',1,Mock(side_effect=TimeoutError))
        stats.finish(self.root,handle,'completed')
        report=stats.task_report(self.root,'queue-1')
        self.assertNotIn('100',report);self.assertEqual(report,'')
        with stats.db(self.root) as con:self.assertEqual(con.execute('SELECT count(*) FROM calls').fetchone()[0],2)

    def test_unauthorized_never_reads_or_creates_stats_even_with_owner_argument_in_text(self):
        for user,chat,kind in [(2,2,'private'),(1,2,'private'),(1,1,'group'),(None,None,'private')]:
            reply=stats.command(self.root,user,chat,kind,'/stats task 1 owner=1',1)
            self.assertIn('только владельцу',reply)
        self.assertFalse((self.root/'private').exists())
        self.assertIsNone(stats.command(self.root,1,1,'private','hello',1))

    def test_command_periods_job_and_opt_out(self):
        handle=stats.begin(self.root,'queue-284',1)
        stats.record_call(self.root,'queue-284',1,'rusgpt','qwen/model',{'prompt_tokens':40,'completion_tokens':10})
        stats.finish(self.root,handle,'completed')
        self.assertEqual('Вход: 40 txt\nВыход: 10 txt',stats.command(self.root,1,1,'private','/stats last',1))
        self.assertIn('Вход: 40',stats.command(self.root,1,1,'private','/stats task 284',1))
        self.assertIn('за 7 дней',stats.command(self.root,1,1,'private','/stats@GoshaBot 7',1))
        self.assertIn('за всё время',stats.command(self.root,1,1,'private','/статистика all',1))
        self.assertIn('выключены',stats.command(self.root,1,1,'private','/stats off',1))
        send=Mock(return_value={'message_id':9})
        stats.notify_owner(self.root,1,handle,'queue-284',send);send.assert_not_called()

    def test_notifications_go_only_to_owner_once_and_unknown_not_retried(self):
        for failed in (False,True):
            handle=stats.begin(self.root,'queue-'+str(failed),1)
            stats.finish(self.root,handle,'completed')
            stats.record_call(self.root,'queue-'+str(failed),1,'api','test',dict(input_tokens=4,output_tokens=2))
            send=Mock(side_effect=TimeoutError) if failed else Mock(return_value={'message_id':12})
            stats.notify_owner(self.root,1,handle,'queue-'+str(failed),send)
            stats.notify_owner(self.root,1,handle,'queue-'+str(failed),send)
            self.assertEqual(send.call_count,1);self.assertEqual(send.call_args.args[0],1)
            with stats.db(self.root) as con:row=con.execute('SELECT status FROM notifications WHERE id=?',(handle[0],)).fetchone()
            self.assertEqual(row[0],'unknown' if failed else 'sent')

    def test_other_users_are_not_auto_reported_but_accounting_is_preserved(self):
        handle=stats.begin(self.root,'queue-90',777)
        stats.record_call(self.root,'queue-90',777,'api','test',dict(input_tokens=40,output_tokens=2))
        stats.finish(self.root,handle,'completed')
        send=Mock()
        with patch.object(stats,'task_report',side_effect=AssertionError('Foreign report read')):
            stats.notify_owner(self.root,1,handle,'queue-90',send)
        send.assert_not_called()
        with stats.db(self.root) as con:
            self.assertEqual(con.execute('SELECT count(*) FROM calls').fetchone()[0],1)
            self.assertEqual(con.execute('SELECT count(*) FROM notifications').fetchone()[0],0)
        self.assertIn('Вход: 40',stats.command(self.root,1,1,'private','/stats task 90',1))

    def test_live_database_guard_blocks_old_worker_insert_and_claim(self):
        own=stats.begin(self.root,'queue-91',1)
        foreign=stats.begin(self.root,'queue-92',777)
        unknown=stats.begin(self.root,'queue-93',777)
        with stats.db(self.root) as con:
            for h,j,status in [(foreign,'queue-92','ready'),(unknown,'queue-93','unknown')]:
                con.execute('INSERT INTO notifications VALUES (?,?,NULL,?)',(h[0],status,j))
        self.assertEqual(stats.configure_owner_notifications(self.root,1),1)
        self.assertEqual(stats.configure_owner_notifications(self.root,1),0)
        with stats.db(self.root) as con:
            # Emulate the old loaded code, which has no Python owner check.
            self.assertEqual(con.execute("INSERT OR IGNORE INTO notifications VALUES (?,'ready',NULL,?)",
                ('missing-handle','queue-92')).rowcount,0)
            self.assertEqual(con.execute("UPDATE notifications SET status='sending' WHERE id=?",
                (foreign[0],)).rowcount,0)
            self.assertEqual(con.execute("INSERT INTO notifications VALUES (?,'ready',NULL,?)",
                (own[0],'queue-92')).rowcount,0)
            self.assertEqual(con.execute("INSERT INTO notifications VALUES (?,'ready',NULL,?)",
                (own[0],'queue-91')).rowcount,1)
            states={r['id']:r['status'] for r in con.execute('SELECT * FROM notifications')}
            self.assertEqual(states[foreign[0]],'cancelled')
            self.assertEqual(states[unknown[0]],'unknown')

    def test_last_selects_owners_job_and_handle_cannot_report_another_job(self):
        own=stats.begin(self.root,'queue-94',1)
        stats.record_call(self.root,'queue-94',1,'api','test',dict(input_tokens=41,output_tokens=2))
        stats.finish(self.root,own,'completed')
        foreign=stats.begin(self.root,'queue-95',777)
        stats.record_call(self.root,'queue-95',777,'api','test',dict(input_tokens=99,output_tokens=2))
        stats.finish(self.root,foreign,'completed')
        self.assertIn('Вход: 41',stats.command(self.root,1,1,'private','/stats last',1))
        self.assertFalse(stats.prepare_notification(self.root,1,own,'queue-95'))

    def test_prepared_notification_survives_restart_and_is_sent_once(self):
        handle=stats.begin(self.root,'queue-81',1)
        stats.record_call(self.root,'queue-81',1,'api','test',dict(input_tokens=4,output_tokens=2))
        stats.finish(self.root,handle,'completed')
        self.assertTrue(stats.prepare_notification(self.root,1,handle,'queue-81'))
        self.assertTrue(stats.notification_inflight(self.root))
        stats.recover_interrupted(self.root)
        self.assertEqual(stats.pending_notifications(self.root),[(handle[0],'queue-81')])
        send=Mock(return_value={'message_id':81})
        stats.notify_owner(self.root,1,handle,'queue-81',send)
        stats.notify_owner(self.root,1,handle,'queue-81',send)
        self.assertEqual(send.call_count,1)
        self.assertFalse(stats.notification_inflight(self.root))

    def test_auto_report_has_top_three_but_explicit_task_lists_all_tools(self):
        handle=stats.begin(self.root,'queue-84',1)
        stats.record_call(self.root,'queue-84',1,'api','test',dict(input_tokens=400,output_tokens=40))
        stats.finish(self.root,handle,'completed')
        folder=self.root/'telegram-jobs/queue-84';folder.mkdir(parents=True)
        tools=[dict(tool='tool'+str(n),input_tokens=n,output_tokens=0) for n in range(1,5)]
        (folder/'observed-actions.json').write_text(json.dumps({'tools':tools}),encoding='utf-8')
        automatic=stats.task_report(self.root,'queue-84')
        self.assertIn('топ-3',automatic)
        self.assertNotIn('tool1 I/O',automatic)
        manual=stats.command(self.root,1,1,'private','/stats task 84',1)
        self.assertIn('tool1 I/O 1/0',manual)
        self.assertIn('tool4 I/O 4/0',manual)

    def test_interrupted_send_is_unknown_and_opt_out_cancels_ready(self):
        handles=[]
        for job in ['queue-82','queue-83']:
            handle=stats.begin(self.root,job,1)
            stats.record_call(self.root,job,1,'api','test',dict(input_tokens=4,output_tokens=2))
            stats.finish(self.root,handle,'completed')
            stats.prepare_notification(self.root,1,handle,job)
            handles.append(handle)
        with stats.db(self.root) as con:
            con.execute("UPDATE notifications SET status='sending' WHERE id=?",(handles[0][0],))
        stats.recover_interrupted(self.root)
        send=Mock()
        stats.notify_owner(self.root,1,handles[0],'queue-82',send)
        send.assert_not_called()
        stats.command(self.root,1,1,'private','/stats off',1)
        self.assertEqual(stats.pending_notifications(self.root),[])
        self.assertFalse(stats.notification_inflight(self.root))
        with stats.db(self.root) as con:
            states=[row[0] for row in con.execute('SELECT status FROM notifications ORDER BY job')]
        self.assertEqual(states,['unknown','cancelled'])

    def test_direct_command_explicitly_reports_zero_not_unknown(self):
        handle=stats.begin(self.root,'calendar-1',1,'calendar');stats.finish(self.root,handle,'completed')
        report=stats.task_report(self.root,'calendar-1')
        self.assertEqual(report,'Без обращения к модели: 0 токенов')

    def test_historical_durations_idempotent_and_no_prompt_copied(self):
        events=[{'kind':'task_start','job':'queue-1','user':'1','time':'2026-12-06T10:00:00','request':'PRIVATE_KEY'},
                {'kind':'task_end','job':'queue-1','user':'1','time':'2026-12-06T10:02:00'}]
        (self.root/'telegram-events.jsonl').write_text('\n'.join(map(json.dumps,events)),encoding='utf-8')
        self.assertEqual(stats.import_durations(self.root),1);self.assertEqual(stats.import_durations(self.root),0)
        self.assertEqual('',stats.task_report(self.root,'queue-1'))
        with stats.db(self.root) as con:self.assertNotIn('PRIVATE_KEY',str(list(con.execute('SELECT * FROM runs'))))

    def test_session_backfill_uses_cumulative_delta_and_terminal_boundary(self):
        path=self.root/'session.jsonl'
        prompt=backfill.MARKER+str(self.root/'telegram-jobs/queue-1/output')+'. Не сохраняй туда промежуточные файлы.'
        def ev(kind,payload,stamp='2026-12-06T10:01:00Z'):return {'type':kind,'payload':payload,'timestamp':stamp}
        def usage(n):return {'type':'token_count','info':{'total_token_usage':{'input_tokens':n,'cached_input_tokens':n//2,'output_tokens':n//10}}}
        events=[ev('event_msg',usage(100)),ev('response_item',{'role':'user','content':[{'type':'input_text','text':prompt}]}),
                ev('event_msg',usage(140)),ev('event_msg',usage(140)),ev('event_msg',usage(160)),
                ev('event_msg',{'type':'task_complete'})]
        path.write_text('\n'.join(map(json.dumps,events)),encoding='utf-8')
        self.assertEqual(backfill.scan_session(path,self.root,{'queue-1':'1'}),1)
        self.assertEqual(backfill.scan_session(path,self.root,{'queue-1':'1'}),0)
        with stats.db(self.root) as con: row=con.execute('SELECT * FROM calls').fetchone()
        self.assertEqual(row['input_tokens'],60);self.assertEqual(row['total_tokens'],66)
        self.assertEqual(row['cached_tokens'],30)

    def test_live_resumed_session_uses_task_delta_not_225_million_thread_total(self):
        thread='01a18bf5-33fd-7882-84c0-85b6712f5c73'
        path=self.root/('rollout-'+thread+'.jsonl')
        def ev(kind,payload):return {'type':kind,'payload':payload}
        def tokens(i,o,c,r):return ev('event_msg',{'type':'token_count','info':{'total_token_usage':
            dict(input_tokens=i,output_tokens=o,cached_input_tokens=c,reasoning_output_tokens=r)}})
        initial=[ev('turn_context',{'model':'gpt-6.1-sol'}),tokens(224587554,532941,206131968,105154)]
        path.write_text('\n'.join(map(json.dumps,initial))+'\n',encoding='utf-8')
        prompt=sessions.MARKER+str(self.root/'telegram-jobs/queue-293/output')+'. Не сохраняй промежуточные файлы.'
        def invoke():
            events=[ev('response_item',{'role':'user','content':[{'type':'input_text','text':prompt}]}),
                    tokens(225322194,541894,206737152,106134),
                    tokens(225322194,541894,206737152,106134),ev('event_msg',{'type':'task_complete'})]
            with path.open('a',encoding='utf-8') as f:f.write('\n'.join(map(json.dumps,events))+'\n')
            return SimpleNamespace(stdout=json.dumps({'type':'thread.started','thread_id':thread})+'\n'+
                json.dumps({'type':'turn.completed','usage':{'input_tokens':225322194,'output_tokens':541894}}),returncode=0)
        with patch.object(sessions,'locate',return_value=path):
            stats.capture_codex(self.root,'queue-293',1,invoke,thread=thread)
        with stats.db(self.root) as con:row=con.execute('SELECT * FROM calls').fetchone()
        self.assertEqual((row['input_tokens'],row['output_tokens'],row['cached_tokens'],row['reasoning_tokens']),
                         (734640,8953,605184,980))
        self.assertEqual(row['source'],'session-delta-live');self.assertEqual(row['model'],'gpt-6.1-sol')

    def test_session_requires_exact_job_boundary_completion_and_monotonic_counters(self):
        path=self.root/'session.jsonl'
        def write(job,final,complete=True):
            prompt=sessions.MARKER+str(self.root/f'telegram-jobs/{job}/output')+'. Не сохраняй промежуточные файлы.'
            events=[{'type':'response_item','payload':{'role':'user','content':[{'type':'input_text','text':prompt}]}},
                    {'type':'event_msg','payload':{'type':'token_count','info':{'total_token_usage':final}}}]
            if complete:events.append({'type':'event_msg','payload':{'type':'task_complete'}})
            path.write_text('\n'.join(map(json.dumps,events)),encoding='utf-8')
        base=dict(input_tokens=100,output_tokens=10)
        for job,final,done in [('queue-2',dict(input_tokens=140,output_tokens=12),True),
                               ('queue-1',dict(input_tokens=40,output_tokens=12),True),
                               ('queue-1',dict(input_tokens=140,output_tokens=12),False)]:
            write(job,final,done)
            self.assertIsNone(sessions.extract(path,self.root,'queue-1',0,base))

    def test_new_session_starts_from_zero_and_missing_resume_baseline_is_unknown(self):
        thread='01a18bf5-33fd-7882-84c0-85b6712f5c73'
        path=self.root/('rollout-'+thread+'.jsonl')
        snapshot=sessions.prepare(None,self.root)
        prompt=sessions.MARKER+str(self.root/'telegram-jobs/queue-1/output')+'. Не сохраняй промежуточные файлы.'
        events=[{'type':'response_item','payload':{'role':'user','content':[{'type':'input_text','text':prompt}]}},
            {'type':'event_msg','payload':{'type':'token_count','info':{'total_token_usage':dict(input_tokens=140,output_tokens=12)}}},
            {'type':'event_msg','payload':{'type':'task_complete'}}]
        path.write_text('\n'.join(map(json.dumps,events)),encoding='utf-8')
        output=json.dumps({'type':'thread.started','thread_id':thread})
        self.assertEqual(sessions.measured(self.root,'queue-1',output,snapshot,self.root)[0]['input_tokens'],140)
        snapshot['thread']=thread;snapshot['path']=path
        self.assertIsNone(sessions.measured(self.root,'queue-1',output,snapshot,self.root))

    def test_short_report_hides_noise_and_only_shows_retries_above_one(self):
        for attempt in range(2):
            handle=stats.begin(self.root,'queue-1',1)
            stats.record_call(self.root,'queue-1',1,'codex','test',dict(input_tokens=100,output_tokens=20))
            stats.finish(self.root,handle,'completed')
            text=stats.task_report(self.root,'queue-1')
            for unwanted in ('Статистика','Всего','нет данных','Начало','суммарно','Последняя','completed','cli','мин','кэш','рассуждения'):
                self.assertNotIn(unwanted,text)
            self.assertEqual('Попыток выполнения' in text,attempt==1)

    def test_requested_cache_equation_and_no_reasoning_text_or_periods(self):
        stats.record_call(self.root,'queue-294',1,'codex','model',dict(input_tokens=1545864,
            cached_tokens=1521024,output_tokens=2054,reasoning_tokens=228))
        self.assertEqual(stats.task_report(self.root,'queue-294'),
            'Вход: 24.8k + кэш 1.521M = 1.546M txt\nВыход: 2.1k txt')
        stats.record_call(self.root,'queue-294',1,'api','other',dict(input_tokens=100,output_tokens=2))
        self.assertNotIn('+ кэш',stats.task_report(self.root,'queue-294'))

    def test_public_actions_ignore_internal_reasoning_and_only_show_short_safe_summary(self):
        path=self.root/'session.jsonl'
        prompt=sessions.MARKER+str(self.root/'telegram-jobs/queue-1/output')+'. Не сохраняй промежуточные файлы.'
        events=[{'type':'response_item','payload':{'role':'user','content':[{'type':'input_text','text':prompt}]}},
            {'type':'response_item','payload':{'type':'reasoning','summary':[{'text':'DO_NOT_DISCLOSE'}]}},
            {'type':'response_item','payload':{'type':'function_call','name':'functions.wait','arguments':'{"yield_time_ms":1000}'}},
            {'type':'response_item','payload':{'type':'function_call','name':'exec','arguments':'tools.image_gen__imagegen({prompt:"PRIVATE_PROMPT"})'}},
            {'type':'event_msg','payload':{'type':'task_complete'}}]
        path.write_text('\n'.join(map(json.dumps,events)),encoding='utf-8')
        actions=sessions.observable_actions(self.root,'queue-1','',{'path':path,'offset':0})
        self.assertEqual(actions['wait_calls'],1);self.assertEqual(actions['short_wait_calls'],1)
        self.assertNotIn('DO_NOT_DISCLOSE',str(actions));self.assertNotIn('PRIVATE_PROMPT',str(actions))
        folder=self.root/'telegram-jobs/queue-1';folder.mkdir(parents=True)
        (folder/'observed-actions.json').write_text(json.dumps({**actions,'ignored':'DO_NOT_DISCLOSE'}))
        summary=stats.action_summary(self.root,'queue-1')
        self.assertLess(len(summary),600);self.assertIn('генерация изображений',summary)
        self.assertNotIn('DO_NOT_DISCLOSE',summary)

    def test_repair_legacy_cumulative_call_is_audited_and_idempotent(self):
        path=self.root/'session.jsonl'
        prompt=backfill.MARKER+str(self.root/'telegram-jobs/queue-1/output')+'. Не сохраняй промежуточные файлы.'
        def ev(kind,payload):return dict(type=kind,payload=payload,timestamp='2026-12-06T10:01:00Z')
        def token(n):return ev('event_msg',{'type':'token_count','info':{'total_token_usage':dict(input_tokens=n,output_tokens=n//10,cached_input_tokens=n//2)}})
        events=[token(100),ev('response_item',{'role':'user','content':[{'type':'input_text','text':prompt}]}),token(160),ev('event_msg',{'type':'task_complete'})]
        path.write_text('\n'.join(map(json.dumps,events)),encoding='utf-8')
        stats.record_call(self.root,'queue-1',1,'codex','cli-default',dict(input_tokens=160,output_tokens=16),source='cli',created=stats.stamp('2026-12-06T10:01:00Z'))
        self.assertEqual(backfill.scan_session(path,self.root,{'queue-1':'1'},repair=True),1)
        self.assertEqual(backfill.scan_session(path,self.root,{'queue-1':'1'},repair=True),0)
        with stats.db(self.root) as con:
            row=con.execute('SELECT * FROM calls').fetchone()
            audit=con.execute('SELECT * FROM corrections').fetchall()
        self.assertEqual(row['input_tokens'],60);self.assertEqual(row['cached_tokens'],30)
        self.assertEqual(len(audit),1);self.assertEqual(json.loads(audit[0]['before_json'])['input_tokens'],160)

    def test_bridge_intercepts_stats_without_model_proactive_or_other_user_data(self):
        module=ast.parse(Path(__file__).with_name('telegram_bridge.py').read_text(encoding='utf-8-sig'))
        node=next(n for n in module.body if isinstance(n,ast.FunctionDef) and n.name=='process_update')
        send=Mock();proactive=Mock()
        env={'audit_incoming':Mock(),'authorized':lambda _:True,'usage_stats':stats,'ROOT':self.root,
             'state':{'owner':1},'send':send,'proactive':proactive}
        exec(compile(ast.Module(body=[node],type_ignores=[]),'<stats-route>','exec'),env)
        msg={'message':{'from':{'id':2},'chat':{'id':2,'type':'private'},'text':'/stats'}}
        env['process_update'](msg)
        self.assertIn('только владельцу',send.call_args.args[1]);proactive.observe.assert_not_called()
        self.assertFalse((self.root/'private').exists())

    def test_interrupted_runs_keep_unknown_duration(self):
        handle=stats.begin(self.root,'queue-9',1)
        stats.recover_interrupted(self.root)
        with stats.db(self.root) as con:r=con.execute('SELECT * FROM runs').fetchone()
        self.assertEqual(r['status'],'interrupted');self.assertIsNone(r['duration'])

    def test_helpers_import_only_paid_completed_events_with_unique_job_mapping(self):
        folder=self.root/'telegram-jobs/queue-1/gonka-agents';folder.mkdir(parents=True)
        (folder/'fingerprint.json').write_text('{}')
        events=[dict(status='completed',user='1',time='2026-12-06T10:00:00Z',fingerprint='fingerprint',model='deepseek',
                     elapsed_ms=1200,usage={'prompt_tokens':30,'completion_tokens':5,'private':'KEY'}),
                dict(status='cached',user='1',time='2026-12-06T10:00:01Z',fingerprint='fingerprint')]
        (self.root/'telegram-gonka-agents.jsonl').write_text('\n'.join(map(json.dumps,events)),encoding='utf-8')
        self.assertEqual(backfill.import_helpers(self.root,{'queue-1':'1'}),1)
        self.assertEqual(backfill.import_helpers(self.root,{'queue-1':'1'}),0)
        with stats.db(self.root) as con:r=con.execute('SELECT * FROM calls').fetchone()
        self.assertEqual(r['total_tokens'],35);self.assertEqual(r['duration'],1.2)


if __name__=='__main__':unittest.main()
