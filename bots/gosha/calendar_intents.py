"""Calendar requests that require no language-model call."""
import datetime as dt
import hashlib
import re
from urllib.parse import urlencode

PREFIX = re.compile(r'^(?:/calendar(?:\s|$)|(?:добавь|запиши|поставь)\s+(?:дело\s+|событие\s+)?в\s+календарь\s+)', re.I)


def matches(text):
    return bool(PREFIX.match(text.strip()))


def timezone(offset):
    if not re.fullmatch(r'[+-](?:0\d|1[0-4]):[0-5]\d', offset):
        raise ValueError('Часовой пояс укажите смещением: +03:00, +07:00 или -04:00.')
    minutes = int(offset[1:3]) * 60 + int(offset[4:])
    if minutes > 14 * 60:
        raise ValueError('Смещение должно быть от -14:00 до +14:00.')
    return dt.timezone(dt.timedelta(minutes=minutes if offset[0] == '+' else -minutes))


def parse(text, offset='+03:00', duration=60, now=None):
    """Accept an explicit date/time; ambiguous requests never trigger a write."""
    body = PREFIX.sub('', text.strip(), count=1).strip()
    body = re.sub(r'^(?:add|добавь)\s+', '', body, flags=re.I)
    zone = timezone(offset)
    now = now or dt.datetime.now(dt.timezone.utc)
    today = now.astimezone(zone).date()
    # Examples: завтра в 15:00 на 30 минут Записать рилс
    #           2026-11-20 15:00 30 Записать рилс
    match = re.fullmatch(r'(сегодня|завтра|послезавтра|\d{4}-\d\d-\d\d|\d\d\.\d\d\.\d{4})\s+(?:в\s+)?(\d{1,2})(?:[:.](\d\d))?(?=\s|$)\s*(.*)', body, re.I | re.S)
    if not match:
        raise ValueError('Нужны точная дата, время и название. Пример: /calendar завтра 10 Записать рилс или /calendar завтра в 15:00 на 30 минут Записать рилс. Для неоднозначного «вечером» событие не создаётся.')
    day, hour, minute, tail = match.groups()
    minute = minute or '00'
    if day.lower() in ('сегодня', 'завтра', 'послезавтра'):
        date = today + dt.timedelta(days=('сегодня', 'завтра', 'послезавтра').index(day.lower()))
    else:
        try: date = dt.datetime.strptime(day, '%Y-%m-%d' if '-' in day else '%d.%m.%Y').date()
        except ValueError: raise ValueError('Такой даты нет.') from None
    minutes = duration
    length = re.match(r'^(?:на\s+)?(\d{1,4})\s*(?:минут(?:ы|у)?|мин\.?)?(?:\s+|$)(.*)', tail, re.I | re.S)
    if length:
        minutes, tail = int(length[1]), length[2]
    if not 1 <= minutes <= 1440:
        raise ValueError('Длительность: от 1 до 1440 минут.')
    title = tail.strip()
    if not title or len(title) > 300 or any(ord(c) < 32 for c in title):
        raise ValueError('Название: от 1 до 300 символов, одной строкой.')
    try: start = dt.datetime.combine(date, dt.time(int(hour), int(minute)), zone)
    except ValueError: raise ValueError('Неверное время, используйте часы и минуты: 15:30.') from None
    if start <= now:
        raise ValueError('Указанное время уже прошло. Напишите будущую дату и время.')
    return {'title': title, 'start': start.isoformat(), 'end': (start + dt.timedelta(minutes=minutes)).isoformat(), 'offset': offset}


def event_id(user, operation):
    return hashlib.sha256((str(user) + ':' + str(operation)).encode()).hexdigest()[:48]


def utcstamp(value):
    return dt.datetime.fromisoformat(value).astimezone(dt.timezone.utc).strftime('%Y%m%dT%H%M%SZ')


def google_link(event):
    return 'https://calendar.google.com/calendar/render?' + urlencode({'action': 'TEMPLATE', 'text': event['title'], 'dates': utcstamp(event['start']) + '/' + utcstamp(event['end'])})


def ics(event, uid):
    def escape(value):
        return value.replace('\\', '\\\\').replace('\r\n', '\n').replace('\r', '\n').replace('\n', '\\n').replace(';', '\\;').replace(',', '\\,')
    def fold(line):
        chunks, current = [], ''
        for char in line:
            if len((current + char).encode('utf-8')) > 74:
                chunks.append(current); current = ' ' + char
            else: current += char
        return '\r\n'.join(chunks + [current])
    lines = ['BEGIN:VCALENDAR', 'VERSION:2.0', 'PRODID:-//Gosha//Calendar//RU', 'CALSCALE:GREGORIAN', 'BEGIN:VEVENT',
             'UID:' + uid + '@gosha.local', 'DTSTAMP:' + utcstamp(event['start']), 'DTSTART:' + utcstamp(event['start']),
             'DTEND:' + utcstamp(event['end']), 'SUMMARY:' + escape(event['title']), 'END:VEVENT', 'END:VCALENDAR']
    return '\r\n'.join(fold(line) for line in lines) + '\r\n'
