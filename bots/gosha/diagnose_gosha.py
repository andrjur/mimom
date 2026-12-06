"""Read-only native-account diagnostic. Never consumes Telegram updates."""
import datetime
import json
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
from urllib.parse import urlparse

ROOT=Path(__file__).resolve().parent
sys.path.insert(0,str(ROOT/'bot-maintenance-deps'))
sys.path.insert(0,str(ROOT/'bot-runtime-deps'))
import psutil
import requests
from media_transport import api_root


def diagnose():
    result={'time':datetime.datetime.now(datetime.timezone.utc).isoformat(),'account':psutil.Process().username(),'processes':[]}
    token=(ROOT/'telegram-bot-token.txt').read_text(encoding='utf-8').strip()
    def redact(value):
        return re.sub(r'[0-9]{6,}:[A-Za-z0-9_-]{20,}','[BOT_TOKEN]',str(value).replace(token,'[BOT_TOKEN]'))
    for process in psutil.process_iter(['pid','name']):
        if 'python' not in (process.info['name'] or '').lower():continue
        try:
            args=process.cmdline()
            if any('telegram_bridge.py' in a for a in args):
                result['processes'].append({'pid':process.pid,'account':process.username(),'exe':process.exe(),
                    'started_utc':datetime.datetime.fromtimestamp(process.create_time(),datetime.timezone.utc).isoformat()})
        except (psutil.AccessDenied,psutil.NoSuchProcess):pass
    script="""$ErrorActionPreference='Stop'
$t=Get-ScheduledTask -TaskName 'Gosha Telegram Bot'
$i=Get-ScheduledTaskInfo -TaskName 'Gosha Telegram Bot'
[pscustomobject]@{State=[string]$t.State;User=$t.Principal.UserId;LogonType=[string]$t.Principal.LogonType;Triggers=@($t.Triggers|ForEach-Object{$_.CimClass.CimClassName});RestartCount=$t.Settings.RestartCount;RestartInterval=$t.Settings.RestartInterval;ExecutionTimeLimit=$t.Settings.ExecutionTimeLimit;LastRunTime=$i.LastRunTime.ToString('s');LastTaskResult=$i.LastTaskResult;Actions=@($t.Actions|Select-Object Execute,Arguments,WorkingDirectory)}|ConvertTo-Json -Depth 5 -Compress
"""
    try:
        checked=subprocess.run(['powershell.exe','-NoProfile','-Command',script],capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=20,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        result['autostart']=json.loads(checked.stdout) if checked.returncode==0 else {'error':'Task query denied or failed','exit_code':checked.returncode}
    except Exception as exc:result['autostart']={'error':type(exc).__name__}
    try:
        response=requests.post(api_root(ROOT)+'/bot'+token+'/getWebhookInfo',timeout=15,allow_redirects=False)
        if response.status_code==200:
            payload=response.json()
            if not payload.get('ok'):raise ValueError('Unconfirmed response')
            info=payload['result'];result['telegram']={'webhook_configured':bool(info.get('url')),
                'webhook_host':urlparse(info.get('url','')).hostname,'pending_updates':info.get('pending_update_count')}
        else:result['telegram']={'http_status':response.status_code}
    except Exception as exc:result['telegram']={'error':type(exc).__name__}
    with sqlite3.connect('file:'+(ROOT/'telegram-queue.sqlite3').as_posix()+'?mode=ro',uri=True) as db:
        result['queue']=dict(db.execute('SELECT status,count(*) FROM tasks GROUP BY status'))
        result['recent_tasks']=[dict(id=r[0],status=r[1],attempts=r[2],last_error=redact(r[3])) for r in db.execute('SELECT id,status,attempts,last_error FROM tasks ORDER BY id DESC LIMIT 5')]
    result['recent_polling']=[redact(line) for line in (ROOT/'telegram-polling.log').read_text(encoding='utf-8',errors='replace').splitlines()[-15:]]
    output=ROOT.parent/'outputs/gosha-diagnostics.json'
    output.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(result,ensure_ascii=False,indent=2))
    print('Saved:',output)


if __name__=='__main__':
    try:diagnose()
    except Exception as exc:
        print('Diagnostic stopped:',type(exc).__name__)
        raise SystemExit(1)
