"""Personal OAuth grants and Google Calendar writes, without any model executor."""
import base64
import ctypes
import hashlib
import json
import os
from pathlib import Path
import secrets
import sqlite3
import time
from urllib.parse import urlencode, urlparse

SCOPE = 'https://www.googleapis.com/auth/calendar.events.owned'


def protect(value, decrypt=False):
    # Windows DPAPI: no plaintext refresh token is stored in the workspace.
    # This is not isolation from other programs running as the same OS user.
    if os.name != 'nt': raise RuntimeError('Для календарных токенов требуется Windows DPAPI.')
    from ctypes import wintypes
    class Blob(ctypes.Structure):
        _fields_ = [('size', wintypes.DWORD), ('data', ctypes.POINTER(ctypes.c_ubyte))]
    raw = ctypes.create_string_buffer(value)
    source = Blob(len(value), ctypes.cast(raw, ctypes.POINTER(ctypes.c_ubyte)))
    result = Blob()
    library = ctypes.WinDLL('crypt32', use_last_error=True)
    api = library.CryptUnprotectData if decrypt else library.CryptProtectData
    api.argtypes = [ctypes.POINTER(Blob), ctypes.c_void_p if decrypt else wintypes.LPCWSTR,
                    ctypes.POINTER(Blob), ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(Blob)]
    api.restype = wintypes.BOOL
    ok = api(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(result))
    if not ok: raise RuntimeError('Не удалось открыть защищённые календарные данные в этой учётной записи Windows (код ' + str(ctypes.get_last_error()) + ').')
    try: return ctypes.string_at(result.data, result.size)
    finally:
        ctypes.windll.kernel32.LocalFree.argtypes = [ctypes.c_void_p]
        ctypes.windll.kernel32.LocalFree(ctypes.cast(result.data, ctypes.c_void_p))


