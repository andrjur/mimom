"""Read real Codex reset windows without a model turn; label provisional answers."""
import datetime as dt
import json
from pathlib import Path
import queue
import subprocess
import threading
import time
from reliable_delivery import atomic_json

ROOT = Path(__file__).resolve().parent


class PrimaryDeferred(Exception):
    def __init__(self, due, known):
        self.due, self.known = due, known
        super().__init__('Primary engine waits for quota reset' if known else 'Primary engine availability check scheduled')


def read_limits(timeout=20):
    from runtime_paths import codex_executable
    process = subprocess.Popen([codex_executable(), 'app-server'], stdin=subprocess.PIPE,
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, encoding='utf-8',
        errors='replace', creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    events = queue.Queue()
    def reader():
        try:
            for line in process.stdout:
                try: events.put(json.loads(line))
                except ValueError: pass
        finally: events.put(None)
    thread = threading.Thread(target=reader, daemon=True)
    thread.start()
    deadline = time.monotonic() + timeout
    def send(message):
        process.stdin.write(json.dumps(message) + '\n'); process.stdin.flush()
    def response(identifier):
        while time.monotonic() < deadline:
            event = events.get(timeout=max(.01, deadline - time.monotonic()))
            if event is None: raise RuntimeError('App server exited')
            if event.get('id') == identifier:
                if 'error' in event: raise RuntimeError('Rate limits unavailable')
                return event.get('result', {})
        raise TimeoutError('Rate limits timed out')
    try:
        send({'id': 0, 'method': 'initialize', 'params': {'clientInfo': {'name': 'gosha_quota_reader', 'version': '1.0.0'}}})
        response(0)
        send({'method': 'initialized'})
        send({'id': 1, 'method': 'account/rateLimits/read'})
        result = response(1)
        selected = (result.get('rateLimitsByLimitId') or {}).get('codex') or result.get('rateLimits') or {}
        # Keep only scheduling metadata, never authentication, account IDs or reset credits.
        return {name: {k: window.get(k) for k in ('usedPercent', 'resetsAt', 'windowDurationMins')}
                for name in ('primary', 'secondary') if isinstance((window := selected.get(name)), dict)}
    finally:
        if process.poll() is None: process.terminate()
        try: process.wait(timeout=5)
        except subprocess.TimeoutExpired: process.kill(); process.wait(timeout=5)
        process.stdin.close()
        thread.join(timeout=1)
        if not thread.is_alive(): process.stdout.close()


def reset_plan(snapshot, now=None):
    now = time.time() if now is None else now
    exhausted = []
    for name in ('primary', 'secondary'):
        window = snapshot.get(name) or {}
        used, reset = window.get('usedPercent'), window.get('resetsAt')
        if isinstance(used, (int, float)) and used >= 100 and isinstance(reset, (int, float)) and reset > now:
            exhausted.append(reset)
    if exhausted:
        # Both exhausted windows must reset before the ordinary primary engine can run.
        return max(exhausted) + 30, True
    return now + 900, False


def plan(root=ROOT, now=None, reader=read_limits):
    now = time.time() if now is None else now
    path = Path(root) / 'codex-rate-limits.json'
    try:
        saved = json.loads(path.read_text(encoding='utf-8')) if path.exists() else {}
        if not saved or now - saved.get('observed_at', 0) > 60:
            saved = {'observed_at': now, 'windows': reader()}
            atomic_json(path, saved)
        return reset_plan(saved['windows'], now)
    except Exception:
        # Never invent a reset time from a five-hour or weekly window length.
        return now + 900, False


def known_exhausted(root=ROOT, now=None, reader=read_limits):
    """Use a fresh confirmed limit only; never guess exhaustion on RPC failure."""
    now=time.time() if now is None else now
    path=Path(root)/'codex-rate-limits.json'
    try:
        saved=json.loads(path.read_text(encoding='utf-8')) if path.exists() else {}
        if not saved or now-saved.get('observed_at',0)>60:
            saved={'observed_at':now,'windows':reader()};atomic_json(path,saved)
        return reset_plan(saved['windows'],now)[1]
    except Exception: return False


def reserve_label(due, known, provider='Gonka / Knyazev AI'):
    when = dt.datetime.fromtimestamp(due, dt.timezone(dt.timedelta(hours=3))).strftime('%d.%m %H:%M МСК')
    timing = ('после сброса лимита, не раньше ' + when) if known else (
        'проверю доступность основного движка ' + when + '; точное время сброса пока недоступно')
    return ('РЕЗЕРВНЫЙ ДВИЖОК: '+provider+'. Только текст, без инструментов.\n'
            'Это предварительный ответ. Исходное задание сохранено для Codex: ' + timing + '.\n\n')
