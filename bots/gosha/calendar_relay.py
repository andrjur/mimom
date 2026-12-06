"""Outbound-only OAuth relay. Google refresh tokens never go to the relay."""
import hashlib
import threading


def request(gateway, action, **values):
    relay = gateway.config()['relay']
    try:
        if action not in ('register', 'poll', 'ack'):
            raise ValueError('Unknown relay operation')
        response = gateway.session.request('POST', relay['control_url'] + '/' + action,
            headers={'Authorization': 'Bearer ' + relay['secret']},
            json={'action': action, **values}, timeout=(10, 20), allow_redirects=False)
        if response.status_code != 200:
            raise RuntimeError('Relay unavailable')
        value = response.json()
        if not isinstance(value, dict) or value.get('ok') is not True:
            raise RuntimeError('Relay rejected request')
        return value
    except Exception:
        # Never include response bodies, secrets, codes, or request URLs in logs.
        raise RuntimeError('Посредник календаря пока недоступен. Повторите /calendar connect позже.') from None


def table(gateway):
    with gateway.db() as db:
        db.execute('CREATE TABLE IF NOT EXISTS calendar_relay_pending(state_hash TEXT PRIMARY KEY,state BLOB NOT NULL)')


def register(gateway, state):
    table(gateway)
    key = hashlib.sha256(state.encode()).hexdigest()
    request(gateway, 'register', state=state)
    with gateway.db() as db:
        db.execute('INSERT OR REPLACE INTO calendar_relay_pending VALUES (?,?)', (key, gateway.cipher(state.encode())))


def poll_once(gateway, allowed):
    table(gateway)
    with gateway.db() as db:
        db.execute('DELETE FROM calendar_relay_pending WHERE state_hash NOT IN (SELECT state_hash FROM calendar_oauth WHERE expires>?)', (gateway.clock(),))
        rows = db.execute('SELECT r.state_hash,r.state,o.user FROM calendar_relay_pending r JOIN calendar_oauth o ON r.state_hash=o.state_hash').fetchall()
    for key, encrypted, user in rows:
        state = gateway.cipher(encrypted, decrypt=True).decode()
        value = request(gateway, 'poll', state=state)
        if value.get('status') != 'received':
            continue
        code = value.get('code')
        if not isinstance(code, str) or not code or len(code) > 8192:
            raise RuntimeError('Неверный ответ посредника календаря.')
        try:
            gateway.finish(state, code, allowed)
        except ValueError:
            # Invalid, expired, revoked or consumed states cannot be replayed.
            request(gateway, 'ack', state=state)
            with gateway.db() as db:
                db.execute('DELETE FROM calendar_relay_pending WHERE state_hash=?', (key,))
            continue
        request(gateway, 'ack', state=state)
        with gateway.db() as db:
            db.execute('DELETE FROM calendar_relay_pending WHERE state_hash=?', (key,))


def start(gateway, allowed):
    stop = threading.Event()
    def worker():
        while not stop.is_set():
            try:
                poll_once(gateway, allowed)
            except Exception:
                pass  # Pending requests remain; no credential-bearing logs.
            stop.wait(5)
    thread = threading.Thread(target=worker, name='calendar-oauth-relay', daemon=True)
    thread.start()
    return stop
