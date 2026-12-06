"""Check the exact Python environment and preserve startup diagnostics."""
from pathlib import Path
import subprocess
import time

ROOT = Path(__file__).resolve().parent


def preflight(command, cwd=None, env=None):
    checked = subprocess.run([command[0], str(ROOT / 'telegram_bridge.py'), '--check-startup'],
        cwd=cwd or str(ROOT), env=env, capture_output=True, text=True,
        encoding='utf-8', errors='replace', timeout=30,
        creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    log = ROOT / 'telegram-startup.log'
    with log.open('a', encoding='utf-8') as out:
        out.write(time.strftime('%Y-%m-%dT%H:%M:%S') + ' preflight exit=' + str(checked.returncode) + '\n')
        out.write(checked.stdout + checked.stderr)
    if checked.returncode:
        raise RuntimeError('Startup preflight failed. See telegram-startup.log. Running bot was not stopped.')


def launch(command, cwd=None, env=None):
    if (ROOT / 'task-scheduler-enabled.json').exists():
        import json
        import sys
        sys.path.insert(0, str(ROOT / 'bot-maintenance-deps'))
        import psutil
        config = json.loads((ROOT / 'task-scheduler-enabled.json').read_text(encoding='utf-8-sig'))
        task_name = config['task_name']
        # The caller has already verified and stopped the old idle instance.
        # Reset the scheduled action before launching it outside the caller's job.
        options = {'capture_output': True, 'timeout': 20,
                   'creationflags': getattr(subprocess, 'CREATE_NO_WINDOW', 0)}
        subprocess.run(['schtasks.exe', '/End', '/TN', task_name], **options)
        started = subprocess.run(['schtasks.exe', '/Run', '/TN', task_name], **options)
        if started.returncode:
            raise RuntimeError('Windows scheduled task could not start. No child-process fallback was launched.')
        target = (ROOT / 'telegram_bridge.py').resolve()
        for _ in range(30):
            time.sleep(1)
            try:
                pid = int((ROOT / 'telegram-bridge.pid').read_text(encoding='utf-8-sig').strip())
                process = psutil.Process(pid)
                if any(Path(arg).is_absolute() and Path(arg).resolve() == target for arg in process.cmdline()[1:]):
                    return process
            except (OSError, ValueError, psutil.NoSuchProcess):
                pass
        raise RuntimeError('Scheduled task started but the exact bot PID was not confirmed. Check telegram-startup.log.')
    with (ROOT / 'telegram-startup.log').open('ab', buffering=0) as stream:
        child = subprocess.Popen(command, cwd=cwd or str(ROOT), env=env,
            stdin=subprocess.DEVNULL, stdout=stream, stderr=stream,
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0), close_fds=True)
    time.sleep(3)
    if child.poll() is not None:
        raise RuntimeError('Bot exited with code ' + str(child.returncode) + '. See telegram-startup.log.')
    (ROOT / 'telegram-bridge.pid').write_text(str(child.pid), encoding='utf-8')
    return child


if __name__ == '__main__':
    import json
    import sys
    # A dead PID file is not permission to start a competing poller. Verify the
    # exact executable and file path through the maintenance process library.
    sys.path.insert(0, str(ROOT / 'bot-maintenance-deps'))
    import psutil
    if 'codexsandbox' in psutil.Process().username().casefold():
        raise SystemExit('Run recovery from the Huawei Windows account. No bot was started.')
    bridge = (ROOT / 'telegram_bridge.py').resolve()
    matches = []
    for process in psutil.process_iter(['pid', 'name']):
        if (process.info['name'] or '').lower() not in ('python.exe', 'pythonw.exe'):
            continue
        try:
            command = process.cmdline()
            if any(Path(arg).is_absolute() and Path(arg).resolve() == bridge for arg in command[1:]):
                matches.append(process)
            elif any('telegram_bridge.py' in arg for arg in command[1:]):
                raise RuntimeError('Ambiguous bot process path. No process was stopped.')
        except (psutil.NoSuchProcess, psutil.ZombieProcess):
            pass
        # AccessDenied must stop recovery rather than assume there is no bot.
    if len(matches) > 1:
        raise RuntimeError('Multiple bot processes found. No process was stopped.')
    if matches:
        raise SystemExit('A bot process is still running. No second poller was started.')
    command = [sys.executable, str(bridge)]
    preflight(command)
    child = launch(command)
    print('Bot process started: ' + str(child.pid))
    print('Check telegram-polling.log for polling ok and send a test message.')
