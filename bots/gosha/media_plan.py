"""Owner-only editorial plan. Public themes and private conversation inbox stay separate."""
import csv
import datetime as dt
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import time

ROOT = Path(__file__).resolve().parent
FOLDER = ROOT/'media-plan'
PLAN = FOLDER/'План.csv'
MSK = dt.timezone(dt.timedelta(hours=3))
PAGE = 'https://indikov.ru/media-plan/'


def rows(path=PLAN):
    with Path(path).open(encoding='utf-8-sig', newline='') as stream:
        return list(csv.DictReader(stream, delimiter=';'))


def daily_text(now=None, path=PLAN):
    now = now or dt.datetime.now(MSK)
    today = now.astimezone(MSK).date().isoformat()
    selected = [r for r in rows(path) if r['Дата'] == today and r['Статус'] != 'отменено']
    result = ['Медиа-план на '+today+'. Норма: 2 рилса в день, 2 обычных видео в неделю.']
    if not selected:
        result.append('На сегодня нет заполненных строк. Открой план и назначь две темы из банка идей.')
    for r in selected:
        result += ['\n'+r['ID']+' · '+r['Формат']+' · '+r['Тема'],
                   'Начало: '+r['Крючок'], 'Снять: '+r['Что записать'], 'Финал: '+r['Призыв']]
    result += ['\nПлан: '+PAGE, 'Статусы меняются вручную. Наличие строки не означает, что видео снято или опубликовано.']
    return '\n'.join(result)[:4000]


def capture(user, owner, request, job, folder=FOLDER):
    if str(user) != str(owner) or not request.strip() or request.lstrip().startswith('/'):
        return False
    if re.search(r'rusgpt-|\bsk-[A-Za-z0-9]|api[_ -]?key\s*=|пароль\s*[:=]', request, re.I):
        return False
    folder = Path(folder)
    folder.mkdir(exist_ok=True)
    db = sqlite3.connect(folder/'private-inbox.sqlite3', timeout=10)
    try:
        with db:
            db.execute('CREATE TABLE IF NOT EXISTS ideas(job TEXT PRIMARY KEY,created TEXT,request TEXT,status TEXT)')
            db.execute('INSERT OR IGNORE INTO ideas VALUES(?,?,?,?)',
                       (str(job), dt.datetime.now(MSK).isoformat(), request[:12000], 'на разбор'))
    finally:
        db.close()
    return True


def collect_sessions(folder=FOLDER, home=None):
    folder = Path(folder)
    config = json.loads((folder/'sources.json').read_text(encoding='utf-8'))
    sessions = (Path(home) if home else Path.home())/'.codex/sessions'
    allowed = set(config['threads'])
    since = dt.datetime.now(dt.timezone.utc)-dt.timedelta(days=7)
    deadline = time.monotonic()+25
    for path in sessions.rglob('*.jsonl'):
        if time.monotonic() > deadline:
            break
        if not any(ident in path.name for ident in allowed):
            continue
        for line in bounded_lines(path):
            if time.monotonic() > deadline:
                break
            try:
                event = json.loads(line)
                if dt.datetime.fromisoformat(event['timestamp'].replace('Z','+00:00')) < since:
                    continue
                payload = event.get('payload',{})
                if event.get('type') != 'response_item' or payload.get('type') != 'message' or payload.get('role') != 'user':
                    continue
                value = '\n'.join(c.get('text','') for c in payload.get('content',[]) if c.get('type') in ('input_text','output_text'))
                if value.startswith(('# AGENTS.md','<environment_context>','<external_codex_apps_open_page>','<send_user_message_question_reply>')):
                    continue
                if '## My request:' in value:
                    value = value.split('## My request:',1)[1].strip()
                if len(value.strip()) < 20:
                    continue
                marker = 'codex:'+hashlib.sha256((str(path)+line).encode()).hexdigest()[:24]
                capture(config['owner'], config['owner'], value, marker, folder)
            except (ValueError, KeyError, TypeError):
                continue


