"""Queue the owner's authorized calendar offer once per current bot user."""
import json
import sqlite3
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
CAMPAIGN = 'calendar-offer-20261118'
MESSAGE = (
    'Предложение от Андрея Индыкова: подключить к Гоше свой Google Calendar.\n\n'
    'После подключения можно будет написать: «Добавь в календарь завтра в 15:00 '
    'на 30 минут Записать рилс». Гоша добавит событие в ваш личный календарь. '
    'Такие текстовые команды будут работать и при исчерпании лимитов основной ИИ-модели.\n\n'
    'Подключение добровольное: каждый разрешает доступ к своему Google-аккаунту. '
    'Пароли и коды присылать не нужно.\n\n'
    'Сейчас техническая настройка подключения ещё завершается, поэтому рабочую '
    'ссылку пока не выдаю. Если хотите подключиться, ответьте «Хочу календарь». '
    'Это пока заявка, а не само подключение.'
)


def main():
    state = json.loads((ROOT / 'telegram-state.json').read_text(encoding='utf-8'))
    users = sorted({str(state['owner']), *map(str, state.get('authorized_users', {}))})
    assert '\u2014' not in MESSAGE
    db = sqlite3.connect(ROOT / 'telegram-queue.sqlite3', timeout=30)
    report = []
    try:
        db.execute('BEGIN IMMEDIATE')
        existing = {}
        for task_id, raw, status in db.execute('SELECT id,payload,status FROM tasks'):
            payload = json.loads(raw)
            if len(payload) > 1 and str(payload[1]).startswith('/deliver-prepared ' + CAMPAIGN + ' '):
                existing[str(payload[0])] = (task_id, status)
        for user in users:
            if user in existing:
                task_id, status = existing[user]
            else:
                task_id = db.execute('SELECT coalesce(max(id),0)+1 FROM tasks').fetchone()[0]
                job = ROOT / 'telegram-jobs' / ('queue-' + str(task_id))
                (job / 'output').mkdir(parents=True, exist_ok=False)
                (job / 'answer.txt').write_text(MESSAGE, encoding='utf-8')
                (job / 'ready.json').write_text(json.dumps({
                    'voice_reply': False,
                    'scope_input': 'Предложение владельца подключить личный календарь; настройка ещё не завершена.',
                }, ensure_ascii=False), encoding='utf-8')
                marker = '/deliver-prepared ' + CAMPAIGN + ' ' + user
                payload = [int(user), marker, None, False, None, False, [], False, None, None]
                now = time.time()
                db.execute("INSERT INTO tasks(id,update_id,payload,status,created,ready_at,last_event,batch_open,attempts) VALUES (?,NULL,?,'pending',?,?,?,0,0)",
                           (task_id, json.dumps(payload, ensure_ascii=False), now, now, now))
                status = 'pending'
            report.append({'user_id': user, 'task_id': task_id, 'status_at_queueing': status})
        db.commit()
    except BaseException:
        db.rollback()
        raise
    finally:
        db.close()
    dest = ROOT.parent / 'outputs' / 'calendar-offer-20261118.json'
    dest.write_text(json.dumps({'campaign': CAMPAIGN, 'message': MESSAGE, 'recipients': report},
                               ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps({'recipient_count': len(report), 'tasks': [row['task_id'] for row in report]}))


if __name__ == '__main__':
    main()
