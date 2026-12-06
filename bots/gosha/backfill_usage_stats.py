"""One-time numerical recovery from bot-specific Codex sessions, never raw copies."""
import hashlib
import json
from pathlib import Path
import re
import usage_stats as stats

ROOT = Path(__file__).resolve().parent
MARKER = 'Это запрос из Telegram. Все итоговые файлы, которые нужно отправить пользователю, сохраняй только в папку '


def import_helpers(root, jobs):
    mapping = {}
    for path in (root / 'telegram-jobs').glob('*/gonka-agents/*.json'):
        job = path.parent.parent.name
        if job in jobs: mapping.setdefault(path.stem, set()).add(job)
    path = root / 'telegram-gonka-agents.jsonl'
    if not path.is_file(): return 0
    count = 0
    for line in path.read_text(encoding='utf-8').splitlines():
        try: e = json.loads(line)
        except ValueError: continue
        candidates = mapping.get(e.get('fingerprint'), set())
        when = stats.stamp(e.get('time'))
        if e.get('status') != 'completed' or len(candidates) != 1 or when is None: continue
        job = next(iter(candidates))
        if str(e.get('user')) != jobs[job]: continue
        key = hashlib.sha256(f'helper-log:{job}:{when}:{e.get("fingerprint")}'.encode()).hexdigest()
        with stats.db(root) as con:
            if con.execute('SELECT 1 FROM calls WHERE id=?', (key,)).fetchone(): continue
        stats.record_call(root, job, jobs[job], 'gonka-helper', e.get('model','unknown'), e.get('usage'),
                          e.get('elapsed_ms',0)/1000, source='helper-log', call_id=key, created=when)
        count += 1
    return count


def scan_session(path, root, jobs, repair=False):
    latest, active, baseline, model, observed, count = None, None, None, 'cli-default', None, 0
    def save(ended):
        nonlocal count
        if not active or not baseline or not latest: return
        values = {key: latest[key]-baseline[key] if latest[key] is not None and baseline[key] is not None and latest[key] >= baseline[key] else None for key in stats.FIELDS}
        if values['input_tokens'] is None or values['output_tokens'] is None: return
        if values['input_tokens'] + values['output_tokens'] == 0: return
        values['total_tokens'] = values['input_tokens'] + values['output_tokens']
        key = hashlib.sha256(f'session:{path.name}:{active}:{observed}'.encode()).hexdigest()
        with stats.db(root) as con:
            live = con.execute("SELECT * FROM calls WHERE job=? AND source IN ('cli','session-delta-live','session-delta-corrected')", (active,)).fetchall()
            if live:
                # Only a single matching legacy invocation can be repaired from
                # this exact request boundary. Keep the original numerical row.
                if (repair and len(live) == 1 and live[0]['source'] == 'cli'
                        and abs(live[0]['created']-ended) < 120):
                    con.execute('CREATE TABLE IF NOT EXISTS corrections(id TEXT PRIMARY KEY,recorded REAL,before_json TEXT,after_json TEXT)')
                    con.execute('INSERT OR IGNORE INTO corrections VALUES (?,?,?,?)',
                        (live[0]['id'], ended, json.dumps(dict(live[0])), json.dumps(values)))
                    con.execute('UPDATE calls SET model=?,input_tokens=?,output_tokens=?,cached_tokens=?,reasoning_tokens=?,total_tokens=?,source=? WHERE id=?',
                        (model, *(values[f] for f in stats.FIELDS), 'session-delta-corrected', live[0]['id']))
                    count += 1
                return
            old = con.execute('SELECT * FROM calls WHERE id=?', (key,)).fetchone()
            if old and repair and all(old[f] == values[f] for f in ('input_tokens', 'output_tokens', 'total_tokens')):
                con.execute('UPDATE calls SET cached_tokens=?,reasoning_tokens=? WHERE id=?',
                    (values['cached_tokens'], values['reasoning_tokens'], key))
        if old: return
        stats.record_call(root, active, jobs[active], 'codex', model, values, source='session-delta', call_id=key, created=ended)
        count += 1
    with path.open(encoding='utf-8') as stream:
        for line in stream:
            try: event = json.loads(line)
            except ValueError: continue
            payload = event.get('payload') or {}
            when = stats.stamp(event.get('timestamp'))
            if event.get('type') == 'turn_context':
                candidate = payload.get('model')
                if isinstance(candidate, str): model = stats.identifier(candidate)
            if event.get('type') == 'response_item' and payload.get('role') == 'user':
                active, baseline = None, None
                text = '\n'.join(c.get('text', '') for c in payload.get('content', []) if c.get('type') == 'input_text')
                if MARKER not in text: continue
                target = text.split(MARKER, 1)[1].split('. Не сохраняй', 1)[0].replace('\\', '/')
                match = re.fullmatch(re.escape(str(root.resolve()).replace('\\','/')) + r'/telegram-jobs/(queue-\d+)/output', target)
                if match and match[1] in jobs and when is not None:
                    active, baseline, observed = match[1], latest.copy() if latest else None, when
            if event.get('type') != 'event_msg': continue
            if payload.get('type') == 'token_count':
                usage = (payload.get('info') or {}).get('total_token_usage')
                if isinstance(usage, dict): latest = stats.normalize(usage)
            if payload.get('type') == 'task_complete':
                if when is not None: save(when)
                active, baseline = None, None
    return count


def main(root=ROOT, sessions=None, repair=False):
    root = Path(root)
    durations = stats.import_durations(root)
    jobs = {}
    events = root / 'telegram-events.jsonl'
    if events.exists():
        for line in events.read_text(encoding='utf-8').splitlines():
            try: e = json.loads(line)
            except ValueError: continue
            if e.get('kind') == 'task_start' and e.get('job') and e.get('user') is not None:
                jobs[e['job']] = str(e['user'])
    state = json.loads((root / 'telegram-state.json').read_text(encoding='utf-8'))
    # Only session ids already attached to these bot profiles, never arbitrary chats.
    threads = {p.get('thread') for p in state.get('profiles', {}).values() if isinstance(p, dict) and p.get('thread')}
    if state.get('thread'): threads.add(state['thread'])
    threads = {t for t in threads if isinstance(t, str) and re.fullmatch(r'[0-9a-f-]{36}', t)}
    session_root = Path(sessions) if sessions else Path.home() / '.codex/sessions'
    count = 0
    if session_root.exists():
        for path in session_root.rglob('*.jsonl'):
            if any(path.name.endswith(t+'.jsonl') for t in threads):
                count += scan_session(path, root, jobs, repair=repair)
    return {'historical_attempts_added': durations, 'usage_records_added': count,
            'helper_usage_records_added': import_helpers(root, jobs)}


if __name__ == '__main__':
    import sys
    print(json.dumps(main(repair='--repair' in sys.argv)))