def bounded_lines(path):
    # Session lines may contain huge image payloads. Never load an unbounded line.
    with Path(path).open('rb') as stream:
        offset = max(0, Path(path).stat().st_size-20*1024*1024)
        stream.seek(offset)
        skipping = bool(offset)
        while True:
            value = stream.readline(1024*1024)
            if not value:
                break
            complete = value.endswith(b'\n')
            if skipping or not complete:
                skipping = not complete
                continue
            yield value.decode('utf-8',errors='replace')


def export_inbox(folder=FOLDER):
    folder = Path(folder)
    path = folder/'private-inbox.sqlite3'
    if not path.exists():
        return 0
    db = sqlite3.connect(path)
    try:
        result = db.execute('SELECT job,created,request,status FROM ideas ORDER BY created DESC LIMIT 300').fetchall()
    finally:
        db.close()
    with (folder/'Входящие темы.csv').open('w',encoding='utf-8-sig',newline='') as stream:
        writer = csv.writer(stream,delimiter=';')
        writer.writerow(['Источник','Дата','Материал для темы','Статус'])
        for row in result:
            writer.writerow(["'"+value if value.startswith(('=','+','-','@')) else value for value in row])
    return len(result)


def export_public(folder=FOLDER):
    folder = Path(folder)
    fields = ('ID','Дата','Формат','Тема','Крючок','Что записать','Призыв','Статус','Ссылка')
    data = [{key:r.get(key,'') for key in fields} for r in rows(folder/'План.csv')
            if r.get('Публично') == 'да']
    (folder/'plan.json').write_text(json.dumps({'updated':dt.datetime.now(MSK).isoformat(), 'items':data},
        ensure_ascii=False, indent=2), encoding='utf-8')
    return data


def install_schedule(root=ROOT, enabled=True):
    from proactive import Proactive
    root = Path(root)
    state = json.loads((root/'telegram-state.json').read_text(encoding='utf-8'))
    owner = state['owner']
    # Use the actual database configured by telegram_bridge.py.
    db_path = root/'telegram-proactive.sqlite3'
    source = (root/'telegram_bridge.py').read_text(encoding='utf-8')
    match = re.search(r"Proactive\(ROOT / '([^']+)'\)", source)
    if match:
        db_path = root/match.group(1)
    scheduler = Proactive(db_path)
    config = {'clock':'10:00', 'text':'Ежедневные темы медиа-плана', 'marker':'owner-media-plan-v1'}
    with scheduler.db() as db:
        existing = next((r for r in db.execute("SELECT * FROM rules WHERE recipient=? AND kind='media_plan'", (owner,))
                         if json.loads(r['config']).get('marker') == config['marker']), None)
        if existing:
            ident = existing['id']
            db.execute('UPDATE rules SET enabled=?,config=?,next_run=? WHERE id=?',
                       (int(enabled),json.dumps(config,ensure_ascii=False),scheduler.next_daily('10:00',time.time()),ident))
        else:
            ident = db.execute('INSERT INTO rules(recipient,kind,config,next_run,enabled) VALUES(?,?,?,?,?)',
                (owner,'media_plan',json.dumps(config,ensure_ascii=False),scheduler.next_daily('10:00',time.time()),int(enabled))).lastrowid
    return {'rule_id':ident, 'enabled':enabled, 'database':str(db_path), 'time':'10:00 Europe/Moscow'}


if __name__ == '__main__':
    import sys
    if '--install' in sys.argv:
        print(json.dumps(install_schedule(), ensure_ascii=False))
    elif '--prepare' in sys.argv:
        print(json.dumps(install_schedule(enabled=False), ensure_ascii=False))
    elif '--collect' in sys.argv:
        collect_sessions()
        print('Private inbox rows:',export_inbox())
    elif '--export' in sys.argv:
        print('Public rows:',len(export_public()))
    else:
        print(daily_text())
