import base64,datetime,hashlib,json,os,pathlib,re,shutil,subprocess,sys,time
print('SSH connected. Reading configuration.',flush=True)
payload=json.loads(sys.stdin.readline())
allowed={'main.mjs','dialog.mjs','store.mjs','ai.mjs','telegram.mjs'}
if set(payload['files'])!=allowed:raise SystemExit('Unexpected package files')
node=shutil.which('node')
if not node or node.startswith('/root/') or int(subprocess.check_output([node,'--version']).decode().strip().lstrip('v').split('.')[0])<18:raise SystemExit('Node.js >=18 in /usr/bin or /usr/local/bin is required. No settings changed.')
if not re.fullmatch(r'\d+:[A-Za-z0-9_-]{20,}',payload['token']):raise SystemExit('Invalid token format')

import urllib.request,urllib.error,urllib.parse
TELEGRAM_PROXY='http://127.0.0.1:18081'
# Telegram must use the existing private outbound proxy; model APIs stay direct.
subprocess.run([node,'-e',"const u=require('undici');if(!u.ProxyAgent||!u.fetch)process.exit(1)"],check=True,stdout=subprocess.DEVNULL)

def request_json(url,body=None,headers=None):
 try:
  req=urllib.request.Request(url,data=json.dumps(body).encode() if body is not None else None,headers={'Content-Type':'application/json',**(headers or {})})
  proxy={'https':TELEGRAM_PROXY} if urllib.parse.urlsplit(url).hostname=='api.telegram.org' else {}
  opener=urllib.request.build_opener(urllib.request.ProxyHandler(proxy))
  with opener.open(req,timeout=25) as r:return json.load(r)
 except urllib.error.HTTPError as e:raise SystemExit('Provider HTTP '+str(e.code)+'. Check key, model or balance; no configuration changed.')
 except Exception:raise SystemExit('Provider connection failed from RUVDS. No configuration changed; credentials not printed.')
telegram='https://api.telegram.org/bot'+payload['token']+'/'
print('Checking Telegram identity through existing private proxy (up to 25 seconds).',flush=True)
me=request_json(telegram+'getMe')
if not me.get('ok') or me.get('result',{}).get('username','').lower()!='engineer_sys_bot':raise SystemExit('Wrong bot token. No configuration changed.')
print('Checking Telegram webhook.',flush=True)
info=request_json(telegram+'getWebhookInfo')
if not info.get('ok') or info.get('result',{}).get('url'):raise SystemExit('Existing webhook or Telegram error. Nothing replaced.')
print('Telegram identity verified on RUVDS.',flush=True)
reserve_models=list(dict.fromkeys([payload.get('fallbackModel',''),*payload.get('fallbackModels','qwen/qwen3.8-flash,qwen/qwen3.8-omni-flash').split(',')]))[:3]
if payload.get('fallbackEndpoint'):
 if payload['fallbackEndpoint']!='https://rus-gpt.com/api/v1/chat/completions':raise SystemExit('Unsupported reserve endpoint; no configuration changed.')
 print('Checking reserve model prices.',flush=True)
 catalog=request_json('https://rus-gpt.com/api/v1/models').get('data',[])
 for model_id in reserve_models:
  m=next((m for m in catalog if m.get('id')==model_id),{});p=m.get('pricing',{});units=p.get('units',{})
  if not (p.get('currency')=='RUB' and units.get('input')=='mtok' and units.get('output')=='mtok' and all(isinstance(p.get(k),(float,int)) and 0<=p[k]<=100 for k in ('input','output')) and 'text' in m.get('output_types',[])):raise SystemExit('Reserve price or model validation failed for '+model_id+'. No configuration changed.')
 print('Reserve catalog verified: input and output each <=100 RUB per million tokens.',flush=True)
for title,ep,model,keyname in [('Gonka','aiEndpoint','aiModel','aiKey'),('Rus-GPT','fallbackEndpoint','fallbackModel','fallbackKey')]:
 if not payload.get(ep):continue
 if not payload[ep].startswith('https://'):raise SystemExit('HTTPS provider endpoint required')
 print('Testing '+title+' (up to 25 seconds).',flush=True)
 answer=request_json(payload[ep],{'model':payload[model],'max_tokens':256,**({'enable_thinking':False} if title=='Gonka' else {}),'messages':[{'role':'user','content':'Reply with the single word OK. This is a technical connection test.'}]},{'Authorization':'Bearer '+payload[keyname]})
 content=answer.get('choices',[{}])[0].get('message',{}).get('content','')
 if not content:raise SystemExit(title+' returned no answer. Check selected model. No configuration changed.')
 print(title+' test passed on RUVDS.',flush=True)

