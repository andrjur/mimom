import json,sqlite3,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
import telegram_progress as progress

class ProgressTest(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name)
        (self.root/'telegram-state.json').write_text(json.dumps({'owner':954230772}),encoding='utf-8')
        db=sqlite3.connect(self.root/'telegram-queue.sqlite3')
        db.execute('CREATE TABLE tasks(id INTEGER PRIMARY KEY,payload TEXT)')
        db.executemany('INSERT INTO tasks VALUES (?,?)',[(1,json.dumps([954230772,'TEST'])),(2,json.dumps([111,'TEST']))]);db.commit();db.close()
        (self.root/'telegram-jobs/queue-1').mkdir(parents=True)
        self.audit=patch.object(progress,'audit_api',side_effect=lambda method,data,fn:fn());self.audit.start()
    def tearDown(self):self.audit.stop();self.temp.cleanup()
    def test_sent_step_not_repeated(self):
        calls=[]
        def invoke():calls.append(1);return {'message_id':99}
        a=progress.send(1,'ready','TEST',invoke,root=self.root)
        b=progress.send(1,'ready','TEST',invoke,root=self.root)
        self.assertEqual(a['status'],'sent');self.assertEqual(b['status'],'already_sent');self.assertEqual(len(calls),1)
    def test_other_user_rejected(self):
        with self.assertRaises(ValueError):progress.send(2,'ready','TEST',lambda:self.fail('Unexpected send'),root=self.root)
    def test_unknown_not_retried(self):
        calls=[]
        def invoke():calls.append(1);raise TimeoutError()
        with self.assertRaises(RuntimeError):progress.send(1,'uncertain','TEST',invoke,root=self.root)
        with self.assertRaises(RuntimeError):progress.send(1,'uncertain','TEST',invoke,root=self.root)
        self.assertEqual(len(calls),1)

if __name__=='__main__':unittest.main()
