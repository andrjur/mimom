"""Persistent CRM queue, independent of model execution and quotas."""
import threading
import hashlib
import json
import time
from pathlib import Path
from task_queue import TaskQueue
from reliable_delivery import atomic_json
import crm_bot
import usage_stats


class CrmService:
    def __init__(self, root, send, deliver, handler=None, transport=None, stats_callback=None):
        self.root=Path(root); self.send=send; self.deliver=deliver
        self.handler=handler or crm_bot.handle
        self.stats_callback=stats_callback
        self.queue=TaskQueue(self.root/'telegram-crm-queue.sqlite3')
        self.wake=threading.Event()
        self.transport=transport
        self.last_health=0

    def poll_outbox(self):
        if not self.transport:return
        rows=crm_bot.request(self.root,'954230772','transport-pending')['rows']
        if time.time()-self.last_health>300:
            crm_bot.request(self.root,'954230772','transport-health')
            self.last_health=time.time()
        folder=self.root/'private/crm-deliveries';folder.mkdir(parents=True,exist_ok=True)
        for row in rows:
            path=folder/(hashlib.sha256(row['message_key'].encode()).hexdigest()+'.json')
            state=json.loads(path.read_text(encoding='utf-8')) if path.exists() else {}
            if state.get('status') not in ('sent','sending','unknown'):
                state={'status':'sending','message_key':row['message_key']}
                atomic_json(path,state)
                try:
                    reply=self.transport(int(row['external_id']),row['text'])
                    state.update(status='sent',provider_id=str(reply['message_id']))
                except Exception:
                    # An interrupted Telegram request may already have delivered.
                    # Do not turn uncertainty into an automatic duplicate.
                    state['status']='unknown'
                atomic_json(path,state)
            crm_bot.request(self.root,'954230772','transport-ack',{'message_key':row['message_key'],
                'status':'sent' if state['status']=='sent' else 'unknown','provider_id':state.get('provider_id','')})

    def enqueue(self, update_id, user, text):
        result=self.queue.enqueue(update_id,[user,text]); self.wake.set(); return result

    def run_once(self):
        row=self.queue.claim()
        if not row: return False
        identifier,(user,text)=row
        job=self.root/'telegram-crm-jobs'/('crm-'+str(identifier))
        out=job/'output'; out.mkdir(parents=True,exist_ok=True)
        stats_handle=usage_stats.safe_begin(self.root,job.name,user,'crm')
        stats_status='completed'
        try:
            if not (job/'ready.json').exists():
                try: reply=self.handler(self.root,user,text,job.name,out)
                except ValueError as exc: reply=str(exc)
                (job/'answer.txt').write_text(reply,encoding='utf-8')
                atomic_json(job/'ready.json',{'voice_reply':False,'scope_input':'CRM','engine':'crm-direct'})
            self.deliver(user,job)
            self.queue.finish(identifier)
        except Exception as exc:
            stats_status='retry'
            self.queue.retry(identifier,type(exc).__name__)
            with self.queue.connect() as db:
                attempts=db.execute('SELECT attempts FROM tasks WHERE id=?',(identifier,)).fetchone()[0]
            if attempts==1:
                try:self.send(user,'CRM временно недоступна. Команда сохранена, повторю автоматически.')
                except Exception:pass
        finally:
            usage_stats.safe_finish(self.root,stats_handle,stats_status)
            if self.stats_callback and stats_status=='completed':
                try:self.stats_callback(stats_handle,job.name)
                except Exception:pass
        return True

    def start(self):
        self.queue.recover_retryable()
        def worker():
            while True:
                if not self.run_once(): self.wake.wait(1); self.wake.clear()
        threading.Thread(target=worker,name='crm-direct-worker',daemon=True).start()
        if self.transport:
            def outbox_worker():
                while True:
                    try:
                        self.poll_outbox()
                        atomic_json(self.root/'private/crm-transport-health.json',{'last_ok':time.time(),'error':None})
                    except Exception as exc:
                        atomic_json(self.root/'private/crm-transport-health.json',{'error':type(exc).__name__,'at':time.time()})
                    time.sleep(15)
            threading.Thread(target=outbox_worker,name='crm-reserve-transport',daemon=True).start()
            def backup_worker():
                import datetime
                while True:
                    day=datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%d')
                    try:
                        if not (self.root/'private/crm-backups'/(day+'.json')).exists():
                            from crm_backup import backup
                            backup()
                    except Exception as exc:
                        atomic_json(self.root/'private/crm-backup-health.json',{'error':type(exc).__name__,'at':time.time()})
                    time.sleep(3600)
            threading.Thread(target=backup_worker,name='crm-private-backup',daemon=True).start()
