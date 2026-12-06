"""Dispatch personal calendar operations before entering any model engine."""
import datetime as dt
from pathlib import Path
from calendar_google import GoogleCalendar
import calendar_intents as intents

HELP = ('Календарь: {status}. Часовой пояс UTC{offset}, длительность по умолчанию {duration} минут.\n'
        '/calendar connect - подключить свой Google Calendar\n'
        '/calendar disconnect - убрать подключение из бота\n'
        '/calendar timezone +03:00 - личное смещение времени\n'
        '/calendar завтра 10 Запуск IT-продукта с 0\n'
        '/calendar завтра в 15:00 на 30 минут Записать рилс\n'
        '/calendar 2026-12-01 15:00 60 Подготовить материалы\n'
        'Можно написать: Добавь в календарь завтра в 15:00 на 30 минут Записать рилс.\n'
        'Без подключения выдаю ссылку и файл события. Они требуют добавления пользователем. '
        'С подключением записываю в основной личный Google Calendar. Эти действия не вызывают ИИ.')


def handle(root, user, text, operation, outbox, gateway=None, now=None):
    if not intents.matches(text): return None
    gateway = gateway or GoogleCalendar(root)
    body = intents.PREFIX.sub('', text.strip(), count=1).strip()
    offset, duration = gateway.settings(user)
    if body.lower() in ('', 'status', 'help'):
        status = 'подключён' if gateway.account(user) and gateway.configured() else 'автозапись не подключена'
        return HELP.format(status=status, offset=offset, duration=duration)
    if body.lower() == 'connect':
        return 'Откройте эту ссылку и разрешите доступ к своему календарю. Ссылка действует 10 минут.\n' + gateway.begin(user)
    if body.lower() == 'disconnect':
        gateway.disconnect(user)
        return 'Подключение календаря удалено из бота. Уже созданные события сохранены. Доступ приложения Google можно также отозвать в настройках Google-аккаунта.'
    if body.lower().startswith('timezone '):
        value = body.split(maxsplit=1)[1].strip()
        gateway.set_timezone(user, value)
        return 'Ваше время календаря: UTC' + value + '. Это фиксированное смещение, без автоматического перехода на летнее время.'
    # Freeze parsed relative dates before external delivery/retries.
    import json
    operation_dir = Path(outbox).parent
    saved = operation_dir / 'calendar-event.json'
    if saved.exists():
        previous = json.loads(saved.read_text(encoding='utf-8'))
        if previous.get('user') != str(user) or previous.get('operation') != str(operation): raise ValueError('Несовпадение владельца календарного задания.')
        event = previous['event']
    else:
        event = intents.parse(text, offset, duration, now)
        operation_dir.mkdir(parents=True, exist_ok=True)
        saved.write_text(json.dumps({'user': str(user), 'operation': str(operation), 'event': event}, ensure_ascii=False), encoding='utf-8')
    label = dt.datetime.fromisoformat(event['start']).strftime('%d.%m.%Y %H:%M') + ' UTC' + event['offset']
    if gateway.account(user) and gateway.configured():
        url = gateway.create(user, operation, event)
        return 'Добавлено в ваш Google Calendar: ' + event['title'] + '.\n' + label + '\n' + url
    if gateway.event_record(user, operation):
        raise ValueError('Это задание уже пыталось записать событие в Google. Подключение сейчас недоступно. Не создаю файл для повторного импорта: сначала проверьте событие и подключение календаря.')
    Path(outbox).mkdir(parents=True, exist_ok=True)
    uid = intents.event_id(user, operation)
    (Path(outbox) / 'event.ics').write_bytes(intents.ics(event, uid).encode('utf-8'))
    return ('Подготовлено событие: ' + event['title'] + '.\n' + label +
            '\nВ календарь ещё не записано. Откройте ссылку и сохраните событие либо импортируйте файл event.ics.\n' + intents.google_link(event) + '\nАвтоматическое добавление: /calendar connect.')
