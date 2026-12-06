"""Limited CRM command client. Credentials never enter model prompts."""
import json
import re
from pathlib import Path
from urllib.request import Request, build_opener, HTTPRedirectHandler
from urllib.error import HTTPError


def matches(text):
    return bool(re.match(r'^/crm(?:@[A-Za-z0-9_]+)?(?:\s|$)', text, re.I)) or text.startswith('/start crm_')


def parse(text):
    if text.startswith('/start crm_'):
        return 'join', {'event_key': text[len('/start crm_'):].strip()}
    body = re.sub(r'^/crm(?:@[A-Za-z0-9_]+)?', '', text, flags=re.I).strip()
    action, _, tail = body.partition(' ')
    action = action.lower() or 'help'; tail = tail.strip()
    if action in ('help', 'status', 'events', 'stop', 'mine', 'deliveries'): return action, {}
    if action == 'registrations':return action, {'event_key':tail}
    if action == 'contacts': return action, {'tag': tail}
    if action in ('join', 'cancel', 'publish','cancel-event'): return action, {'event_key': tail}
    if action == 'confirm': return action, {'campaign_key': tail}
    if action == 'news' and tail.lower() in ('on', 'off'): return action, {'enabled': tail.lower() == 'on'}
    parts = [p.strip() for p in tail.split('|')]
    if action == 'contact' and len(parts) in (3, 4):
        account = parts[0].split()
        if len(account) != 2: raise ValueError('Контакт: /crm contact telegram ID | Имя | теги | заметка')
        return action, dict(channel=account[0], external_id=account[1], display_name=parts[1], tags=parts[2], notes=parts[3] if len(parts) == 4 else '')
    if action == 'event' and len(parts) == 5:
        return action, dict(zip(('event_key','starts_at','title','join_url','details'), parts))
    if action == 'broadcast' and len(parts) >= 2:
        return action, {'tag':parts[0], 'text':' | '.join(parts[1:])}
    raise ValueError('Не понял команду. Справка: /crm help')


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs): return None


def handle(root, user, text, operation, outbox):
    op, data = parse(text)
    return request(root,user,op,data,operation)['text']


def request(root,user,op,data=None,operation='transport'):
    config = json.loads((Path(root)/'private/crm-access.json').read_text(encoding='utf-8'))
    url = config['url']
    if url != 'https://n8n.dewiar.com/webhook/vladimir-crm/control':
        raise ValueError('Адрес CRM не прошёл проверку.')
    message = Request(url, data=json.dumps({'actor':str(user),'op':op,'data':data or {},'request_id':str(operation)}).encode(),
                      headers={'Content-Type':'application/json','X-CRM-Key':config['service_key']}, method='POST')
    try:
        response = build_opener(NoRedirect()).open(message, timeout=90)
    except HTTPError as exc:
        if exc.code != 400: raise RuntimeError('CRM HTTP '+str(exc.code)) from None
        payload = json.loads(exc.read())
        raise ValueError(payload.get('error', 'Команда CRM отклонена.')) from None
    with response: payload = json.loads(response.read())
    if not payload.get('ok'): raise ValueError(payload.get('error','CRM не подтвердила операцию.'))
    return payload
