"""Private numerical telemetry. Owner-only commands; no prompts, keys or raw logs."""
from contextlib import contextmanager
import datetime as dt
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import threading
import time
import uuid
import codex_usage_session
import compact_io

ROOT = Path(__file__).resolve().parent
MSK = dt.timezone(dt.timedelta(hours=3))
LOCAL = threading.local()
FIELDS = ('input_tokens', 'output_tokens', 'cached_tokens', 'reasoning_tokens', 'total_tokens')
COMMANDS = ('/stats', '/statistics', '/статистика')


@contextmanager
def db(root=ROOT):
    folder = Path(root) / 'private'
    folder.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(folder / 'usage-stats.sqlite3', timeout=20)
    connection.row_factory = sqlite3.Row
    try:
        with connection:
            connection.execute('CREATE TABLE IF NOT EXISTS runs(id TEXT PRIMARY KEY,job TEXT NOT NULL,user TEXT NOT NULL,kind TEXT NOT NULL,started REAL NOT NULL,ended REAL,duration REAL,status TEXT NOT NULL,source TEXT NOT NULL)')
            connection.execute('CREATE INDEX IF NOT EXISTS runs_job ON runs(job)')
            connection.execute('CREATE TABLE IF NOT EXISTS calls(id TEXT PRIMARY KEY,run_id TEXT,job TEXT NOT NULL,user TEXT NOT NULL,provider TEXT NOT NULL,model TEXT NOT NULL,created REAL NOT NULL,duration REAL,status TEXT NOT NULL,input_tokens INTEGER,output_tokens INTEGER,cached_tokens INTEGER,reasoning_tokens INTEGER,total_tokens INTEGER,source TEXT NOT NULL)')
            connection.execute('CREATE INDEX IF NOT EXISTS calls_job ON calls(job)')
            connection.execute('CREATE TABLE IF NOT EXISTS preferences(name TEXT PRIMARY KEY,value TEXT NOT NULL)')
            connection.execute('CREATE TABLE IF NOT EXISTS notifications(id TEXT PRIMARY KEY,status TEXT NOT NULL,message_id INTEGER)')
            if 'job' not in {row[1] for row in connection.execute('PRAGMA table_info(notifications)')}:
                connection.execute('ALTER TABLE notifications ADD COLUMN job TEXT')
            yield connection
    finally:
        connection.close()


def identifier(value):
    text = str(value)
    return text if re.fullmatch(r'[A-Za-z0-9._/-]{1,150}', text) else 'unknown'


def normalize(usage):
    if not isinstance(usage, dict): return {field: None for field in FIELDS}
    def number(*values):
        return next((v for v in values if isinstance(v, int) and not isinstance(v, bool) and v >= 0), None)
    def detail(key, name):
        value = usage.get(key)
        return value.get(name) if isinstance(value, dict) else None
    result = dict(
        input_tokens=number(usage.get('input_tokens'), usage.get('prompt_tokens')),
        output_tokens=number(usage.get('output_tokens'), usage.get('completion_tokens')),
        cached_tokens=number(usage.get('cached_tokens'), usage.get('cached_input_tokens'), detail('input_tokens_details', 'cached_tokens'), detail('prompt_tokens_details', 'cached_tokens')),
        reasoning_tokens=number(usage.get('reasoning_tokens'), usage.get('reasoning_output_tokens'), detail('output_tokens_details', 'reasoning_tokens'), detail('completion_tokens_details', 'reasoning_tokens')),
        total_tokens=number(usage.get('total_tokens')))
    if result['total_tokens'] is None and result['input_tokens'] is not None and result['output_tokens'] is not None:
        result['total_tokens'] = result['input_tokens'] + result['output_tokens']
    return result


def begin(root, job, user, kind='assistant'):
    run_id = uuid.uuid4().hex
    with db(root) as con:
        con.execute('INSERT INTO runs VALUES (?,?,?,?,?,?,?,?,?)',
                    (run_id, identifier(job), str(user), identifier(kind), time.time(), None, None, 'running', 'live'))
    LOCAL.run_id = run_id
    return run_id, time.monotonic()


def finish(root, handle, status):
    run_id, started = handle
    with db(root) as con:
        con.execute('UPDATE runs SET ended=?,duration=?,status=? WHERE id=?',
                    (time.time(), max(0, time.monotonic()-started), identifier(status), run_id))
    LOCAL.run_id = None


