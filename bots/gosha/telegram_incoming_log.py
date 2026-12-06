"""Audit incoming sender metadata before authorization, without message bodies."""
from bot_log_report import record


def audit_incoming(update, is_authorized):
    callback = update.get('callback_query')
    item = callback or update.get('message') or {}
    sender = item.get('from') or {}
    if not sender.get('id'):
        return
    message = (callback.get('message') or {}) if callback else item
    chat = message.get('chat') or {}
    name = ' '.join(str(sender.get(key) or '') for key in ('first_name', 'last_name'))
    name = ' '.join(name.split())[:256]
    username = str(sender.get('username') or '')[:64]
    media = next((key for key in ('photo', 'voice', 'video_note', 'video', 'audio', 'document')
                  if key in message), 'text')
    try:
        record('message_received', user=str(sender['id']), name=name,
               username=username, access_allowed=bool(is_authorized(sender['id'])),
               chat_type=chat.get('type', 'unknown'), update_id=update.get('update_id'),
               message_id=message.get('message_id'),
               incoming_type='callback' if callback else media)
    except Exception:
        # An audit failure must not consume or interrupt the user's message.
        pass
