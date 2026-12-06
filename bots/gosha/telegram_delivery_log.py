"""Outgoing API audit, without credentials or raw exception URLs."""
import datetime
import json
from pathlib import Path
import threading

ROOT = Path(__file__).resolve().parent
LOCK = threading.RLock()


def record_delivery(method, status, chat=None, message_id=None, error=None, request_id=None, text=None):
    timestamp = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=3))).isoformat(timespec='seconds')
    event = {'time': timestamp, 'method': method, 'status': status}
    for key, value in dict(chat_id=chat, message_id=message_id, error=error,
                           request_id=request_id).items():
        if value is not None: event[key] = value
    # Store no arbitrary message content, since it can contain credentials.
    if text is not None: event['text_length'] = len(text)
    with LOCK:
        with (ROOT / 'telegram-outgoing.jsonl').open('a', encoding='utf-8') as out:
            out.write(json.dumps(event, ensure_ascii=False) + '\n')
        line = timestamp + ' outgoing ' + method + ' status=' + status
        if request_id: line += ' request_id=' + request_id
        if message_id is not None: line += ' message_id=' + str(message_id)
        if error: line += ' error=' + error
        with (ROOT / 'telegram-polling.log').open('a', encoding='utf-8') as log:
            log.write(line + '\n')


def audit_api(method, data, invoke):
    if not method.startswith(('send', 'edit')):
        return invoke()
    import uuid
    request_id = uuid.uuid4().hex[:12]
    def audit(status, **kw):
        try:
            record_delivery(method, status, chat=data.get('chat_id'), request_id=request_id,
                            text=data.get('text'), **kw)
        except OSError:
            pass  # Audit failure must not duplicate or suppress a delivery.
    audit('attempt')
    try:
        result = invoke()
    except Exception as exc:
        code = getattr(getattr(exc, 'response', None), 'status_code', None)
        reason = getattr(exc, 'reason', None)
        audit('rejected' if code and 400 <= code < 500 else 'unconfirmed',
              error=type(exc).__name__ + ('/' + type(reason).__name__ if reason else '') + (' HTTP ' + str(code) if code else ''))
        raise
    audit('sent', message_id=result.get('message_id') if isinstance(result, dict) else None)
    return result