def record_call(root, job, user, provider, model, usage=None, duration=None, status='completed', source='api', call_id=None, created=None):
    values = normalize(usage)
    with db(root) as con:
        con.execute('INSERT OR IGNORE INTO calls VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
            (call_id or uuid.uuid4().hex, getattr(LOCAL, 'run_id', None), identifier(job), str(user),
             identifier(provider), identifier(model), time.time() if created is None else created,
             max(0, duration) if isinstance(duration, (int, float)) else None, identifier(status),
             *(values[name] for name in FIELDS), identifier(source)))


def safe_call(*args, **kwargs):
    # Accounting failure must never resubmit a paid request or lose its answer.
    try: record_call(*args, **kwargs)
    except Exception: pass


def capture_codex(root, job, user, invoke, thread=None):
    start = time.monotonic()
    attempt_id = uuid.uuid4().hex
    try: snapshot = codex_usage_session.prepare(thread)
    except Exception: snapshot = None
    def save(output, status):
        try: measured = codex_usage_session.measured(root, job, output, snapshot) if snapshot else None
        except Exception: measured = None
        usage, model = measured if measured else (None, 'unknown')
        # CLI terminal usage can be cumulative across exec resume. Without a
        # verified session boundary leave the task's usage unknown, never guess.
        safe_call(root, job, user, 'codex', model, usage,
                  time.monotonic()-start, status, 'session-delta-live')
        try:
            actions = codex_usage_session.observable_actions(root, job, output, snapshot) if snapshot else None
            if actions:
                path = Path(root)/'telegram-jobs'/job/'observed-actions.json'
                path.parent.mkdir(parents=True, exist_ok=True)
                try: previous = json.loads(path.read_text(encoding='utf-8')) if path.is_file() else {}
                except (OSError,ValueError): previous = {}
                for stage in actions.get('stages',[]): stage['attempt_id'] = attempt_id
                for tool in actions.get('tools',[]):tool['attempt_id']=attempt_id
                actions['stages'] = previous.get('stages',[]) + actions.get('stages',[])
                actions['tools'] = previous.get('tools',[]) + actions.get('tools',[])
                actions['input_images'] = bool(previous.get('input_images') or actions.get('input_images'))
                path.write_text(json.dumps(actions), encoding='utf-8')
        except Exception:
            pass
    try:
        result = invoke()
    except Exception as exc:
        save(getattr(exc, 'stdout', None), 'interrupted')
        raise
    save(result.stdout, 'completed' if result.returncode == 0 else 'failed')
    return result


def stamp(value):
    try:
        parsed = dt.datetime.fromisoformat(value.replace('Z', '+00:00'))
        return (parsed.replace(tzinfo=MSK) if parsed.tzinfo is None else parsed).timestamp()
    except (ValueError, TypeError, AttributeError): return None


def import_durations(root=ROOT):
    path = Path(root) / 'telegram-events.jsonl'
    if not path.is_file(): return 0
    starts, imported = {}, 0
    with db(root) as con, path.open(encoding='utf-8') as stream:
        for line in stream:
            try: event = json.loads(line)
            except ValueError: continue
            job, user, when = event.get('job'), event.get('user'), stamp(event.get('time'))
            if not job or user is None or when is None: continue
            if event.get('kind') == 'task_start': starts[job] = (str(user), when)
            if event.get('kind') != 'task_end' or job not in starts: continue
            user, start = starts.pop(job)
            if when < start: continue
            # Never overlap reconstructed runs with new, fully measured runs.
            if con.execute("SELECT 1 FROM runs WHERE job=? AND source='live'", (job,)).fetchone(): continue
            key = hashlib.sha256(f'legacy:{job}:{start}'.encode()).hexdigest()
            imported += con.execute('INSERT OR IGNORE INTO runs VALUES (?,?,?,?,?,?,?,?,?)',
                (key, identifier(job), user, 'assistant', start, when, when-start,
                 {'Выполнено':'completed', 'Ошибка':'failed', 'Повтор':'retry'}.get(event.get('status'), 'unknown'), 'event-log')).rowcount
    return imported


def totals(rows):
    result = {}
    for key in FIELDS:
        known = [row[key] for row in rows if row[key] is not None]
        result[key] = sum(known) if known else None
    return result


