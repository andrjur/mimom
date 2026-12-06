"""Local, dependency-free Telegram activity report. Never reads bot credentials."""
import datetime as dt
import html
import json
import os
import pathlib
import re
import threading

ROOT = pathlib.Path(__file__).resolve().parent
OUT = ROOT.parent / 'outputs' / 'telegram-logs.html'
EVENTS = ROOT / 'telegram-events.jsonl'
LOCK = threading.RLock()


def safe(text):
    text = str(text).replace(chr(0x2014), '-')
    text = re.sub(r'\b\d{6,}:[A-Za-z0-9_-]{20,}', '[BOT_TOKEN]', text)
    text = re.sub(r'\b(?:sk-|sk_proj_)[A-Za-z0-9_-]{16,}', '[API_KEY]', text)
    text = re.sub(r'(https?://)[^\s/@]+:[^\s/@]+@', r'\1[REDACTED]@', text)
    return re.sub(r'(?i)(api[_ -]?key|token|пароль|password)\s*[:=]\s*[^\s,;]+', r'\1=[REDACTED]', text)


def topic(text):
    text = text.lower()
    for title, words in (
        ('PDF и озвучка', ('pdf', 'пдф', 'озвуч', 'страниц', 'главам')),
        ('Монтаж и речь', ('монтаж', 'паразит', 'пауз', 'круж', 'видео')),
        ('Голоса', ('голос', 'piper', 'ruslan', 'denis')),
        ('Карусели и изображения', ('карусел', 'картин', 'jpeg', 'изображ')),
        ('Публикации', ('публика', 'соцсет', 'инстаграм')),
        ('Подключение и доступ', ('привяз', 'приглаш', 'invite', 'навык', 'бот')),
    ):
        if any(word in text for word in words):
            return title
    return 'Другие задачи'


def record(kind, **data):
    event = {'time': dt.datetime.now().isoformat(timespec='seconds'), 'kind': kind}
    event.update({key: safe(value) if isinstance(value, str) else value for key, value in data.items()})
    try:
        with LOCK:
            with EVENTS.open('a', encoding='utf-8') as stream:
                stream.write(json.dumps(event, ensure_ascii=False) + '\n')
    except OSError:
        pass  # Logging must not interrupt a user's task.


def read_events():
    result = []
    if EVENTS.exists():
        for line in EVENTS.read_text(encoding='utf-8').splitlines():
            try:
                result.append(json.loads(line))
            except ValueError:
                pass
    return result


