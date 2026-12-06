"""Apply an idle bot update with captured preflight output and exact PID checks."""
import datetime
import json
import os
from pathlib import Path
import sqlite3
import sys
import traceback

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / 'bot-maintenance-deps'))
from bot_lifecycle import preflight, launch


def find_bot_processes(psutil):
    target = os.path.normcase(str((ROOT / 'telegram_bridge.py').resolve()))
    matches = []
    for process in psutil.process_iter(['pid', 'name']):
        if (process.info['name'] or '').lower() not in ('python.exe', 'pythonw.exe'):
            continue
        try:
            arguments = process.cmdline()
            scripts = [os.path.normcase(str(Path(arg).resolve())) for arg in arguments[1:]
                       if Path(arg).is_absolute()]
            if target in scripts:
                matches.append(process)
            elif any('telegram_bridge.py' in arg for arg in arguments[1:]):
                raise RuntimeError('Ambiguous bot path. No process was stopped.')
        except (psutil.NoSuchProcess, psutil.ZombieProcess):
            continue
        # AccessDenied must block recovery rather than hide a competing poller.
    if len(matches) > 1:
        raise RuntimeError('Multiple bot processes found. No process was stopped.')
    pid_file = ROOT / 'telegram-bridge.pid'
    if not matches and pid_file.exists():
        pid = int(pid_file.read_text(encoding='utf-8-sig').strip())
        try:
            registered = psutil.Process(pid)
            if registered.is_running():
                raise RuntimeError('Registered bot PID is still alive but its path was not verified. No second bot was started.')
        except psutil.NoSuchProcess:
            pass
    return matches


def apply(psutil):
    caller = psutil.Process().username()
    if 'codexsandbox' in caller.casefold():
        raise RuntimeError('Run this update from the Huawei Windows account. A service-account restart can lose the user network environment. No bot was stopped.')
    matches = find_bot_processes(psutil)
    process = matches[0] if matches else None
    if process:
        if process.username().casefold() != caller.casefold():
            raise RuntimeError('Bot belongs to another Windows account. No process was stopped.')
        created = process.create_time()
        command, cwd, environment = process.cmdline(), process.cwd(), process.environ()
        command[0] = process.exe()
    else:
        command, cwd, environment = [sys.executable, str(ROOT / 'telegram_bridge.py')], str(ROOT), None
    preflight(command, cwd, environment)
    if process:
        queue_file = ROOT / 'telegram-queue.sqlite3'
        db = sqlite3.connect('file:' + queue_file.as_posix() + '?mode=rw', uri=True, timeout=5)
        try:
            db.execute('BEGIN IMMEDIATE')
            active = db.execute("SELECT count(*) FROM tasks WHERE status='running'").fetchone()[0]
            if active:
                raise RuntimeError('The bot is executing a task. Wait for its reply, then run this file again.')
            if abs(process.create_time() - created) > 0.01:
                raise RuntimeError('Bot process identity changed. No process was stopped.')
            verified = find_bot_processes(psutil)
            if len(verified) != 1 or verified[0].pid != process.pid:
                raise RuntimeError('Bot process changed during preflight. No process was stopped.')
            process.terminate()
            process.wait(timeout=10)
            db.commit()
        finally:
            db.close()
    child = launch(command, cwd, environment)
    status = {'time': datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=3))).isoformat(timespec='seconds'),
              'state': 'process_started', 'new_pid': child.pid,
              'feature': 'proactive', 'diagnostic_log': 'telegram-startup.log'}
    (ROOT / 'telegram-maintenance-status.json').write_text(json.dumps(status, ensure_ascii=False, indent=2), encoding='utf-8')
    print('Bot process started: ' + str(child.pid))
    print('Send /proactive to Gosha. It must show schedule commands without creating a Codex task.')


if __name__ == '__main__':
    try:
        import psutil
        apply(psutil)
    except Exception as exc:
        with (ROOT / 'telegram-startup.log').open('a', encoding='utf-8') as log:
            log.write('\nUPDATE FAILED\n' + traceback.format_exc() + '\n')
        print(type(exc).__name__ + ': ' + str(exc))
        print('Full diagnostics: ' + str(ROOT / 'telegram-startup.log'))
        raise SystemExit(1)