def number(value):
    return 'нет данных' if value is None else f'{int(value):,}'.replace(',', ' ')


def token_lines(rows, images=False):
    use = totals(rows)
    lines = []
    if use['input_tokens'] is not None:
        # A partial cache subtotal cannot define a complete uncached subtotal.
        complete = bool(rows) and all(r['input_tokens'] is not None and r['cached_tokens'] is not None
            and 0 <= r['cached_tokens'] <= r['input_tokens'] for r in rows)
        value = (compact_io.amount(use['input_tokens']-use['cached_tokens'])+' + кэш '+compact_io.amount(use['cached_tokens'])+
                 ' = '+compact_io.amount(use['input_tokens'])) if complete and use['cached_tokens'] else compact_io.amount(use['input_tokens'])
        lines.append('Вход: '+value+(' (txt + pic)' if images else ' txt'))
    if use['output_tokens'] is not None:
        lines.append('Выход: '+compact_io.amount(use['output_tokens'])+' txt')
    return lines


def action_summary(root, job, calls=(), tool_limit=3):
    """Describe verified public tool activity, never internal model reasoning."""
    if not re.fullmatch(r'[A-Za-z0-9_-]{1,100}', job): return ''
    folder = Path(root)/'telegram-jobs'/job
    path = folder/'observed-actions.json'
    try: actions = json.loads(path.read_text(encoding='utf-8')) if path.is_file() else {}
    except (OSError, ValueError): return ''
    rows = actions.get('stages', []) + [dict(row,
        stage=('helper_analyst' if row['source']=='helper-analyst' else 'helper_reviewer' if row['source']=='helper-reviewer' else 'child') if row['provider']=='gonka-helper' else 'api',
        source='subagent' if row['provider']=='gonka-helper' else 'main')
        for row in calls if row['provider'] != 'codex']
    measured = compact_io.lines([row for row in rows if row.get('source')=='subagent'])
    inventory = compact_io.inventory_line(actions.get('tools',[]),limit=tool_limit)
    return '\n'.join(([inventory] if inventory else [])+measured)


def duration(value):
    if value is None: return 'нет данных'
    seconds = round(max(0, value))
    return f'{seconds//3600} ч {(seconds%3600)//60} мин' if seconds >= 3600 else (f'{seconds//60} мин {seconds%60} с' if seconds >= 60 else f'{seconds} с')


def queue_created(root, job):
    match = re.fullmatch(r'(queue|calendar|crm)-(\d+)', job)
    if not match: return None
    name = {'queue':'telegram-queue.sqlite3', 'calendar':'telegram-calendar-queue.sqlite3', 'crm':'telegram-crm-queue.sqlite3'}[match[1]]
    path = Path(root) / name
    if not path.is_file(): return None
    try:
        con = sqlite3.connect(path.resolve().as_uri()+'?mode=ro', uri=True, timeout=5)
        try: row = con.execute('SELECT created FROM tasks WHERE id=?', (int(match[2]),)).fetchone()
        finally: con.close()
        return row[0] if row else None
    except sqlite3.Error: return None


def task_report(root, job, tool_limit=3):
    with db(root) as con:
        runs = con.execute('SELECT * FROM runs WHERE job=? ORDER BY started', (job,)).fetchall()
        calls = con.execute('SELECT * FROM calls WHERE job=? ORDER BY created', (job,)).fetchall()
    if not runs and not calls: return 'Задача не найдена в статистике: ' + identifier(job)
    use = totals(calls)
    direct = not calls and runs and all(r['kind'] in ('calendar', 'crm') for r in runs)
    if direct: use = {key: 0 for key in FIELDS}
    lines = []
    if direct: return 'Без обращения к модели: 0 токенов'
    actions_path=Path(root)/'telegram-jobs'/job/'observed-actions.json'
    try: actions=json.loads(actions_path.read_text(encoding='utf-8')) if actions_path.is_file() else {}
    except (OSError,ValueError): actions={}
    images=bool(actions.get('input_images'))
    lines.extend(token_lines(calls,images))
    summary = action_summary(root, job, calls, tool_limit=tool_limit)
    if summary: lines.append(summary)
    if len(runs) > 1: lines.append('Попыток выполнения: ' + str(len(runs)))
    # Missing optional fields are silent; a single short note prevents partial
    # accounting being mistaken for a complete measurement.
    return '\n'.join(line.rstrip('.') for line in lines)