def build():
    state = json.loads((ROOT / 'telegram-state.json').read_text(encoding='utf-8'))
    owner = str(state.get('owner', ''))
    authorized = state.get('authorized_users') or {}
    ids = list(dict.fromkeys(([owner] if owner else []) + list(authorized)))
    people = {}
    for user in ids:
        meta = state.get('user_labels', {}).get(user) or authorized.get(user, {})
        name = meta.get('name') or ('Владелец' if user == owner else 'Участник ' + user[-4:])
        people[user] = {'name': safe(name), 'role': 'Владелец' if user == owner else 'Полный доступ', 'id': user}
    rows = []
    events = read_events()
    jobs = {}
    for event in events:
        if event.get('job'):
            jobs.setdefault(event['job'], {}).update(event)
    for folder in (ROOT / 'telegram-jobs').iterdir():
        if not folder.is_dir():
            continue
        event = jobs.get(folder.name, {})
        answer = folder / 'answer.txt'
        reply = safe(answer.read_text(encoding='utf-8', errors='replace')[:3000]) if answer.exists() else ''
        title = event.get('request') or (reply[:140] if reply else 'Задача без сохранённого результата')
        status = event.get('status') or ('Ответ сохранён' if reply else 'Результат неизвестен')
        uid = str(event.get('user', 'unknown'))
        rows.append({'time': event.get('time') or dt.datetime.fromtimestamp(folder.stat().st_ctime).isoformat(timespec='seconds'),
                     'user': uid, 'name': people.get(uid, {}).get('name', 'Пользователь не записан'),
                     'topic': event.get('topic') or topic(title), 'status': status, 'title': title,
                     'detail': event.get('error') or event.get('response') or reply or 'В старом журнале нет автора, запроса и причины завершения.',
                     'job': folder.name})
    polling = (ROOT / 'telegram-polling.log').read_text(encoding='utf-8', errors='replace')
    error_log = (ROOT / 'telegram-error.log').read_text(encoding='utf-8', errors='replace')
    groups = {}
    for line in polling.splitlines():
        match = re.match(r'^(\S+) polling error: (\w+)', line)
        if match:
            stamp, kind = match.groups()
            item = groups.setdefault(kind, {'count': 0, 'first': stamp, 'last': stamp})
            item['count'] += 1
            item['last'] = stamp
    for kind, item in groups.items():
        rows.append({'time': item['last'], 'user': 'system', 'name': 'Система', 'topic': 'Связь с Telegram',
                     'status': 'Ошибка', 'title': kind + ': ' + str(item['count']) + ' записей',
                     'detail': 'Первая запись: ' + item['first'] + '\nПоследняя: ' + item['last'] +
                     '\nЭто число записей журнала, а не число отдельных отключений. Автор к сетевой ошибке не относится.', 'job': ''})
    task_count = len(rows) - len(groups)
    for event in events:
        if event.get('kind') not in ('proactive_command', 'proactive_sent', 'proactive_failed'):
            continue
        uid = str(event.get('user', 'system'))
        title = {'proactive_command': 'Настройка инициативных сообщений',
                 'proactive_sent': 'Инициативное сообщение принято Telegram',
                 'proactive_failed': 'Инициативное сообщение: нет подтверждения'}[event['kind']]
        detail = '\n'.join(str(key) + ': ' + str(event[key]) for key in
                           ('command', 'rule_id', 'delivery_id', 'error') if key in event)
        rows.append({'time': event.get('time', ''), 'user': uid,
                     'name': people.get(uid, {}).get('name', 'Пользователь не записан'),
                     'topic': 'Расписания и условия', 'status': event.get('status', ''),
                     'title': title, 'detail': safe(detail), 'job': ''})
    for event in events:
        if event.get('kind') != 'message_received':
            continue
        uid = str(event.get('user', 'unknown'))
        name = safe(event.get('name') or 'Имя не указано')
        username = safe(event.get('username') or '')
        if username:
            name += ' (@' + username + ')'
        access = 'Доступ разрешён' if event.get('access_allowed') else 'Нет доступа'
        detail = ('Telegram ID: ' + uid + '\nПроверка доступа: ' + access +
                  '\nТип обращения: ' + str(event.get('incoming_type', 'unknown')) +
                  '\nСодержимое сообщения не записывается в это событие.')
        rows.append({'time': event.get('time', ''), 'user': uid, 'name': name,
                     'topic': 'Входящие обращения', 'status': access,
                     'title': 'Входящее обращение: ' + name,
                     'detail': detail, 'job': ''})
    transfers = ROOT / 'telegram-skill-transfer.jsonl'
    if transfers.exists():
        for line in transfers.read_text(encoding='utf-8').splitlines():
            try:
                event = json.loads(line)
                selected = event.get('skills', [])
                uid = str(event.get('user', 'unknown'))
                stamp = dt.datetime.fromisoformat(event['time']).astimezone(dt.timezone(dt.timedelta(hours=3))).isoformat(timespec='seconds')
                rows.append({'time': stamp, 'user': uid,
                    'name': people.get(uid, {}).get('name', 'Проверка подключения' if uid == 'diagnostic' else 'Пользователь не записан'),
                    'topic': 'Навыки текстового резерва', 'status': 'Подготовлено к передаче',
                    'title': 'Gonka: ' + (', '.join(s['name'] for s in selected) if selected else 'без дополнительных навыков'),
                    'detail': safe(json.dumps(selected, ensure_ascii=False, indent=2)) +
                              '\nЭто состав запроса, не подтверждение выполнения задания.', 'job': event.get('job', '')})
            except (ValueError, KeyError, TypeError):
                pass
    outgoing = ROOT / 'telegram-outgoing.jsonl'
    deliveries = {}
    if outgoing.exists():
        for line in outgoing.read_text(encoding='utf-8').splitlines():
            try:
                event = json.loads(line)
                if event.get('request_id'):
                    deliveries.setdefault(event['request_id'], {}).update(event)
            except ValueError:
                pass
    for request_id, event in deliveries.items():
        uid = str(event.get('chat_id', 'system'))
        status = {'attempt': 'Ожидание подтверждения', 'sent': 'Telegram принял',
                  'unconfirmed': 'Нет подтверждения', 'rejected': 'Ошибка'}.get(event.get('status'), 'Неизвестно')
        detail = 'Запрос: ' + request_id
        if event.get('message_id') is not None:
            detail += '\nTelegram message_id: ' + str(event['message_id'])
        if event.get('error'):
            detail += '\nПричина: ' + safe(event['error'])
        detail += '\nПодтверждение Telegram означает приём сообщения сервисом, а не прочтение получателем.'
        rows.append({'time': event.get('time', ''), 'user': uid,
                     'name': people.get(uid, {}).get('name', 'Получатель не записан'),
                     'topic': 'Исходящие сообщения', 'status': status,
                     'title': event.get('method', 'Отправка') + ': ' + status,
                     'detail': detail, 'job': ''})
    rows.sort(key=lambda row: row['time'], reverse=True)
    now = dt.datetime.now().strftime('%d.%m.%Y %H:%M:%S')
    payload = json.dumps({'rows': rows, 'people': people, 'groups': groups, 'logs': safe(polling + '\n\nОШИБКИ ОБРАБОТКИ\n' + error_log)}, ensure_ascii=False).replace('<', '\\u003c').replace('>', '\\u003e').replace('&', '\\u0026')
    document = TEMPLATE.replace('__DATA__', payload).replace('__UPDATED__', now).replace('__USERS__', str(len(ids))).replace('__JOBS__', str(task_count))
    OUT.parent.mkdir(exist_ok=True)
    temporary = OUT.with_suffix('.tmp')
    temporary.write_text(document, encoding='utf-8')
    os.replace(temporary, OUT)
    return OUT