class GoogleCalendar:
    def __init__(self, root, session=None, cipher=protect, clock=time.time):
        self.root = Path(root); self.clock = clock; self.cipher = cipher
        if session is None:
            import requests
            session = requests
        self.session = session
        self.db_path = self.root / 'telegram-calendar.sqlite3'
        with self.db() as db:
            db.executescript('''CREATE TABLE IF NOT EXISTS calendar_accounts(user TEXT PRIMARY KEY,token BLOB NOT NULL,grant_id TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS calendar_oauth(state_hash TEXT PRIMARY KEY,user TEXT NOT NULL,verifier BLOB NOT NULL,expires REAL NOT NULL);
            CREATE TABLE IF NOT EXISTS calendar_events(user TEXT NOT NULL,operation TEXT NOT NULL,event_id TEXT NOT NULL,payload TEXT NOT NULL,grant_id TEXT,status TEXT NOT NULL,url TEXT,PRIMARY KEY(user,operation));
            CREATE TABLE IF NOT EXISTS calendar_settings(user TEXT PRIMARY KEY,offset TEXT NOT NULL DEFAULT '+03:00',duration INTEGER NOT NULL DEFAULT 60);''')

    def db(self):
        # Closing wrapper to avoid leaking connections from long-running workers.
        from contextlib import contextmanager
        @contextmanager
        def connect():
            db = sqlite3.connect(self.db_path, timeout=20)
            try:
                with db: yield db
            finally: db.close()
        return connect()

    def config(self):
        path = self.root / 'calendar-google-client.json'
        if not path.exists(): return None
        value = json.loads(path.read_text(encoding='utf-8-sig'))
        if not value.get('enabled'): return None
        uri = urlparse(value.get('redirect_uri', ''))
        relay = value.get('relay')
        relay_path = '/webhook/gosha-calendar-oauth-callback'
        expected_path = relay_path if relay else '/calendar/oauth/callback'
        if not value.get('client_id') or not value.get('client_secret') or not uri.hostname or uri.username or uri.password or uri.query or uri.fragment or uri.path != expected_path:
            raise ValueError('Неверная конфигурация подключения Google Calendar.')
        if relay:
            control = urlparse(relay.get('control_url', ''))
            if (uri.scheme != 'https' or control.scheme != 'https' or control.netloc != uri.netloc
                    or control.path != '/webhook/gosha-calendar-control' or control.query or control.fragment
                    or control.username or control.password or len(relay.get('secret', '')) < 40):
                raise ValueError('Неверная конфигурация посредника календаря.')
        if uri.scheme != 'https' and not (uri.scheme == 'http' and uri.hostname in ('127.0.0.1', 'localhost')):
            raise ValueError('Для удалённого подключения календаря нужен HTTPS callback.')
        return value

    def configured(self):
        return self.config() is not None

    def settings(self, user):
        with self.db() as db:
            row = db.execute('SELECT offset,duration FROM calendar_settings WHERE user=?', (str(user),)).fetchone()
        return row or ('+03:00', 60)

    def set_timezone(self, user, offset):
        from calendar_intents import timezone
        timezone(offset)
        with self.db() as db:
            db.execute('INSERT INTO calendar_settings(user,offset) VALUES (?,?) ON CONFLICT(user) DO UPDATE SET offset=excluded.offset', (str(user), offset))

    def account(self, user):
        with self.db() as db:
            return db.execute('SELECT token,grant_id FROM calendar_accounts WHERE user=?', (str(user),)).fetchone()

    def begin(self, user):
        config = self.config()
        if not config: raise ValueError('Автозапись Google ещё не настроена владельцем бота. Пока доступны ссылка и файл события.')
        state, verifier = secrets.token_urlsafe(32), secrets.token_urlsafe(48)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip('=')
        with self.db() as db:
            db.execute('DELETE FROM calendar_oauth WHERE expires<? OR user=?', (self.clock(), str(user)))
            db.execute('INSERT INTO calendar_oauth VALUES (?,?,?,?)', (hashlib.sha256(state.encode()).hexdigest(), str(user), self.cipher(verifier.encode()), self.clock() + 600))
        if config.get('relay'):
            from calendar_relay import register
            register(self, state)
        return 'https://accounts.google.com/o/oauth2/v2/auth?' + urlencode({'client_id': config['client_id'], 'redirect_uri': config['redirect_uri'], 'response_type': 'code', 'scope': SCOPE, 'access_type': 'offline', 'prompt': 'consent', 'state': state, 'code_challenge': challenge, 'code_challenge_method': 'S256'})

    def finish(self, state, code, allowed):
        config = self.config()
        if not config: raise ValueError('Подключение выключено.')
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            key = hashlib.sha256(state.encode()).hexdigest()
            row = db.execute('SELECT user,verifier,expires FROM calendar_oauth WHERE state_hash=?', (key,)).fetchone()
            if not row or row[2] <= self.clock() or not allowed(int(row[0])): raise ValueError('Ссылка подключения недействительна или истекла.')
            db.execute('DELETE FROM calendar_oauth WHERE state_hash=?', (key,))
        body = self.http('POST', 'https://oauth2.googleapis.com/token', data={'client_id': config['client_id'], 'client_secret': config['client_secret'], 'redirect_uri': config['redirect_uri'], 'grant_type': 'authorization_code', 'code': code, 'code_verifier': self.cipher(row[1], decrypt=True).decode()})
        if SCOPE not in body.get('scope', '').split() or not body.get('refresh_token') or not body.get('access_token'):
            raise ValueError('Доступ к календарю не предоставлен. Подключите его заново.')
        body['expires_at'] = self.clock() + int(body.get('expires_in', 3600))
        with self.db() as db:
            db.execute('INSERT OR REPLACE INTO calendar_accounts VALUES (?,?,?)', (row[0], self.cipher(json.dumps(body).encode()), secrets.token_hex(16)))
        return row[0]

    def http(self, method, url, **kwargs):
        try: response = self.session.request(method, url, timeout=(10, 25), allow_redirects=False, **kwargs)
        except Exception as exc: raise RuntimeError('Календарь: соединение не подтверждено (' + type(exc).__name__ + '). Повторная обработка того же задания использует тот же ID события.') from None
        if response.status_code == 409: return {'conflict': True}
        if response.status_code in (400, 401, 403):
            raise ValueError('Google не подтвердил разрешение на календарь. Проверьте подключение: /calendar connect. Событие не объявлено добавленным.')
        if response.status_code not in (200, 201):
            raise RuntimeError('Google Calendar: HTTP ' + str(response.status_code) + '. Запись не подтверждена.')
        try: return response.json()
        except Exception: raise RuntimeError('Google Calendar вернул непонятный ответ.') from None

    def access(self, user):
        row = self.account(user)
        if not row: raise ValueError('Сначала подключите свой календарь: /calendar connect.')
        token = json.loads(self.cipher(row[0], decrypt=True))
        if token.get('expires_at', 0) < self.clock() + 60:
            config = self.config()
            if not config: raise ValueError('Автозапись выключена владельцем бота.')
            fresh = self.http('POST', 'https://oauth2.googleapis.com/token', data={'client_id': config['client_id'], 'client_secret': config['client_secret'], 'refresh_token': token['refresh_token'], 'grant_type': 'refresh_token'})
            if not fresh.get('access_token'): raise ValueError('Подключите календарь заново: /calendar connect.')
            token.update(fresh); token['expires_at'] = self.clock() + int(fresh.get('expires_in', 3600))
            with self.db() as db: db.execute('UPDATE calendar_accounts SET token=? WHERE user=? AND grant_id=?', (self.cipher(json.dumps(token).encode()), str(user), row[1]))
        return token['access_token'], row[1]

    def disconnect(self, user):
        with self.db() as db:
            db.execute('DELETE FROM calendar_accounts WHERE user=?', (str(user),))
            db.execute('DELETE FROM calendar_oauth WHERE user=?', (str(user),))
        # Existing events remain. Google-side consent can also be removed by user.

    def create(self, user, operation, event):
        from calendar_intents import event_id
        user, operation = str(user), str(operation)
        token, grant = self.access(user)
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT event_id,payload,grant_id,status,url FROM calendar_events WHERE user=? AND operation=?', (user, operation)).fetchone()
            if row:
                identifier, payload, old_grant, status, url = row
                if old_grant != grant: raise ValueError('Календарь был переподключён. Для нового календаря отправьте отдельное задание.')
                if status == 'sent': return url
                event = json.loads(payload)
            else:
                identifier = event_id(user, operation)
                db.execute('INSERT INTO calendar_events VALUES (?,?,?,?,?,?,?)', (user, operation, identifier, json.dumps(event, ensure_ascii=False), grant, 'pending', None))
        marker = hashlib.sha256(user.encode()).hexdigest()
        payload = {'id': identifier, 'summary': event['title'], 'start': {'dateTime': event['start']}, 'end': {'dateTime': event['end']}, 'extendedProperties': {'private': {'gosha_owner': marker}}}
        headers = {'Authorization': 'Bearer ' + token}
        base = 'https://www.googleapis.com/calendar/v3/calendars/primary/events'
        result = self.http('POST', base, headers=headers, json=payload)
        if result.get('conflict'): result = self.http('GET', base + '/' + identifier, headers=headers)
        if result.get('id') != identifier or result.get('extendedProperties', {}).get('private', {}).get('gosha_owner') != marker or not result.get('htmlLink'):
            raise RuntimeError('Не удалось подтвердить запись календаря. Повторите то же задание без создания нового.')
        with self.db() as db:
            db.execute("UPDATE calendar_events SET status='sent',url=? WHERE user=? AND operation=?", (result['htmlLink'], user, operation))
        return result['htmlLink']

    def event_record(self, user, operation):
        with self.db() as db:
            return db.execute('SELECT status,url FROM calendar_events WHERE user=? AND operation=?', (str(user), str(operation))).fetchone()