def report(root, days=1, now=None):
    now = time.time() if now is None else now
    midnight = dt.datetime.fromtimestamp(now, MSK).replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
    since = 0 if days is None else (midnight if days == 1 else now-days*86400)
    with db(root) as con:
        runs = con.execute('SELECT * FROM runs WHERE started>=? ORDER BY started', (since,)).fetchall()
        calls = con.execute('SELECT * FROM calls WHERE created>=? ORDER BY created', (since,)).fetchall()
    use = totals(calls)
    label = 'за всё время учёта' if days is None else ('за сегодня, МСК' if days == 1 else 'за ' + str(days) + ' дней')
    lines = ['Статистика Гоши ' + label,
             'Задач: ' + str(len({r['job'] for r in runs})) + '. Попыток: ' + str(len(runs)) + '.',
             'Завершённых попыток: ' + str(sum(r['status']=='completed' for r in runs)) +
             '. Ошибок: ' + str(sum(r['status']=='failed' for r in runs)) +
             '. Повторов: ' + str(sum(r['status']=='retry' for r in runs)) + '.',
             'Суммарное время работы: ' + duration(sum(r['duration'] or 0 for r in runs)) + '.',
             'Записей расхода CLI/API: ' + str(len(calls)) + '; с известным общим расходом: ' + str(sum(c['total_tokens'] is not None for c in calls)) + '.',
             *token_lines(calls)]
    finished = [r for r in runs if r['duration'] is not None]
    if finished:
        lines.append('Среднее время одной попытки: ' + duration(sum(r['duration'] for r in finished)/len(finished)) + '.')
    for provider in sorted({c['provider'] for c in calls}):
        group = [c for c in calls if c['provider'] == provider]
        lines.append(provider + ': записей ' + str(len(group)) + ', токены ' + number(totals(group)['total_tokens']) + '.')
    lines.append('Последние задачи:')
    seen = set()
    for run in reversed(runs):
        if run['job'] in seen: continue
        seen.add(run['job'])
        lines.append(run['job'] + ': ' + run['status'] + ', последняя попытка ' + duration(run['duration']) + '.')
        if len(seen) == 6: break
    lines += ['Старые задачи могут иметь время без счётчика токенов. Неполные данные не являются полным расходом.',
              '/stats 7 | /stats 30 | /stats all | /stats last | /stats task 284 | /stats on | /stats off']
    return '\n'.join(lines)


def command(root, user, chat, chat_type, text, owner):
    parts = text.strip().split()
    if not parts or parts[0].split('@')[0].lower() not in COMMANDS: return None
    # Check before reading any telemetry or changing preferences.
    if owner is None or str(user) != str(owner) or str(chat) != str(owner) or chat_type != 'private':
        return 'Статистика доступна только владельцу в личном чате.'
    tail = [p.lower() for p in parts[1:]]
    if tail in (['on'], ['off']):
        with db(root) as con:
            con.execute('INSERT OR REPLACE INTO preferences VALUES (?,?)', ('notifications', tail[0]))
            if tail[0]=='off': con.execute("UPDATE notifications SET status='cancelled' WHERE status='ready'")
        return 'Личные отчёты о задачах: ' + ('включены.' if tail[0] == 'on' else 'выключены. Команда /stats продолжает работать.')
    if tail == ['last']:
        with db(root) as con: row = con.execute('SELECT job FROM runs WHERE user=? ORDER BY started DESC LIMIT 1', (str(owner),)).fetchone()
        return (task_report(root,row[0],tool_limit=None) or 'В журнале этой задачи нет usage') if row else 'Статистика ещё не накоплена.'
    if len(tail) == 2 and tail[0] in ('task', 'задача'):
        job = 'queue-'+tail[1] if tail[1].isdigit() else tail[1]
        return task_report(root, identifier(job),tool_limit=None) or 'В журнале этой задачи нет usage'
    if not tail: return report(root)
    if tail == ['all']: return report(root, None)
    if len(tail) == 1 and tail[0].isdigit() and 1 <= int(tail[0]) <= 366:
        return report(root, int(tail[0]))
    return 'Команды: /stats, /stats 7, /stats 30, /stats all, /stats last, /stats task 284, /stats on, /stats off.'


