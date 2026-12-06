"""Persistent personal reminders and owner-only incoming-message notifications."""
from contextlib import contextmanager
import datetime as dt
import json
import re
import sqlite3
import threading
import time

MSK = dt.timezone(dt.timedelta(hours=3))


class Proactive:
    def __init__(self, path):
        self.path = str(path)
        with self.db() as db:
            db.execute('CREATE TABLE IF NOT EXISTS rules(id INTEGER PRIMARY KEY, recipient INTEGER NOT NULL, kind TEXT NOT NULL, config TEXT NOT NULL, next_run REAL, enabled INTEGER NOT NULL DEFAULT 1)')
            if 'source_update' not in [row['name'] for row in db.execute('PRAGMA table_info(rules)')]:
                db.execute('ALTER TABLE rules ADD COLUMN source_update INTEGER')
            db.execute('CREATE UNIQUE INDEX IF NOT EXISTS rule_source_update ON rules(source_update)')
            db.execute('CREATE TABLE IF NOT EXISTS deliveries(id INTEGER PRIMARY KEY, rule_id INTEGER NOT NULL, event_key TEXT NOT NULL, recipient INTEGER NOT NULL, text TEXT NOT NULL, status TEXT NOT NULL DEFAULT \'pending\', created REAL NOT NULL, message_id INTEGER, error TEXT, UNIQUE(rule_id,event_key))')

    @contextmanager
    def db(self):
        db = sqlite3.connect(self.path, timeout=30)
        db.row_factory = sqlite3.Row
        try:
            with db: yield db
        finally: db.close()

    @staticmethod
    def next_daily(clock, now):
        if not re.fullmatch(r'(?:[01]\d|2[0-3]):[0-5]\d', clock):
            raise ValueError('Укажите время ЧЧ:ММ, например 09:00. Время московское.')
        hour, minute = map(int, clock.split(':'))
        target = dt.datetime.fromtimestamp(now, MSK).replace(hour=hour, minute=minute, second=0, microsecond=0)
        if target.timestamp() <= now: target += dt.timedelta(days=1)
        return target.timestamp()

    def add(self, recipient, kind, config, next_run=None, source_update=None):
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            if source_update is not None:
                previous = db.execute('SELECT id FROM rules WHERE source_update=?', (source_update,)).fetchone()
                if previous: return previous['id']
            if db.execute('SELECT count(*) FROM rules WHERE recipient=?', (recipient,)).fetchone()[0] >= 100:
                raise ValueError('Лимит 100 правил. Удалите ненужные через /proactive remove НОМЕР.')
            cursor = db.execute('INSERT INTO rules(recipient,kind,config,next_run,source_update) VALUES (?,?,?,?,?)',
                                (recipient, kind, json.dumps(config, ensure_ascii=False), next_run, source_update))
            return cursor.lastrowid

    def command(self, chat, text, owner, now=None, update_id=None):
        now = time.time() if now is None else now
        command, _, tail = text.partition(' ')
        command = command.split('@')[0].lower()
        if command not in ('/schedule', '/remind', '/watch', '/proactive'): return None
        tail = tail.strip()
        if command == '/proactive' and not tail:
            with self.db() as db:
                rules = db.execute('SELECT * FROM rules WHERE recipient=? ORDER BY id', (chat,)).fetchall()
                recent = db.execute('SELECT id,status FROM deliveries WHERE recipient=? ORDER BY id DESC LIMIT 5', (chat,)).fetchall()
            lines = ['Инициативные сообщения. Время: Москва.',
                     '/schedule daily 09:00 Текст сообщения',
                     '/schedule once 2026-11-07 18:30 Текст сообщения',
                     '/remind 10 Текст через 10 минут',
                     '/watch others или /watch @username [слово]',
                     '/proactive off НОМЕР, on НОМЕР, remove НОМЕР',
                     'Правила:']
            for rule in rules:
                config = json.loads(rule['config'])
                label = ('включено' if rule['enabled'] else 'пауза')
                date = dt.datetime.fromtimestamp(rule['next_run'], MSK).strftime('%d.%m %H:%M') if rule['next_run'] else ''
                summary = (config.get('text', '') if rule['kind'] != 'watch' else config['sender'] + ('; слово: ' + config['keyword'] if config.get('keyword') else ''))
                lines.append('#' + str(rule['id']) + ' ' + rule['kind'] + ' ' + label + ' ' + date + ': ' + summary[:160])
            if not rules: lines.append('Пока нет.')
            if recent: lines.append('Последние отправки: ' + ', '.join('#' + str(r['id']) + ' ' + r['status'] for r in recent))
            return '\n'.join(lines)
        if command == '/proactive':
            action, _, identifier = tail.partition(' ')
            if action not in ('on', 'off', 'remove') or not identifier.strip().isdigit():
                raise ValueError('Пример: /proactive off 1. Список: /proactive')
            with self.db() as db:
                db.execute('BEGIN IMMEDIATE')
                rule = db.execute('SELECT * FROM rules WHERE id=? AND recipient=?', (int(identifier), chat)).fetchone()
                if not rule: raise ValueError('Ваше правило не найдено.')
                if action == 'remove':
                    db.execute('DELETE FROM rules WHERE id=?', (rule['id'],))
                    db.execute("UPDATE deliveries SET status='cancelled' WHERE rule_id=? AND status='pending'", (rule['id'],))
                else: db.execute('UPDATE rules SET enabled=? WHERE id=?', (int(action == 'on'), rule['id']))
            return 'Правило #' + str(rule['id']) + ': ' + {'on': 'включено', 'off': 'приостановлено', 'remove': 'удалено'}[action] + '.'
        if command == '/watch':
            if chat != owner: raise ValueError('Уведомления о других отправителях настраивает только владелец.')
            sender, _, keyword = tail.partition(' ')
            if not re.fullmatch(r'(?:others|@[A-Za-z0-9_]{5,32}|[1-9]\d*)', sender, re.I):
                raise ValueError('Пример: /watch others или /watch @natalia_abeliar заявка')
            rule_id = self.add(chat, 'watch', {'sender': sender.lower(), 'keyword': keyword.strip()[:200]}, source_update=update_id)
            return 'Правило #' + str(rule_id) + ' включено. Сообщу, когда этот отправитель напишет Гоше. Текст его сообщения не пересылаю.'
        if command == '/remind':
            minutes, _, body = tail.partition(' ')
            if not minutes.isdigit() or not 1 <= int(minutes) <= 525600:
                raise ValueError('Пример: /remind 10 Проверить ответ. Срок от 1 минуты до года.')
            kind, when, config = 'once', now + int(minutes) * 60, {'text': body.strip()}
        else:
            if tail.startswith('daily '):
                clock, _, body = tail[6:].partition(' ')
                kind, when, config = 'daily', self.next_daily(clock, now), {'clock': clock, 'text': body.strip()}
            elif tail.startswith('once '):
                match = re.fullmatch(r'once (\d{4}-\d\d-\d\d \d\d:\d\d)\s+(.+)', tail, re.S)
                if not match: raise ValueError('Пример: /schedule once 2026-11-07 18:30 Проверить материал')
                try: when = dt.datetime.strptime(match[1], '%Y-%m-%d %H:%M').replace(tzinfo=MSK).timestamp()
                except ValueError: raise ValueError('Неверная дата или время.')
                if when <= now: raise ValueError('Укажите будущее время по Москве.')
                kind, config = 'once', {'text': match[2].strip()}
            else: raise ValueError('Пример: /schedule daily 09:00 Доброе утро. Все команды: /proactive')
        if not 1 <= len(config['text']) <= 3000: raise ValueError('Текст сообщения должен содержать от 1 до 3000 символов.')
        rule_id = self.add(chat, kind, config, when, source_update=update_id)
        return 'Правило #' + str(rule_id) + ' сохранено. Следующее сообщение: ' + dt.datetime.fromtimestamp(when, MSK).strftime('%d.%m.%Y %H:%M МСК') + '.'

    def observe(self, update, owner):
        message = update.get('message') or {}
        sender, chat = message.get('from') or {}, message.get('chat') or {}
        uid = sender.get('id')
        if chat.get('type') != 'private' or not uid or uid == owner or sender.get('is_bot'): return
        if update.get('update_id') is None: return
        username = str(sender.get('username') or '').lower()
        body = str(message.get('text') or message.get('caption') or '').casefold()
        name = ' '.join(str(sender.get(k) or '') for k in ('first_name', 'last_name')).strip()[:200] or 'Без имени'
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            for rule in db.execute("SELECT * FROM rules WHERE kind='watch' AND enabled=1 AND recipient=?", (owner,)).fetchall():
                cfg = json.loads(rule['config'])
                if cfg['sender'] not in ('others', str(uid), '@' + username): continue
                if cfg.get('keyword') and cfg['keyword'].casefold() not in body: continue
                stamp = dt.datetime.fromtimestamp(message.get('date') or time.time(), MSK).strftime('%d.%m %H:%M')
                text = 'Гоше написал другой человек: ' + name + (' (@' + username + ')' if username else '') + '.\nВремя: ' + stamp + ' МСК.\nTelegram ID: ' + str(uid) + '.\nТекст сообщения не пересылается.'
                db.execute('INSERT OR IGNORE INTO deliveries(rule_id,event_key,recipient,text,created) VALUES (?,?,?,?,?)',
                           (rule['id'], 'update:' + str(update['update_id']), owner, text, time.time()))

    def due(self, now=None):
        now = time.time() if now is None else now
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            for rule in db.execute('SELECT * FROM rules WHERE enabled=1 AND next_run<=?', (now,)).fetchall():
                config = json.loads(rule['config'])
                text = config['text']
                if rule['kind'] == 'media_plan':
                    from media_plan import daily_text
                    text = daily_text(dt.datetime.fromtimestamp(now, MSK))
                db.execute('INSERT OR IGNORE INTO deliveries(rule_id,event_key,recipient,text,created) VALUES (?,?,?,?,?)',
                           (rule['id'], 'time:' + str(rule['next_run']), rule['recipient'], text, now))
                if rule['kind'] == 'prompt_lesson':
                    from prompt_lessons import next_run
                    following = next_run(config, now)
                else:
                    following = self.next_daily(config['clock'], now) if rule['kind'] in ('daily','media_plan') else None
                db.execute('UPDATE rules SET next_run=? WHERE id=?', (following, rule['id']))

    def recover(self):
        with self.db() as db:
            db.execute("UPDATE deliveries SET status='unconfirmed',error='ProcessInterrupted' WHERE status='sending'")

    def claim(self):
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute("SELECT d.* FROM deliveries d JOIN rules r ON d.rule_id=r.id WHERE d.status='pending' AND r.enabled=1 ORDER BY d.id LIMIT 1").fetchone()
            if row: db.execute("UPDATE deliveries SET status='sending' WHERE id=?", (row['id'],))
            return dict(row) if row else None

    def finish(self, identifier, status, message_id=None, error=None):
        with self.db() as db:
            db.execute('UPDATE deliveries SET status=?,message_id=?,error=? WHERE id=?', (status, message_id, error, identifier))

    def start(self, api, authorized, record, log_error, lesson_dispatch=None):
        def worker():
            self.recover()
            while True:
                try:
                    self.due()
                    item = self.claim()
                    if not item:
                        time.sleep(2)
                        continue
                    if not authorized(item['recipient']):
                        self.finish(item['id'], 'cancelled', error='AccessRevoked')
                        continue
                    try:
                        with self.db() as db:
                            rule = db.execute('SELECT kind,config FROM rules WHERE id=?', (item['rule_id'],)).fetchone()
                        if rule and rule['kind'] == 'prompt_lesson':
                            if lesson_dispatch is None:
                                raise RuntimeError('Prompt lesson dispatcher unavailable')
                            queue_id, queue_status = lesson_dispatch(item, json.loads(rule['config']))
                            self.finish(item['id'], 'queued')
                            record('prompt_lesson_queued', user=str(item['recipient']),
                                   delivery_id=item['id'], queue_id=queue_id, status=queue_status)
                            continue
                        if rule and rule['kind'] == 'media_plan':
                            from media_plan import collect_sessions, export_inbox
                            try:
                                collect_sessions()
                                export_inbox()
                            except Exception:
                                log_error('media inbox refresh unavailable')
                        result = api('sendMessage', {'chat_id': item['recipient'], 'text': item['text']})
                        self.finish(item['id'], 'sent', message_id=result.get('message_id'))
                        record('proactive_sent', user=str(item['recipient']), rule_id=item['rule_id'], delivery_id=item['id'], status='Telegram принял')
                    except Exception as exc:
                        code = getattr(getattr(exc, 'response', None), 'status_code', None)
                        self.finish(item['id'], 'rejected' if code and 400 <= code < 500 else 'unconfirmed', error=type(exc).__name__)
                        record('proactive_failed', user=str(item['recipient']), delivery_id=item['id'], status='Нет подтверждения', error=type(exc).__name__)
                except Exception as exc:
                    log_error('proactive worker: ' + type(exc).__name__)
                    time.sleep(5)
        threading.Thread(target=worker, name='proactive-messages', daemon=True).start()