root=pathlib.Path('/opt/indikov-engineer');root.mkdir(mode=0o755,exist_ok=True)
release=root/('release-'+datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%S'))
release.mkdir(mode=0o755)
for name,item in payload['files'].items():
 data=base64.b64decode(item['data'])
 if hashlib.sha256(data).hexdigest()!=item['sha256']:raise SystemExit('Package checksum mismatch')
 target=release/name;target.write_bytes(data);target.chmod(0o644)
 subprocess.run([node,'--check',str(target)],check=True,stdout=subprocess.DEVNULL)
config=pathlib.Path('/etc/indikov');config.mkdir(mode=0o700,exist_ok=True)
env=config/'engineer.env';values={}
if env.exists():
 for line in env.read_text().splitlines():
  if '=' in line and not line.startswith('#'):
   k,v=line.split('=',1)
   try:values[k]=json.loads(v)
   except:values[k]=v
values['ENGINEER_TELEGRAM_BOT_TOKEN']=payload['token']
values['ENGINEER_TELEGRAM_PROXY']=TELEGRAM_PROXY
values.setdefault('ENGINEER_SESSION_SECRET',os.urandom(32).hex())
if not re.fullmatch('[a-fA-F0-9]{64}',values['ENGINEER_SESSION_SECRET']):raise SystemExit('Existing state key has invalid format; not replaced')
if payload.get('aiEndpoint'):
 if not payload['aiEndpoint'].startswith('https://'):raise SystemExit('AI endpoint must use HTTPS')
 values.update(ENGINEER_AI_ENDPOINT=payload['aiEndpoint'],ENGINEER_AI_MODEL=payload['aiModel'],ENGINEER_AI_KEY=payload['aiKey'])
if payload.get('fallbackEndpoint'):
 if not payload['fallbackEndpoint'].startswith('https://'):raise SystemExit('Fallback endpoint must use HTTPS')
 values.update(ENGINEER_AI_FALLBACK_ENDPOINT=payload['fallbackEndpoint'],ENGINEER_AI_FALLBACK_MODEL=payload['fallbackModel'],ENGINEER_AI_FALLBACK_KEY=payload['fallbackKey'],ENGINEER_AI_FALLBACK_MODELS=','.join(reserve_models[1:]))
# Atomic secret installation, no token is sent to stdout or command arguments.
tmp=config/'engineer.env.new';fd=os.open(str(tmp),os.O_WRONLY|os.O_CREAT|os.O_TRUNC,0o600)
with os.fdopen(fd,'w') as f:
 for k,v in values.items():f.write(k+'='+json.dumps(v,ensure_ascii=True)+'\n')
os.chmod(tmp,0o600);os.replace(tmp,env)
unit=pathlib.Path('/etc/systemd/system/indikov-engineer.service')
old=unit.read_text() if unit.exists() else None
unit.write_text('[Unit]\nDescription=Indikov engineer private Telegram bot\nAfter=network-online.target indikov-bot-proxy.service\nRequires=indikov-bot-proxy.service\nWants=network-online.target\n\n[Service]\nType=simple\nDynamicUser=yes\nStateDirectory=indikov-engineer\nStateDirectoryMode=0700\nUMask=0077\nEnvironmentFile=/etc/indikov/engineer.env\nExecStart='+node+' '+str(release/'main.mjs')+'\nRestart=on-failure\nRestartPreventExitStatus=78\nRestartSec=10\nNoNewPrivileges=yes\nPrivateTmp=yes\nProtectSystem=strict\nProtectHome=yes\nRestrictAddressFamilies=AF_INET AF_INET6 AF_UNIX\n\n[Install]\nWantedBy=multi-user.target\n')
if old:(release/'previous-service.txt').write_text(old)
subprocess.run(['systemctl','daemon-reload'],check=True)
subprocess.run(['systemctl','enable','--now','indikov-engineer.service'],check=True,stdout=subprocess.DEVNULL)
subprocess.run(['systemctl','restart','indikov-engineer.service'],check=True)
time.sleep(5)
active=subprocess.run(['systemctl','is-active','--quiet','indikov-engineer.service']).returncode==0
if not active:
 if old:
  unit.write_text(old);subprocess.run(['systemctl','daemon-reload']);subprocess.run(['systemctl','restart','indikov-engineer.service'])
 raise SystemExit('Bot did not stay active. No Telegram credentials printed. Check service configuration.')
print('Installed and active: indikov-engineer.service. Open @engineer_sys_bot and send /start. End-to-end user test still required.')
