"""Durable jobs with delayed retries and explicit publication recovery boundaries."""
import json
import sqlite3
import time
from contextlib import contextmanager


class TaskQueue:
    def __init__(self, path, batch_window=0, clock=None, config_path=None):
        self.path = str(path)
        self.batch_window = batch_window
        self.clock = clock or time.time
        self.config_path = config_path
        with self.connect() as db:
            db.execute('CREATE TABLE IF NOT EXISTS tasks (id INTEGER PRIMARY KEY, update_id INTEGER UNIQUE, payload TEXT NOT NULL, status TEXT NOT NULL, created REAL NOT NULL)')
            columns = {row[1] for row in db.execute('PRAGMA table_info(tasks)')}
            for name, definition in (('ready_at', 'REAL NOT NULL DEFAULT 0'),
                                     ('last_event', 'REAL'), ('batch_open', 'INTEGER NOT NULL DEFAULT 0'),
                                     ('attempts', 'INTEGER NOT NULL DEFAULT 0'), ('last_error', 'TEXT')):
                if name not in columns:
                    db.execute('ALTER TABLE tasks ADD COLUMN ' + name + ' ' + definition)
            db.execute('CREATE TABLE IF NOT EXISTS task_updates(update_id INTEGER PRIMARY KEY, task_id INTEGER NOT NULL)')
            # Internal jobs have no Telegram update. NULL INTEGER PRIMARY KEY would
            # allocate a real-looking future update ID and suppress incoming messages.
            db.execute('DELETE FROM task_updates WHERE task_id IN (SELECT id FROM tasks WHERE update_id IS NULL)')
            db.execute('INSERT OR IGNORE INTO task_updates SELECT update_id,id FROM tasks WHERE update_id IS NOT NULL')
            # Also protect a still-running worker loaded before this fix.
            db.execute('CREATE TRIGGER IF NOT EXISTS task_updates_no_internal BEFORE INSERT ON task_updates '
                       'WHEN EXISTS (SELECT 1 FROM tasks WHERE id=NEW.task_id AND update_id IS NULL) '
                       'BEGIN SELECT RAISE(IGNORE); END')
            db.execute('CREATE TABLE IF NOT EXISTS primary_followups(parent_id INTEGER PRIMARY KEY,task_id INTEGER UNIQUE NOT NULL,due REAL NOT NULL,reset_known INTEGER NOT NULL)')

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=30)
        try:
            with db:
                yield db
        finally:
            db.close()

    @staticmethod
    def batchable(payload):
        # Commands, publication approvals and dedicated media transformations
        # retain their own execution and authorization boundaries.
        return (len(payload) >= 4 and not str(payload[1]).lstrip().startswith('/')
                and not any(payload[index] for index in (4, 5, 7, 8, 9) if len(payload) > index))

    def window(self):
        if self.config_path:
            try:
                from pathlib import Path
                seconds = json.loads(Path(self.config_path).read_text(encoding='utf-8-sig'))['quiet_seconds']
                if isinstance(seconds, (int, float)) and not isinstance(seconds, bool) and 0 <= seconds <= 600:
                    return float(seconds)
            except (OSError, ValueError, KeyError, TypeError):
                pass
        return self.batch_window

    def enqueue(self, update_id, payload, source_time=None):
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            previous_update = db.execute('SELECT t.id,t.status FROM task_updates u JOIN tasks t ON t.id=u.task_id WHERE u.update_id=?', (update_id,)).fetchone()
            if previous_update:
                return previous_update
            now = self.clock()
            window = self.window()
            event_time = now if source_time is None else float(source_time)
            # A confirmation nonce is single-use even if the process stopped
            # between inserting a task and consuming the profile confirmation.
            approval = payload[4] if len(payload) > 4 else None
            if approval:
                for task_id, stored, status in db.execute('SELECT id,payload,status FROM tasks'):
                    previous = json.loads(stored)
                    previous_approval = previous[4] if len(previous) > 4 else None
                    if previous_approval and previous_approval.get('nonce') == approval.get('nonce'):
                        if update_id is not None:
                            db.execute('INSERT INTO task_updates VALUES (?,?)', (update_id, task_id))
                        return task_id, status
            eligible = update_id is not None and window > 0 and self.batchable(payload)
            latest = None
            if window > 0:
                for row in db.execute('SELECT id,payload,status,last_event,batch_open FROM tasks ORDER BY id DESC'):
                    if json.loads(row[1])[0] == payload[0]:
                        latest = row
                        break
            if (eligible and latest and latest[2] == 'pending' and latest[4]
                    and latest[3] is not None and 0 <= event_time - latest[3] <= window):
                combined = json.loads(latest[1])
                members = combined[10] if len(combined) > 10 and combined[10] else [combined[:10]]
                members.append(list(payload))
                combined = (combined[:10] + [None] * 10)[:10] + [members]
                combined[3] = any(item[3] for item in members)
                db.execute('UPDATE tasks SET payload=?,ready_at=?,last_event=? WHERE id=?',
                           (json.dumps(combined, ensure_ascii=False), now + window, event_time, latest[0]))
                db.execute('INSERT INTO task_updates VALUES (?,?)', (update_id, latest[0]))
                return latest[0], 'pending'
            if latest and latest[2] == 'pending' and latest[4]:
                # A new burst or a command seals the previous group.
                db.execute('UPDATE tasks SET batch_open=0,ready_at=? WHERE id=?', (now, latest[0]))
            cursor = db.execute("INSERT INTO tasks(update_id,payload,status,created,ready_at,last_event,batch_open) VALUES (?,?,'pending',?,?,?,?)",
                                (update_id, json.dumps(payload, ensure_ascii=False), now,
                                 now + window if eligible else now, event_time, int(eligible)))
            if update_id is not None:
                db.execute('INSERT INTO task_updates VALUES (?,?)', (update_id, cursor.lastrowid))
            return cursor.lastrowid, 'pending'

    def claim(self):
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute("SELECT id,payload,ready_at FROM tasks WHERE status='pending' ORDER BY id LIMIT 1").fetchone()
            # A delayed failed task must not block newly received work.
            if row and row[2] > self.clock():
                row = db.execute("SELECT id,payload,ready_at FROM tasks WHERE status='pending' AND ready_at<=? ORDER BY id LIMIT 1", (self.clock(),)).fetchone()
            if row and row[2] > self.clock():
                return None
            if row:
                db.execute("UPDATE tasks SET status='running',attempts=attempts+1,batch_open=0 WHERE id=?", (row[0],))
                return row[0], json.loads(row[1])

    def finish(self, task_id, status='done'):
        with self.connect() as db:
            db.execute('UPDATE tasks SET status=? WHERE id=?', (status, task_id))

    def recover(self):
        with self.connect() as db:
            rows = db.execute("SELECT id,payload FROM tasks WHERE status='running'").fetchall()
            db.execute("UPDATE tasks SET status='interrupted' WHERE status='running'")
            return [(task_id, json.loads(payload)) for task_id, payload in rows]

    def count(self):
        with self.connect() as db:
            return db.execute("SELECT count(*) FROM tasks WHERE status IN ('pending','running')").fetchone()[0]

    def retry(self, task_id, error):
        with self.connect() as db:
            attempts = db.execute('SELECT attempts FROM tasks WHERE id=?', (task_id,)).fetchone()[0]
            delay = (30, 120, 300, 900, 1800, 3600)[min(max(attempts - 1, 0), 5)]
            db.execute("UPDATE tasks SET status='pending',ready_at=?,batch_open=0,last_error=? WHERE id=?",
                       (self.clock() + delay, str(error)[:2000], task_id))
            return delay

    def recover_retryable(self):
        recovered = self.recover()
        for task_id, payload in recovered:
            approval = payload[4] if len(payload) > 4 else None
            with self.connect() as db:
                db.execute('UPDATE tasks SET status=?,ready_at=?,batch_open=0 WHERE id=?',
                           ('needs_review' if approval else 'pending', self.clock(), task_id))
        return recovered

    def primary_followup(self, task_id):
        with self.connect() as db:
            return db.execute('SELECT parent_id FROM primary_followups WHERE task_id=?', (task_id,)).fetchone()

    def schedule_primary(self, parent_id, due, reset_known):
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            previous = db.execute('SELECT task_id,due,reset_known FROM primary_followups WHERE parent_id=?', (parent_id,)).fetchone()
            if previous: return previous
            row = db.execute('SELECT payload FROM tasks WHERE id=?', (parent_id,)).fetchone()
            if not row: raise ValueError('Original task missing')
            payload = json.loads(row[0])
            if len(payload) > 4 and payload[4]: raise ValueError('Publication cannot be replayed through text fallback')
            cursor = db.execute("INSERT INTO tasks(update_id,payload,status,created,ready_at,batch_open) VALUES (NULL,?,'pending',?,?,0)",
                                (row[0], self.clock(), due))
            db.execute('INSERT INTO primary_followups VALUES (?,?,?,?)', (parent_id, cursor.lastrowid, due, int(reset_known)))
            return cursor.lastrowid, due, int(reset_known)

    def defer_primary(self, task_id, due, known):
        with self.connect() as db:
            db.execute("UPDATE tasks SET status='pending',ready_at=?,batch_open=0,last_error='Waiting for primary quota' WHERE id=?", (due, task_id))
            db.execute('UPDATE primary_followups SET due=?,reset_known=? WHERE task_id=?', (due, int(known), task_id))
