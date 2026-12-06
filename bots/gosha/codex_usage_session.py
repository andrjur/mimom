"""Read task-scoped counter differences, never attribute thread totals to a task."""
import json
from pathlib import Path
import re
import time

MARKER = 'Это запрос из Telegram. Все итоговые файлы, которые нужно отправить пользователю, сохраняй только в папку '
KEYS = ('input_tokens', 'output_tokens', 'cached_input_tokens', 'reasoning_output_tokens')


def locate(thread, sessions=None):
    if not isinstance(thread, str) or not re.fullmatch(r'[0-9a-f-]{36}', thread):
        return None
    folder = Path(sessions) if sessions else Path.home() / '.codex/sessions'
    return next((p for p in folder.rglob('*.jsonl') if p.name.endswith(thread+'.jsonl')), None)


def events(path, offset=0, stop=None):
    with path.open('rb') as stream:
        stream.seek(offset)
        while stop is None or stream.tell() < stop:
            line = stream.readline()
            if not line: break
            try: event = json.loads(line)
            except (ValueError, UnicodeError): continue
            if isinstance(event, dict): yield event


def counter(event):
    payload = event.get('payload') or {}
    if event.get('type') != 'event_msg' or payload.get('type') != 'token_count':
        return None
    value = (payload.get('info') or {}).get('total_token_usage')
    return value if isinstance(value, dict) else None


def prepare(thread, sessions=None):
    result = {'thread': thread, 'prepared': time.time(), 'path': None, 'offset': 0,
              'baseline': None, 'model': 'unknown'}
    path = locate(thread, sessions)
    if path is None: return result
    result['path'] = path
    result['offset'] = path.stat().st_size
    # Seek near the end. A partial first JSON line is ignored by events().
    for event in events(path, max(0, result['offset']-2*1024*1024), result['offset']):
        value = counter(event)
        if value is not None: result['baseline'] = value
        if event.get('type') == 'turn_context':
            result['model'] = (event.get('payload') or {}).get('model', 'unknown')
    return result


def extract(path, root, job, offset, baseline, model='unknown'):
    target = str((Path(root)/'telegram-jobs'/job/'output').resolve()).replace('\\', '/')
    active, observed, latest, candidate = False, False, baseline, None
    for event in events(path, offset):
        payload = event.get('payload') or {}
        if event.get('type') == 'turn_context': model = payload.get('model', model)
        if event.get('type') == 'response_item' and payload.get('role') == 'user':
            text = '\n'.join(c.get('text', '') for c in payload.get('content', []) if c.get('type') == 'input_text')
            requested = text.split(MARKER, 1)[1].split('. Не сохраняй', 1)[0].replace('\\', '/') if MARKER in text else None
            active, observed = requested == target, False
            baseline = latest
        value = counter(event)
        if value is not None:
            latest = value
            if active: observed = True
        if event.get('type') == 'event_msg' and payload.get('type') == 'task_complete' and active:
            if observed and baseline is not None and latest is not None:
                delta = {}
                for key in KEYS:
                    before, after = baseline.get(key), latest.get(key)
                    delta[key] = after-before if (isinstance(before, int) and not isinstance(before, bool)
                        and isinstance(after, int) and not isinstance(after, bool) and after >= before >= 0) else None
                if delta['input_tokens'] is not None and delta['output_tokens'] is not None:
                    delta['total_tokens'] = delta['input_tokens'] + delta['output_tokens']
                    candidate = (delta, model)
            active = False
    return candidate


def measured(root, job, output, snapshot, sessions=None):
    output = output.decode('utf-8', errors='replace') if isinstance(output, bytes) else (output or '')
    thread = None
    for line in output.splitlines():
        try: event = json.loads(line)
        except ValueError: continue
        if isinstance(event, dict) and event.get('type') == 'thread.started': thread = event.get('thread_id')
    if snapshot['thread']:
        if thread not in (None, snapshot['thread']): return None
        path, baseline = snapshot['path'], snapshot['baseline']
        if path is None or baseline is None or path.stat().st_size < snapshot['offset']: return None
        return extract(path, root, job, snapshot['offset'], baseline, snapshot['model'])
    path = locate(thread, sessions)
    # Only a genuinely new session may start at zero. Never assume a resumed
    # or unlocatable session has zero historical usage.
    if path is None or path.stat().st_ctime < snapshot['prepared']-2: return None
    return extract(path, root, job, 0, {key: 0 for key in KEYS})


def observable_actions(root, job, output, snapshot, sessions=None):
    """Whitelist public tool names and flags; ignore reasoning and message text."""
    path = snapshot.get('path')
    if path is None:
        for line in (output or '').splitlines():
            try: item = json.loads(line)
            except ValueError: continue
            if item.get('type') == 'thread.started': path = locate(item.get('thread_id'), sessions)
    if path is None: return None
    target = str((Path(root)/'telegram-jobs'/job/'output').resolve()).replace('\\','/')
    active = False
    actions = {'tool_calls':0, 'wait_calls':0, 'short_wait_calls':0}
    for event in events(path, snapshot.get('offset',0)):
        payload = event.get('payload') or {}
        if event.get('type') == 'response_item' and payload.get('role') == 'user':
            text = '\n'.join(c.get('text','') for c in payload.get('content',[]) if c.get('type')=='input_text')
            requested = text.split(MARKER,1)[1].split('. Не сохраняй',1)[0].replace('\\','/') if MARKER in text else None
            active = requested == target
        if not active: continue
        if event.get('type') == 'response_item' and payload.get('type') in ('function_call','custom_tool_call'):
            actions['tool_calls'] += 1
            name = payload.get('name','').split('.')[-1]
            args = payload.get('arguments',payload.get('input',''))
            if not isinstance(args,str): args = ''
            if name == 'wait':
                actions['wait_calls'] += 1
                try:
                    delay = json.loads(args).get('yield_time_ms')
                    if type(delay) is int and delay <= 1000: actions['short_wait_calls'] += 1
                except (ValueError,TypeError,AttributeError): pass
            for flag, needle in (('image_generation','tools.image_gen__imagegen'),('image_view','tools.view_image'),
                                 ('web','tools.web__run'),('file_edit','tools.apply_patch')):
                if needle in args: actions[flag] = True
            if 'SKILL.md' in args and ('Get-Content' in args or 'read_text' in args): actions['skill_read'] = True
        if event.get('type') == 'event_msg' and payload.get('type') == 'task_complete': return actions
    return None