def start_reporter():
    def loop():
        import time
        while True:
            try:
                with LOCK:
                    build()
            except Exception:
                pass
            time.sleep(30)
    threading.Thread(target=loop, name='local-log-report', daemon=True).start()


TEMPLATE = r'''<!doctype html>
<html lang="ru"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Gosha | Журнал работы</title>
<style>
:root{--ink:#193b37;--muted:#627570;--green:#196b55;--line:#d8dfd9;--paper:#f6f5ef}*{box-sizing:border-box}body{margin:0;background:var(--paper);color:var(--ink);font:16px/1.55 'Segoe UI',sans-serif}main{max-width:1280px;margin:auto;padding:48px 48px 80px}header{display:flex;justify-content:space-between;align-items:start;gap:24px;border-bottom:2px solid var(--ink);padding-bottom:30px}.eyebrow{text-transform:uppercase;letter-spacing:3px;font-size:12px;font-weight:700;color:var(--green)}h1{font:600 clamp(34px,5vw,60px)/1.06 Georgia,serif;margin:12px 0}h2{font:500 28px Georgia,serif;margin:0 0 18px}h3{margin:0 0 7px;font-size:17px}p{margin:7px 0}.muted{color:var(--muted);font-size:14px}.stats{display:flex;gap:34px;padding:28px 0}.stat strong{display:block;font-size:38px;line-height:1.2;font-weight:600}.stat span{font-size:13px;color:var(--muted)}button,select,input{font:inherit;border:1px solid #b7c7bd;border-radius:8px;padding:10px 13px;color:var(--ink);background:#fff}button{cursor:pointer}button:hover{background:#e6eee7}button:focus-visible,select:focus-visible,input:focus-visible{outline:3px solid #86b89e;outline-offset:2px}.overview{display:grid;grid-template-columns:1.2fr 1fr;gap:36px;border-top:1px solid var(--line);padding:30px 0}.notice{background:#e7eee5;padding:22px 24px;border-left:4px solid var(--green)}.person{padding:13px 0;border-bottom:1px solid var(--line)}.pill{font-size:12px;padding:4px 9px;border-radius:20px;background:#e5ede7;display:inline-block;margin-left:8px}.warn{background:#f7e5ce;color:#825319}.bad{background:#f3ded8;color:#a04230}.topics{display:flex;gap:10px;flex-wrap:wrap;margin:10px 0 28px}.topic{border:1px solid var(--line);border-radius:6px;padding:10px 14px;background:#fff;max-width:100%}.topic b{display:block}.toolbar{display:flex;gap:10px;flex-wrap:wrap;margin:18px 0}input{flex:1;min-width:180px}.event{display:grid;grid-template-columns:156px 1fr;gap:20px;padding:20px 0;border-top:1px solid var(--line)}time{font-size:13px;color:var(--muted)}.event-title{font-size:17px;font-weight:600;overflow-wrap:anywhere}.event-meta{font-size:13px;color:var(--muted);margin:5px 0 8px}summary{cursor:pointer;font-size:14px;color:var(--green)}pre{white-space:pre-wrap;overflow-wrap:anywhere;font:13px/1.6 Consolas,monospace;max-height:450px;overflow:auto;background:#fff;padding:18px;border:1px solid var(--line);border-radius:6px}footer{border-top:2px solid var(--ink);padding-top:20px;margin-top:36px;font-size:13px;color:var(--muted)}.empty{padding:30px 0;color:var(--muted)}@media(max-width:700px){main{padding:26px 20px}header{display:block}header button{margin-top:16px}.overview{grid-template-columns:1fr;gap:24px}.event{grid-template-columns:1fr;gap:5px}.stats{gap:24px}.stat strong{font-size:30px}}
</style>
<main><header><div><div class="eyebrow">Gosha / Telegram</div><h1>Что происходит<br>с ботом</h1><p class="muted">Задачи, пользователи и причины сбоев в одном журнале.</p></div><div><p class="muted">Обновлено: __UPDATED__<br>Время компьютера · Москва</p><button onclick="location.reload()">Обновить отчёт</button></div></header>
<section class="stats"><div class="stat"><strong>__USERS__</strong><span>подключённых аккаунтов</span></div><div class="stat"><strong>__JOBS__</strong><span>сохранённых задач</span></div><div class="stat"><strong id="errors"></strong><span>записей о сбоях связи</span></div></section>
<section class="overview"><div><h2>Краткая сводка</h2><div class="notice"><h3>Найдены две причины сбоев</h3><p>Запуск Codex из автозагрузки исправлен и проверен реальным запросом. Сбои прокси и TLS фиксируются отдельно: исправление пути к Codex не исправляет сеть.</p></div><p class="muted">Сводка составлена по журналам. Старые задачи без ответа не считаются автоматически ошибками. Время последнего обновления не означает, что Telegram сейчас доступен.</p></div><div><h2>Кто подключён</h2><div id="people"></div><p class="muted">Приглашение становится подключением только после активации. Исторические задачи без автора показаны отдельной группой.</p></div></section>
<h2>По темам</h2><p class="muted">Нажмите тему для фильтрации. Темы определяются по словам в запросах или сохранённых ответах; это приблизительная группировка.</p><div class="topics" id="topics"></div>
<h2>Лента событий</h2><div class="toolbar"><input id="q" aria-label="Поиск" placeholder="Найти задачу, ошибку или слово"><select id="user" aria-label="Пользователь"><option value="">Все пользователи</option></select><select id="status" aria-label="Статус"><option value="">Все статусы</option></select><button id="reset">Сбросить</button></div><p class="muted" id="count"></p><div id="feed"></div>
<details><summary>Исходные журналы без токенов</summary><pre id="raw"></pre><button id="download">Скачать текст журнала</button></details>
<footer>Локальный отчёт. Данные не отправляются на внешние сайты. Пока бот работает, файл обновляется каждые 30 секунд. Для просмотра свежих данных нажмите «Обновить отчёт».<br>Имена новых участников сохраняются после следующего сообщения. Старые запросы и авторы, которых нет в журнале, не восстанавливаются по догадке.</footer></main>
<script>
const data=__DATA__;let activeTopic='';const el=id=>document.getElementById(id);const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
el('errors').textContent=Object.values(data.groups).reduce((sum,g)=>sum+g.count,0);
Object.values(data.people).forEach(p=>{const n=document.createElement('div');n.className='person';n.innerHTML='<b>'+esc(p.name)+'</b><span class="pill">'+esc(p.role)+'</span><div class="muted">Telegram ID: '+esc(p.id)+'</div>';el('people').append(n)});
const users=new Map(data.rows.map(r=>[r.user,r.name]));Object.values(data.people).forEach(p=>users.set(p.id,p.name));users.forEach((name,id)=>el('user').add(new Option(name,id)));
[...new Set(data.rows.map(r=>r.status))].sort().forEach(s=>el('status').add(new Option(s,s)));
const topics={};data.rows.forEach(r=>{(topics[r.topic]??=[]).push(r)});Object.entries(topics).sort((a,b)=>b[1].length-a[1].length).forEach(([name,rows])=>{const b=document.createElement('button');b.className='topic';b.innerHTML='<b>'+esc(name)+'</b><span class="muted">'+rows.length+' событий · '+new Set(rows.map(r=>r.user)).size+' групп авторов</span>';b.onclick=()=>{activeTopic=name;render();el('feed').scrollIntoView({behavior:'smooth',block:'start'})};el('topics').append(b)});
function render(){const q=el('q').value.toLocaleLowerCase(),user=el('user').value,status=el('status').value;const rows=data.rows.filter(r=>(!activeTopic||r.topic===activeTopic)&&(!user||r.user===user)&&(!status||r.status===status)&&(!q||[r.title,r.detail,r.topic,r.name].join(' ').toLocaleLowerCase().includes(q)));el('count').textContent='Показано: '+rows.length+(activeTopic?' · '+activeTopic:'');el('feed').innerHTML=rows.map(r=>'<article class="event"><time>'+esc(r.time.replace('T',' '))+'</time><div><div class="event-title">'+esc(r.title.slice(0,220))+'</div><div class="event-meta">'+esc(r.name)+' · '+esc(r.topic)+' <span class="pill '+(r.status==='Ошибка'?'bad':r.status==='Результат неизвестен'?'warn':'')+'">'+esc(r.status)+'</span></div><details><summary>Подробности</summary><pre>'+esc(r.detail)+(r.job?'\n\nЗадача: '+esc(r.job):'')+'</pre></details></div></article>').join('')||'<p class="empty">Событий с такими условиями нет.</p>'}
['q','user','status'].forEach(id=>el(id).addEventListener('input',render));el('reset').onclick=()=>{activeTopic='';['q','user','status'].forEach(id=>el(id).value='');render()};el('raw').textContent=data.logs;el('download').onclick=()=>{const a=document.createElement('a');a.href=URL.createObjectURL(new Blob([data.logs],{type:'text/plain;charset=utf-8'}));a.download='gosha-logs.txt';a.click();setTimeout(()=>URL.revokeObjectURL(a.href),1000)};render();
</script></html>'''

if __name__ == '__main__':
    print(build())
