"""Restore the existing local polling bot from its native Windows account."""
import datetime
import json
from pathlib import Path
import sys
import time
from urllib.parse import urlparse

ROOT=Path(__file__).resolve().parent
sys.path.insert(0,str(ROOT/'bot-maintenance-deps'))
sys.path.insert(0,str(ROOT/'bot-runtime-deps'))
import psutil
import requests
import apply_bot_update
from media_transport import api_root


def telegram(method, token, data=None):
    try:
        response=requests.post(api_root(ROOT)+'/bot'+token+'/'+method,data=data or {},timeout=20,allow_redirects=False)
    except requests.RequestException as exc:
        raise RuntimeError('Telegram network error: '+type(exc).__name__) from None
    if response.status_code != 200:
        raise RuntimeError('Telegram HTTP '+str(response.status_code))
    payload=response.json()
    if payload.get('ok') is not True:raise RuntimeError('Telegram did not confirm '+method)
    return payload.get('result')


def repair(use_local_polling=False):
    caller=psutil.Process().username()
    if 'codexsandbox' in caller.casefold():
        raise RuntimeError('Run this file from the Huawei Windows account. No bot was stopped.')
    processes=apply_bot_update.find_bot_processes(psutil)
    if processes and processes[0].username().casefold()!=caller.casefold():
        raise RuntimeError('Bot belongs to another account. No bot was stopped.')
    # Validate the exact native runtime before any change to Telegram delivery.
    command=processes[0].cmdline() if processes else [sys.executable,str(ROOT/'telegram_bridge.py')]
    if processes:command[0]=processes[0].exe()
    apply_bot_update.preflight(command, str(ROOT), processes[0].environ() if processes else None)
    token=(ROOT/'telegram-bot-token.txt').read_text(encoding='utf-8').strip()
    status={'time':datetime.datetime.now(datetime.timezone.utc).isoformat(),'account':caller}
    try:
        hook=telegram('getWebhookInfo',token)
        status.update(webhook_configured=bool(hook.get('url')),webhook_host=urlparse(hook.get('url','')).hostname,
                      pending_updates=hook.get('pending_update_count'))
        print('Webhook configured:',status['webhook_configured'])
        print('Pending Telegram updates:',status['pending_updates'])
        if hook.get('url'):
            if not use_local_polling:raise RuntimeError('Webhook is enabled. Local polling requires --use-local-polling.')
            if telegram('deleteWebhook',token,{'drop_pending_updates':'false'}) is not True:
                raise RuntimeError('Webhook removal not confirmed.')
            if telegram('getWebhookInfo',token).get('url'):
                raise RuntimeError('Webhook is still configured. No restart attempted.')
            status['webhook_removed']=True
            print('Local polling restored. Pending messages preserved.')
    except RuntimeError as exc:
        # A network outage must not prevent the requested native-account restart.
        # Other failures, including an unconfirmed webhook mutation, stop here.
        if not str(exc).startswith('Telegram network error:'):raise
        status['network_check']=str(exc)
        print(str(exc))
    start=datetime.datetime.now()
    apply_bot_update.apply(psutil)
    status['restart']='process_started'
    log=ROOT/'telegram-polling.log'
    deadline=time.monotonic()+40
    while time.monotonic()<deadline:
        time.sleep(2)
        lines=log.read_text(encoding='utf-8',errors='replace').splitlines()[-80:] if log.exists() else []
        recent=[line for line in lines if line[:19]>=start.isoformat(timespec='seconds')]
        if any('polling ok' in line for line in recent):
            status['polling']='ok';print('OK: Telegram message receiving restored.');break
        if any('HTTP 409' in line for line in recent):
            status['polling']='conflict_409';print('409 persists: another receiver or a reinstalled webhook still conflicts.');break
    else:status['polling']='not_confirmed';print('Restarted; successful polling not yet confirmed.')
    (ROOT/'telegram-repair-status.json').write_text(json.dumps(status,ensure_ascii=False,indent=2),encoding='utf-8')
    return status


if __name__=='__main__':
    try:repair('--use-local-polling' in sys.argv)
    except Exception as exc:
        # Do not print request objects, URLs containing bot tokens or tracebacks.
        print('Repair stopped:',type(exc).__name__)
        if isinstance(exc,RuntimeError):print(str(exc))
        raise SystemExit(1)