def configure_owner_notifications(root, owner):
    """Guard automatic reports in SQLite, including an already running worker.

    Numerical history remains available to the owner's explicit admin commands.
    A handle must belong to both the configured owner and the reported job.
    """
    if owner is None: raise ValueError('Notification owner is required')
    with db(root) as con:
        con.execute('INSERT OR REPLACE INTO preferences VALUES (?,?)',
                    ('notification_owner', str(owner)))
        for operation, suffix in (('INSERT', 'insert'), ('UPDATE', 'update')):
            con.execute('CREATE TRIGGER IF NOT EXISTS notifications_owner_' + suffix +
                ' BEFORE ' + operation + ' ON notifications '
                "WHEN NEW.status IN ('ready','sending') AND EXISTS "
                "(SELECT 1 FROM preferences WHERE name='notification_owner') AND NOT EXISTS "
                '(SELECT 1 FROM runs r JOIN preferences p ON p.value=r.user '
                "WHERE p.name='notification_owner' AND r.id=NEW.id AND r.job=NEW.job) "
                'BEGIN SELECT RAISE(IGNORE); END')
        # Never change sent/unknown or a request that may already be in flight.
        return con.execute("UPDATE notifications SET status='cancelled' WHERE status='ready' "
            'AND NOT EXISTS (SELECT 1 FROM runs r WHERE r.id=notifications.id '
            'AND r.job=notifications.job AND r.user=?)', (str(owner),)).rowcount


def prepare_notification(root, owner, handle, job):
    """Persist before starting the background sender or finishing a queue task."""
    if owner is None or handle is None: return False
    configure_owner_notifications(root, owner)
    with db(root) as con:
        if not con.execute('SELECT 1 FROM runs WHERE id=? AND job=? AND user=?',
                           (handle[0], identifier(job), str(owner))).fetchone():
            return False
    report=task_report(root,job)
    if not report:return False
    key = handle[0]
    with db(root) as con:
        pref = con.execute("SELECT value FROM preferences WHERE name='notifications'").fetchone()
        if pref and pref[0] == 'off':
            con.execute("UPDATE notifications SET status='cancelled' WHERE id=? AND status='ready'",(key,))
            return False
        con.execute('INSERT OR IGNORE INTO notifications(id,status,message_id,job) VALUES (?, ?, NULL, ?)',
                    (key, 'ready', identifier(job)))
        row=con.execute('SELECT status FROM notifications WHERE id=?',(key,)).fetchone()
        return bool(row and row[0]=='ready')


def pending_notifications(root):
    with db(root) as con:
        return [(row['id'],row['job']) for row in con.execute(
            "SELECT id,job FROM notifications WHERE status='ready' AND job IS NOT NULL")]


def notification_inflight(root):
    with db(root) as con:
        return bool(con.execute("SELECT 1 FROM notifications WHERE status IN ('ready','sending') LIMIT 1").fetchone())


def notify_owner(root, owner, handle, job, invoke):
    if not prepare_notification(root,owner,handle,job): return
    report=task_report(root,job)
    key=handle[0]
    with db(root) as con:
        claimed=con.execute("UPDATE notifications SET status='sending' WHERE id=? AND status='ready'",(key,)).rowcount
        if not claimed:return
    try:
        result = invoke(owner, report)
        message_id = result.get('message_id') if isinstance(result, dict) else None
        state = 'sent' if message_id else 'unknown'
    except Exception:
        state, message_id = 'unknown', None
    with db(root) as con:
        con.execute('UPDATE notifications SET status=?,message_id=? WHERE id=?', (state, message_id, key))


def safe_begin(*args, **kwargs):
    try: return begin(*args, **kwargs)
    except Exception: return None


def safe_finish(root, handle, status):
    if handle is None: return
    try: finish(root, handle, status)
    except Exception: LOCAL.run_id = None


def recover_interrupted(root=ROOT):
    # Called once before any worker starts. An unfinished old run has unknown end time.
    with db(root) as con:
        con.execute("UPDATE runs SET status='interrupted' WHERE status='running'")
        # A terminated HTTP request may already have reached Telegram. Never
        # replay it automatically; only never-started ready entries are resumed.
        con.execute("UPDATE notifications SET status='unknown' WHERE status='sending'")


if __name__ == '__main__':
    print('Historical durations imported:', import_durations())
    print(report(ROOT))
