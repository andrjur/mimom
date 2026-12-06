"""Apply a verified local bot update after the requesting task has been delivered."""
import datetime
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / 'bot-maintenance-deps'))
import psutil
from bot_lifecycle import preflight, launch
import usage_stats

REQUEST_JOB = (sys.argv[sys.argv.index('--job') + 1] if '--job' in sys.argv
               else 'f43aaf0000a047528549a822fc569c41')
STATUS = ROOT / 'telegram-maintenance-status.json'


def status(state, **fields):
    payload = {'time': datetime.datetime.now().isoformat(timespec='seconds'),
               'state': state, 'request_job': REQUEST_JOB, **fields}
    STATUS.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding='utf8')


def normalized(path):
    return os.path.normcase(os.path.abspath(path))


def verify(pid, created=None):
    process = psutil.Process(pid)
    command = process.cmdline()
    target = normalized(ROOT / 'telegram_bridge.py')
    if not any(normalized(arg) == target for arg in command[1:]):
        raise RuntimeError('Bot command does not match the intended file')
    if created is not None and abs(process.create_time() - created) > 0.01:
        raise RuntimeError('Process identity changed')
    if int((ROOT / 'telegram-bridge.pid').read_text(encoding='utf-8-sig').strip()) != pid:
        raise RuntimeError('PID file changed')
    return process


def request_finished():
    for line in (ROOT / 'telegram-events.jsonl').read_text(encoding='utf8').splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if event.get('job') == REQUEST_JOB and event.get('kind') == 'task_end':
            return True
    return False


def main():
    pid = int((ROOT / 'telegram-bridge.pid').read_text(encoding='utf-8-sig').strip())
    process = verify(pid)
    if process.username().casefold() != psutil.Process().username().casefold():
        raise RuntimeError('Restart must run under the same Windows account as the bot. Old bot was not stopped.')
    created = process.create_time()
    command, cwd, environment = process.cmdline(), process.cwd(), process.environ()
    # Validate mandatory imports in the same interpreter before any termination.
    preflight(command, cwd, environment)
    status('waiting_for_current_reply', old_pid=pid)
    if '--check' in sys.argv:
        print('Verified exact bot process and restart environment')
        return
    deadline = time.monotonic() + 1800
    while time.monotonic() < deadline:
        if not request_finished():
            time.sleep(2)
            continue
        db = sqlite3.connect(str(ROOT / 'telegram-queue.sqlite3'), timeout=5)
        try:
            # Freeze new queue claims until the idle bot has exited.
            db.execute('BEGIN IMMEDIATE')
            active = db.execute("SELECT count(*) FROM tasks WHERE status='running'").fetchone()[0]
            if active or usage_stats.notification_inflight(ROOT):
                db.rollback()
            else:
                process = verify(pid, created)
                status('restarting_idle_bot', old_pid=pid)
                process.terminate()
                process.wait(timeout=10)
                db.commit()
                child = launch(command, cwd, environment)
                verify(child.pid)
                status('activated', old_pid=pid, new_pid=child.pid,
                       feature='message_batching_10s')
                print('Bot update activated. New PID: ' + str(child.pid))
                return
        finally:
            db.close()
        time.sleep(2)
    status('timed_out_without_stopping_bot', old_pid=pid)


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        status('not_activated', error_type=type(exc).__name__,
               diagnostic_log='telegram-startup.log')
        if '--check' in sys.argv:
            raise
        raise SystemExit(1)
