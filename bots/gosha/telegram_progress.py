"""Explicit, audited progress messages for the opted-in owner. No poller or restart.

python work/telegram_progress.py --task-id 277 --key findings --text-file path.txt
Recipient comes from the actual task, never from message text or CLI recipient input.
An uncertain send is never retried automatically.
"""
import argparse,datetime as dt,json,re,sqlite3,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parent
sys.path.insert(0,str(ROOT/'bot-runtime-deps'))
import requests
from media_transport import api_root
from reliable_delivery import atomic_json
from telegram_delivery_log import audit_api

def send(task_id,key,text,invoke=None,root=ROOT):
    root=Path(root)
    if not re.fullmatch(r'[a-z0-9_-]{1,60}',key):raise ValueError('Invalid progress key')
    if not 1<=len(text)<=3500 or '\u2014' in text:raise ValueError('Invalid progress text')
    db=sqlite3.connect(root/'telegram-queue.sqlite3')
    try:row=db.execute('SELECT payload FROM tasks WHERE id=?',(task_id,)).fetchone()
    finally:db.close()
    if not row:raise ValueError('Task not found')
    recipient=json.loads(row[0])[0]
    owner=json.loads((root/'telegram-state.json').read_text(encoding='utf-8')).get('owner')
    if recipient!=owner or recipient!=954230772:raise ValueError('Progress messages not enabled for this recipient')
    job=root/'telegram-jobs'/('queue-'+str(task_id))
    if not job.is_dir():raise ValueError('Job folder not found')
    ledger=job/'progress-delivery.json'
    saved=json.loads(ledger.read_text(encoding='utf-8')) if ledger.exists() else {}
    previous=saved.get(key)
    if previous:
        if previous['status']=='sent':return {'status':'already_sent','message_id':previous['message_id']}
        raise RuntimeError('Previous delivery is uncertain or rejected; inspect the ledger before any new send')
    now=dt.datetime.now(dt.timezone.utc).isoformat()
    saved[key]={'status':'sending','created':now,'recipient':recipient};atomic_json(ledger,saved)
    data={'chat_id':recipient,'text':text,'disable_web_page_preview':True}
    if invoke is None:
        token=(root/'telegram-bot-token.txt').read_text(encoding='utf-8').strip()
        endpoint=api_root(root)+'/bot'+token+'/sendMessage'
        def invoke():
            with requests.post(endpoint,data=data,timeout=45) as response:
                response.raise_for_status();body=response.json()
                if not body.get('ok'):raise RuntimeError('Telegram rejected progress')
                return body['result']
    try:
        result=audit_api('sendMessage',data,invoke)
        if not result.get('message_id'):raise RuntimeError('No confirmed message id')
    except Exception as exc:
        code=getattr(getattr(exc,'response',None),'status_code',None)
        saved[key].update(status='rejected' if code and 400<=code<500 else 'unknown',error=type(exc).__name__)
        atomic_json(ledger,saved)
        raise RuntimeError('Progress delivery not confirmed: '+type(exc).__name__) from None
    saved[key].update(status='sent',message_id=result['message_id']);atomic_json(ledger,saved)
    return {'status':'sent','message_id':result['message_id']}

if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--task-id',type=int,required=True);parser.add_argument('--key',required=True);parser.add_argument('--text-file',type=Path,required=True);args=parser.parse_args()
    try:print(json.dumps(send(args.task_id,args.key,args.text_file.read_text(encoding='utf-8')),ensure_ascii=False))
    except Exception as exc:print(json.dumps({'status':'not_sent','error':type(exc).__name__},ensure_ascii=False));sys.exit(1)
