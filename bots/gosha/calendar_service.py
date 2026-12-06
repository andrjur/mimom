"""A separate persistent worker: calendar commands do not wait for model jobs."""
from pathlib import Path
import json
import threading
from task_queue import TaskQueue
from reliable_delivery import atomic_json
import calendar_bot
import usage_stats


class CalendarService:
    def __init__(self, root, send, deliver, handler=None, stats_callback=None):
        self.root = Path(root); self.send = send; self.deliver = deliver
        self.handler = handler or calendar_bot.handle
        self.stats_callback = stats_callback
        self.queue = TaskQueue(self.root / 'telegram-calendar-queue.sqlite3')
        self.wake = threading.Event()

    def enqueue(self, update_id, user, text):
        result = self.queue.enqueue(update_id, [user, text])
        self.wake.set()
        return result

    def run_once(self):
        row = self.queue.claim()
        if not row: return False
        identifier, (user, text) = row
        job = self.root / 'telegram-calendar-jobs' / ('calendar-' + str(identifier))
        out = job / 'output'; out.mkdir(parents=True, exist_ok=True)
        stats_handle = usage_stats.safe_begin(self.root, job.name, user, 'calendar')
        stats_status = 'completed'
        try:
            if not (job / 'ready.json').exists():
                try: reply = self.handler(self.root, user, text, job.name, out)
                except ValueError as exc: reply = str(exc)
                if reply is None: raise ValueError('Не распознана календарная команда.')
                (job / 'answer.txt').write_text(reply, encoding='utf-8')
                atomic_json(job / 'ready.json', {'voice_reply': False, 'scope_input': 'Календарная команда', 'engine': 'calendar-direct'})
            self.deliver(user, job)
            self.queue.finish(identifier)
        except Exception as exc:
            stats_status = 'retry'
            self.queue.retry(identifier, type(exc).__name__ + ': ' + str(exc)[:500])
            with self.queue.connect() as db:
                attempts = db.execute('SELECT attempts FROM tasks WHERE id=?', (identifier,)).fetchone()[0]
            if attempts == 1:
                try: self.send(user, 'Календарное действие пока не подтверждено. Задание сохранено, повторю автоматически. Не присылайте его заново, чтобы не создать отдельное событие.')
                except Exception: pass
        finally:
            usage_stats.safe_finish(self.root, stats_handle, stats_status)
            if self.stats_callback and stats_status == 'completed':
                try: self.stats_callback(stats_handle, job.name)
                except Exception: pass
        return True

    def start(self):
        self.queue.recover_retryable()
        def worker():
            while True:
                if not self.run_once():
                    self.wake.wait(1); self.wake.clear()
        threading.Thread(target=worker, name='calendar-direct-worker', daemon=True).start()