def check_configuration(root):
    gateway = GoogleCalendar(root)
    if gateway.configured():
        if gateway.config().get('relay'):
            import calendar_relay  # Mandatory import before replacing a running bot.
        sample = b'calendar-startup-check-not-a-token'
        if protect(protect(sample), decrypt=True) != sample:
            raise RuntimeError('Calendar token protection preflight failed')
    return gateway.configured()


def start_callback(gateway, allowed):
    """Loopback handler behind a separately configured HTTPS reverse proxy."""
    config = gateway.config()
    if not config: return None
    if config.get('relay'):
        from calendar_relay import start
        return start(gateway, allowed)
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from urllib.parse import parse_qs
    import threading
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args): pass  # Never log OAuth codes or state URLs.
        def do_GET(self):
            parsed = urlparse(self.path)
            if parsed.path != '/calendar/oauth/callback': self.send_error(404); return
            try:
                values = parse_qs(parsed.query, max_num_fields=10)
                state, code = values.get('state', [''])[0], values.get('code', [''])[0]
                if not state or len(state) > 128 or not code or len(code) > 8192: raise ValueError('Invalid callback')
                gateway.finish(state, code, allowed)
                status, message = 200, 'Календарь подключён. Вернитесь в Telegram и отправьте /calendar.'
            except Exception:
                status, message = 400, 'Подключение не подтверждено. Вернитесь в Telegram и повторите /calendar connect.'
            data = ('<!doctype html><meta charset="utf-8"><meta name="referrer" content="no-referrer"><p>' + message + '</p>').encode()
            self.send_response(status); self.send_header('Content-Type', 'text/html; charset=utf-8'); self.send_header('Cache-Control', 'no-store'); self.send_header('Referrer-Policy', 'no-referrer'); self.end_headers(); self.wfile.write(data)
    server = ThreadingHTTPServer(('127.0.0.1', int(config.get('listen_port', 8791))), Handler)
    threading.Thread(target=server.serve_forever, name='calendar-oauth', daemon=True).start()
    return server
