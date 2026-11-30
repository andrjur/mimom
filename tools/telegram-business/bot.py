#!/usr/bin/env python3
"""Minimal Telegram Business auto-replies. No message text is logged or stored."""
import hashlib
import hmac
import json
import logging
import os
import sqlite3
import time
import urllib.error
import urllib.request

TOKEN = os.environ.get('TELEGRAM_BOT_TOKEN', '').strip()
RELAY_URL = os.environ.get('TELEGRAM_RELAY_URL', '').strip().rstrip('/')
RELAY_SECRET = os.environ.get('TELEGRAM_RELAY_SECRET', '').strip()
OWNER_ID = os.environ.get('TELEGRAM_BUSINESS_OWNER_ID', '').strip()
DB_PATH = os.environ.get('TELEGRAM_STATE_DB', '/var/lib/indikov-telegram-business/state.sqlite3')
CONFIG = os.environ.get('TELEGRAM_KEYWORDS_FILE', '/etc/indikov-telegram-business-keywords.json')
COOLDOWN_SECONDS = 600
MAX_MESSAGE_AGE = 180
LOG = logging.getLogger('business-bot')

class ApiError(Exception):
    pass

def api(method, params=None):
    data = json.dumps(params or {}, ensure_ascii=False).encode('utf-8')
    headers = {'Content-Type':'application/json'}
    if RELAY_URL:
        if not RELAY_URL.startswith('https://') or len(RELAY_SECRET) < 32:
            raise ApiError('Relay configuration invalid')
        url = RELAY_URL + '/' + method
        headers.update({'X-Bot-Token': TOKEN, 'X-Relay-Secret': RELAY_SECRET})
    else:
        url = 'https://api.telegram.org/bot' + TOKEN + '/' + method
    req = urllib.request.Request(url, data=data, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=40) as res:
            result = json.load(res)
    except (urllib.error.URLError, TimeoutError, OSError, ValueError):
        raise ApiError('Telegram API unavailable') from None
    if not result.get('ok'):
        raise ApiError('Telegram rejected request')
    return result['result']

def open_db(path):
    db = sqlite3.connect(path)
    db.execute('CREATE TABLE IF NOT EXISTS state (key TEXT PRIMARY KEY, value INTEGER NOT NULL)')
    db.execute('CREATE TABLE IF NOT EXISTS handled (key TEXT PRIMARY KEY, seen INTEGER NOT NULL)')
    db.commit()
    return db

def secret_hash(value):
    return hmac.new(TOKEN.encode(), value.encode(), hashlib.sha256).hexdigest()

def select_reply(message, config, now=None):
    """Validate an incoming private message. Never interpret free text as a command."""
    now = int(time.time()) if now is None else now
    if not OWNER_ID or not OWNER_ID.isdigit():
        return None
    if message.get('chat', {}).get('type') != 'private':
        return None
    sender = message.get('from') or {}
    if sender.get('is_bot') or str(sender.get('id', '')) != str(message['chat'].get('id', '')):
        return None
    if str(sender.get('id')) == OWNER_ID or not message.get('business_connection_id'):
        return None
    if message.get('forward_origin') or message.get('forward_date') or message.get('via_bot'):
        return None
    date = message.get('date', 0)
    if not isinstance(date, int) or date < now - MAX_MESSAGE_AGE or date > now + 60:
        return None
    text = message.get('text')
    if not isinstance(text, str):
        return None
    keyword = text.strip().upper()
    reply = config.get(keyword)
    if not isinstance(reply, str) or not reply.strip():
        return None
    return keyword, reply

def reserve(db, update_id, chat_id, keyword, now):
    update_key = secret_hash('update:' + str(update_id))
    cooldown_key = secret_hash('cooldown:' + str(chat_id) + ':' + keyword)
    with db:
        db.execute('DELETE FROM handled WHERE seen < ?', (now - 86400,))
        if db.execute('SELECT 1 FROM handled WHERE key=?', (update_key,)).fetchone():
            return False
        db.execute('INSERT INTO handled VALUES (?,?)', (update_key, now))
        old = db.execute('SELECT seen FROM handled WHERE key=?', (cooldown_key,)).fetchone()
        if old and now - old[0] < COOLDOWN_SECONDS:
            return False
        db.execute('INSERT OR REPLACE INTO handled VALUES (?,?)', (cooldown_key, now))
    return True

def process(update, config, db):
    connection = update.get('business_connection')
    if connection and connection.get('is_enabled'):
        candidate = (connection.get('user') or {}).get('id')
        if not OWNER_ID and isinstance(candidate, int):
            LOG.info('Connected account ID: %s. Set TELEGRAM_BUSINESS_OWNER_ID and restart to activate replies.', candidate)
        return
    msg = update.get('business_message')
    if not isinstance(msg, dict):
        return
    match = select_reply(msg, config)
    if not match:
        return
    connection = api('getBusinessConnection', {'business_connection_id':msg['business_connection_id']})
    if not connection.get('is_enabled') or str((connection.get('user') or {}).get('id','')) != OWNER_ID:
        return
    if not (connection.get('rights') or {}).get('can_reply'):
        LOG.warning('Reply permission is not enabled for the business connection.')
        return
    keyword, reply = match
    if not reserve(db, update['update_id'], msg['chat']['id'], keyword, int(time.time())):
        return
    try:
        api('sendMessage', {'business_connection_id':msg['business_connection_id'],
                            'chat_id':msg['chat']['id'], 'text':reply,
                            'link_preview_options':{'is_disabled':True}})
        LOG.info('Sent a configured automatic reply.')
    except ApiError:
        LOG.warning('Automatic reply could not be sent; it will not be retried to avoid duplicates.')

def main():
    logging.basicConfig(level=logging.INFO, format='%(levelname)s %(message)s')
    if not TOKEN:
        LOG.error('Missing TELEGRAM_BOT_TOKEN.'); return
    if OWNER_ID and not OWNER_ID.isdigit():
        LOG.error('Invalid TELEGRAM_BUSINESS_OWNER_ID.'); return
    with open(CONFIG, encoding='utf-8') as f:
        config = json.load(f)
    if not isinstance(config, dict) or not config:
        LOG.error('Invalid keyword configuration.'); return
    try:
        hook = api('getWebhookInfo')
        if hook.get('url'):
            LOG.error('This bot has an existing webhook. Use a dedicated bot; webhook was not changed.')
            return
        api('getMe')
    except ApiError:
        LOG.error('Bot token validation failed or Telegram is unavailable.'); return
    db = open_db(DB_PATH)
    offset = (db.execute("SELECT value FROM state WHERE key='offset'").fetchone() or [0])[0]
    LOG.info('Started. Reply mode: %s.', 'enabled' if OWNER_ID else 'discovery only')
    while True:
        try:
            updates = api('getUpdates', {'offset':offset, 'timeout':25,
                                        'allowed_updates':['business_connection','business_message']})
            for update in updates:
                try:
                    process(update, config, db)
                except (ApiError, ValueError, TypeError, KeyError, sqlite3.Error):
                    LOG.warning('An update could not be processed.')
                offset = update['update_id'] + 1
                with db:
                    db.execute("INSERT OR REPLACE INTO state(key,value) VALUES('offset',?)", (offset,))
        except (ApiError, OSError, ValueError):
            LOG.warning('Connection interrupted, retrying shortly.')
            time.sleep(10)

if __name__ == '__main__':
    main()
