import json
from pathlib import Path
import tempfile
import unittest
import context_history as history
from task_queue import TaskQueue


class HistoryTests(unittest.TestCase):
    def test_normal_tasks_resume_main_but_retry_keeps_its_own_thread(self):
        main='11111111-1111-1111-1111-111111111111'
        retry='22222222-2222-2222-2222-222222222222'
        with tempfile.TemporaryDirectory() as root:
            history.remember_thread(root,1,'queue-1',retry)
            self.assertEqual(history.select_thread(root,1,'queue-2',main),main)
            self.assertEqual(history.select_thread(root,1,'queue-1',main),retry)
            self.assertEqual(history.select_thread(root,2,'queue-1',main),main)
            self.assertIsNone(history.select_thread(root,2,'queue-1',None))
            account={'thread':main}
            history.accept_thread(account,retry,retry)
            self.assertEqual(account['thread'],main)
            history.accept_thread(account,main,main)
            self.assertEqual(account['thread'],main)
            first={}
            history.accept_thread(first,None,main)
            self.assertEqual(first['thread'],main)

    def test_restore_handoff_only_links_verified_own_job(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)
            queue=TaskQueue(root/'telegram-queue.sqlite3')
            ident,_=queue.enqueue(1,[1,'OWN_REQUEST',None,False])
            job='queue-'+str(ident)
            self.assertEqual(history.handoff_note(root,2,job),'')
            self.assertEqual(history.handoff_note(root,1,'../other'),'')
            note=history.handoff_note(root,1,job)
            self.assertIn(str((root/'telegram-jobs'/job/'answer.txt').resolve()),note)
            self.assertNotIn('OWN_REQUEST',note)
            saved=json.loads((root/'telegram-jobs'/job/'context-request.json').read_text(encoding='utf-8'))
            self.assertEqual(saved['messages'],['OWN_REQUEST'])

    def test_queue_delay_does_not_change_window_and_other_users_never_leak(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)
            queue=TaskQueue(root/'telegram-queue.sqlite3',clock=lambda:90000)
            old,_=queue.enqueue(1,[1,'Древнее '+('я'*5000),None,False],source_time=100)
            foreign,_=queue.enqueue(2,[2,'OTHER_USER_SECRET',None,False],source_time=2000)
            recent,_=queue.enqueue(3,[1,'Соседнее сообщение',None,False],source_time=2000)
            current,_=queue.enqueue(4,[1,'Продолжи',None,False],source_time=2100)
            packet=history.packet(root,1,'queue-'+str(current),'Продолжи')
            self.assertNotIn('OTHER_USER_SECRET',packet)
            self.assertIn('Соседнее сообщение',packet)
            info=json.loads((root/'telegram-jobs'/('queue-'+str(current))/'context-packet.json').read_text())
            self.assertEqual(info['reference_time'],2100)
            self.assertEqual(info['recent_originals'],1)
            self.assertEqual(info['summary_messages'],1)
            self.assertNotIn('Древнее '+('я'*5000),packet)

    def test_thread_index_preserves_all_distinct_sessions(self):
        with tempfile.TemporaryDirectory() as root:
            import sqlite3
            for name in ('1'*8+'-'+'1'*4+'-'+'1'*4+'-'+'1'*4+'-'+'1'*12,
                         '2'*8+'-'+'2'*4+'-'+'2'*4+'-'+'2'*4+'-'+'2'*12):
                history.remember_thread(root,1,'queue-1',name)
            from contextlib import closing
            with closing(sqlite3.connect(Path(root)/'private'/'context-sessions.sqlite3')) as db:
                self.assertEqual(db.execute('SELECT count(*) FROM sessions').fetchone()[0],2)
            self.assertIsNotNone(history.resume_for_job(root,1,'queue-1'))
            self.assertIsNone(history.resume_for_job(root,2,'queue-1'))
            self.assertIsNone(history.resume_for_job(root,1,'queue-2'))

    def test_batch_members_keep_individual_telegram_dates(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)
            queue=TaskQueue(root/'telegram-queue.sqlite3',clock=lambda:90000)
            prior,_=queue.enqueue(1,[1,'Первое '+('я'*1000),None,False],source_time=2000)
            current,_=queue.enqueue(3,[1,'Продолжи',None,False],source_time=3100)
            history.remember_message(root,1,prior,1,'Первое '+('я'*1000),1000)
            history.remember_message(root,1,prior,2,'Второе целиком',2000)
            history.remember_message(root,1,prior,2,'Не дублировать',2000)
            packet=history.packet(root,1,'queue-'+str(current),'Продолжи')
            self.assertIn('Второе целиком',packet)
            self.assertNotIn('Первое '+('я'*1000),packet)
            self.assertNotIn('Не дублировать',packet)
            info=json.loads((root/'telegram-jobs'/('queue-'+str(current))/'context-packet.json').read_text())
            self.assertEqual(info['recent_originals'],1)
            self.assertEqual(info['summary_messages'],1)


if __name__=='__main__':unittest.main()
