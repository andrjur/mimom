"""Per-Telegram-user keys, encrypted with Windows DPAPI before persistence."""
from pathlib import Path
import re
import time


def _path(root, user):
    if not re.fullmatch(r'[1-9][0-9]{0,19}', str(user)):
        raise ValueError('Invalid user')
    return Path(root)/'private/rusgpt-users'/(str(user)+'.bin')


def exists(root, user):
    return _path(root, user).is_file()


def personal_key(root, user, cipher=None):
    path = _path(root, user)
    if not path.is_file():
        return None
    if cipher is None:
        from calendar_google import protect
        cipher = protect
    return cipher(path.read_bytes(), decrypt=True).decode('utf-8')


def save_key(root, user, key, cipher=None):
    if cipher is None:
        from calendar_google import protect
        cipher = protect
    encrypted = cipher(key.encode('utf-8'))
    path = _path(root, user)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix('.tmp')
    temp.write_bytes(encrypted)
    temp.replace(path)


def matches(account, text):
    return (text == '/rusgpt' or text.startswith('/rusgpt ') or
            text.startswith('rusgpt-') or (account.get('rusgpt_connect_until', 0) > time.time() and not text.startswith('/')))


def command(root, user, account, text, session=None, cipher=None):
    if not matches(account, text):
        return None
    if text in ('/rusgpt', '/rusgpt status'):
        return ('Личный ключ RusGPT: '+('подключён' if exists(root, user) else 'не подключён')+'.\n'
                '/rusgpt connect - подключить свой ключ\n/rusgpt disconnect - отключить свой ключ\n'
                '/engine models - модели\nДля моделей дороже 600 ₽ за 1M входных или выходных токенов обязателен свой ключ. '
                'Для остальных без личного ключа используется общий доступ бота.')
    if text == '/rusgpt connect':
        account['rusgpt_connect_until'] = time.time()+600
        return ('Пришлите следующим сообщением только свой ключ rusgpt-... в течение 10 минут. '
                'Он будет зашифрован и привязан только к вашему Telegram ID. Сообщение с ключом постараюсь удалить из чата. '
                'Запросы с вашим ключом оплачиваются с вашего баланса RusGPT. Отмена: /rusgpt cancel.')
    if text == '/rusgpt cancel':
        account.pop('rusgpt_connect_until', None)
        return 'Подключение ключа отменено.'
    if text == '/rusgpt disconnect':
        _path(root, user).unlink(missing_ok=True)
        account.pop('rusgpt_connect_until', None)
        return 'Личный ключ отключён. Дорогие модели без него заблокированы.'
    key = text.removeprefix('/rusgpt key ').strip()
    if not re.fullmatch(r'rusgpt-[A-Za-z0-9_-]{12,500}', key):
        return 'Ожидается только ключ rusgpt-... Команды: /rusgpt connect, /rusgpt status, /rusgpt cancel.'
    try:
        if session is None:
            import requests
            session = requests
        response = session.get('https://rus-gpt.com/api/v1/models',
            headers={'Authorization': 'Bearer '+key}, timeout=(10, 25), allow_redirects=False)
        if response.status_code != 200:
            return 'Ключ не сохранён: RusGPT вернул HTTP '+str(response.status_code)+'. Проверьте ключ и повторите.'
        if not isinstance(response.json().get('data'), list):
            return 'Ключ не сохранён: неожиданный ответ RusGPT.'
        save_key(root, user, key, cipher)
    except Exception:
        return 'Ключ не сохранён: проверка или защищённое хранение сейчас недоступны. Повторите позже.'
    account.pop('rusgpt_connect_until', None)
    return 'Ваш ключ RusGPT проверен и подключён. Теперь все ваши запросы RusGPT оплачиваются с вашего баланса. Выбор: /engine rusgpt идентификатор-модели'
