"""Build and deploy CRM workflows using native data tables, no owner API key in workflows."""
import json
from pathlib import Path
import secrets
import sys
import uuid

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / 'bot-runtime-deps'))
import requests

ADMIN = json.loads((ROOT / 'private/n8n-access.json').read_text(encoding='utf-8'))
BASE = ADMIN['base_url']
HEADERS = {'X-N8N-API-KEY': ADMIN['api_key']}
STATE = ROOT / 'private/crm-access.json'
PROJECT = 'lc5mk89TXBNUmnwc'
SCHEMAS = {
    'contacts': dict.fromkeys(['contact_key','channel','external_id','display_name','tags','notes','consent_status','consent_record','opt_out','marketing_consent'], 'string'),
    'events': dict.fromkeys(['event_key','title','starts_at','join_url','details','place','timezone','status'], 'string'),
    'registrations': dict.fromkeys(['registration_key','event_key','channel','external_id','status','reminder_status','reminder_sent_at'], 'string'),
    'outbox': {**dict.fromkeys(['message_key','channel','external_id','text','status','kind','event_key','sent_at','provider_id','last_error','created_at'], 'string'), 'attempts':'number','next_attempt':'number','claimed_at':'number'},
    'campaigns': {**dict.fromkeys(['campaign_key','actor','tag','text','status','created_at'], 'string'),'expires_at':'number'},
    'health': {'record_key':'string','status':'string','details':'string','last_seen':'number','backup_day':'string'},
    'snapshots': {'snapshot_key':'string','created_at':'string','payload':'string'},
}
KEYS = {'contacts':'contact_key','events':'event_key','registrations':'registration_key','outbox':'message_key','campaigns':'campaign_key','health':'record_key','snapshots':'snapshot_key'}


def api(method, path, payload=None):
    r=requests.request(method,BASE+path,headers=HEADERS,json=payload,timeout=40,allow_redirects=False)
    if r.status_code>=300:
        # No arbitrary response bodies: provider errors may contain private data.
        raise RuntimeError(f'n8n {method} {path}: HTTP {r.status_code}')
    return r.json() if r.content else None


def config():
    if STATE.exists(): return json.loads(STATE.read_text(encoding='utf-8'))
    value={'url':'https://n8n.dewiar.com/webhook/vladimir-crm/control','service_key':secrets.token_urlsafe(48),
           'tables':{},'workflows':{},'admins':['954230772','840028108'],'channels':{'telegram':True,'vk':False,'max':False}}
    STATE.write_text(json.dumps(value,indent=2),encoding='utf-8')
    return value


def ensure_tables(cfg):
    existing=api('GET','/data-tables?limit=100')['data']
    for name,schema in SCHEMAS.items():
        title='Vladimir CRM - '+name
        table=next((t for t in existing if t['name']==title),None)
        if table is None:
            table=api('POST','/data-tables',{'name':title,'projectId':PROJECT,'columns':[{'name':k,'type':v} for k,v in schema.items()]})
        if table.get('projectId',PROJECT)!=PROJECT: raise RuntimeError('Unexpected CRM project')
        cfg['tables'][name]=table['id']
        found={c['name'] for c in table.get('columns',[])}
        for column,kind in schema.items():
            if column not in found:api('POST','/data-tables/'+table['id']+'/columns',{'name':column,'type':kind})
    STATE.write_text(json.dumps(cfg,indent=2),encoding='utf-8')


class Workflow:
    def __init__(self,name): self.name=name;self.nodes=[];self.connections={};self.position=0
    def add(self,name,kind,params,version=1,**extra):
        self.nodes.append({'id':str(uuid.uuid4()),'name':name,'type':'n8n-nodes-base.'+kind,'typeVersion':version,
                           'position':[self.position*220,0],'parameters':params,**extra});self.position+=1;return name
    def link(self,a,b,branch=0):
        outputs=self.connections.setdefault(a,{'main':[]})['main']
        while len(outputs)<=branch: outputs.append([])
        outputs[branch].append({'node':b,'type':'main','index':0})
    def code(self,name,js):return self.add(name,'code',{'jsCode':js},2)
    def table(self,name,cfg,dataset,operation='get',values=None,conditions=None):
        p={'resource':'row','operation':operation,'dataTableId':{'__rl':True,'value':cfg['tables'][dataset],'mode':'id'}}
        if operation=='get':p.update(returnAll=True)
        if conditions:p.update(matchType='allConditions',filters={'conditions':conditions})
        if values is not None:
            p['columns']={'mappingMode':'defineBelow','value':values,'schema':[{'id':k,'displayName':k,'required':False,'defaultMatch':False,'display':True,'type':SCHEMAS[dataset][k],'canBeUsedToMatch':True} for k in values]}
            p['options']={}
        return self.add(name,'dataTable',p,alwaysOutputData=operation=='get',executeOnce=operation=='get')
    def boolean(self,name,expr):
        return self.add(name,'if',{'conditions':{'options':{'caseSensitive':True,'leftValue':'','typeValidation':'strict','version':2},'conditions':[{'id':str(uuid.uuid4()),'leftValue':expr,'rightValue':'','operator':{'type':'boolean','operation':'true','singleValue':True}}],'combinator':'and'},'options':{}},2.2)
    def export(self):
        return {'name':self.name,'nodes':self.nodes,'connections':self.connections,'settings':{
            'executionOrder':'v1','timezone':'Europe/Moscow','saveManualExecutions':False,
            'saveDataSuccessExecution':'none','saveDataErrorExecution':'none','saveExecutionProgress':False,'executionTimeout':120}}


def data_pipeline(w,start,cfg,compute):
    previous=start
    for name in ['contacts','events','registrations','outbox','campaigns','health']:
        read=w.table('Read '+name,cfg,name)
        w.link(previous,read);previous=read
    core=(ROOT/'crm_core.js').read_text(encoding='utf-8')
    db='{'+','.join(json.dumps(n)+":$('Read "+n+"').all().map(i=>i.json).filter(r=>r.id!==undefined)" for n in ['contacts','events','registrations','outbox','campaigns','health'])+'}'
    js=core+"\nconst db="+db+";const input=$('"+start+"').first().json;\n"+compute
    calc=w.code('Compute',js);w.link(previous,calc);previous=calc
    for name,schema in SCHEMAS.items():
        prep=w.code('Prepare '+name,"const rows=$('Compute').first().json.mutations."+name+";return (rows.length?rows:[{skip:true}]).map(json=>({json}));")
        w.link(previous,prep)
        condition=w.boolean('Has '+name,'={{ $json.skip !== true }}');w.link(prep,condition)
        vals={k:'={{ $json.'+k+(' ?? 0' if v=='number' else " ?? ''")+' }}' for k,v in schema.items()}
        save=w.table('Save '+name,cfg,name,'upsert',vals,[{'keyName':KEYS[name],'condition':'eq','keyValue':'={{ $json.'+KEYS[name]+' }}'}])
        w.link(condition,save)
        done=w.code('After '+name,"return [{json:{ok:true}}];")
        w.link(condition,done,1);w.link(save,done);previous=done
    return previous


def control_workflow(cfg):
    w=Workflow('Vladimir CRM - control API')
    hook=w.add('CRM endpoint','webhook',{'httpMethod':'POST','path':'vladimir-crm/control','responseMode':'responseNode','options':{}},2,webhookId=str(uuid.uuid4()))
    auth=w.code('Authenticate',"const good=$json.headers?.['x-crm-key']==="+json.dumps(cfg['service_key'])+";const b=$json.body||{};return [{json:good?{...b,authenticated:true}:{authenticated:false}}];")
    w.link(hook,auth)
    gate=w.boolean('Authorized','={{ $json.authenticated === true }}');w.link(auth,gate)
    deny=w.add('Unauthorized','respondToWebhook',{'respondWith':'json','responseBody':'={"ok":false,"error":"Unauthorized"}','options':{'responseCode':401}},1.4);w.link(gate,deny,1)
    start=w.code('Request',"const b=$('Authenticate').first().json; if(!/^[1-9][0-9]{0,19}$/.test(String(b.actor||'')))return [{json:{actor:'',op:'invalid'}}];return [{json:b}];")
    w.link(gate,start)
    end=data_pipeline(w,start,cfg,"try{return [{json:{...crmRun(input,db),db}}];}catch(e){return [{json:{result:{ok:false,error:e.message},mutations:{contacts:[],events:[],registrations:[],outbox:[],campaigns:[],health:[],snapshots:[]}}}];}")
    respond=w.add('Respond','respondToWebhook',{'respondWith':'json','responseBody':"={{ $('Compute').first().json.result }}",'options':{'responseCode':"={{ $('Compute').first().json.result.ok ? 200 : 400 }}"}},1.4)
    w.link(end,respond)
    return w.export()


def worker_workflow(cfg):
    w=Workflow('Vladimir CRM - reminders and heartbeat')
    timer=w.add('Quarter-hour offset','scheduleTrigger',{'rule':{'interval':[{'field':'cronExpression','expression':'1,16,31,46 * * * *'}]}},1.2)
    lease=w.table('Acquire worker lease',cfg,'health','update',{'last_seen':'={{ Date.now() }}'},[
        {'keyName':'record_key','condition':'eq','keyValue':'worker-lock'},
        {'keyName':'last_seen','condition':'lte','keyValue':'={{ Date.now()-180000 }}'}])
    w.link(timer,lease)
    start=w.code('Tick',"return [{json:{actor:'954230772',op:'tick'}}];");w.link(lease,start)
    end=data_pipeline(w,start,cfg,"return [{json:{...crmRun(input,db),db}}];")
    ready=w.code('Ready deliveries',"""const c=$('Compute').first().json,now=Date.now();const map=new Map(c.db.outbox.map(x=>[x.message_key,x]));for(const r of c.mutations.outbox)map.set(r.message_key,r);
return [...map.values()].filter(r=>r.status==='pending'&&r.channel==='telegram'&&Number(r.next_attempt||0)<=now).filter(r=>{const person=c.db.contacts.find(p=>p.channel===r.channel&&p.external_id===r.external_id);if(!person||person.opt_out==='true'||person.consent_status!=='granted')return false;if(r.kind==='campaign')return person.marketing_consent==='true';if(r.kind==='health')return true;const event=c.db.events.find(e=>e.event_key===r.event_key),reg=c.db.registrations.find(p=>p.event_key===r.event_key&&p.channel===r.channel&&p.external_id===r.external_id);return event?.status==='scheduled'&&Date.parse(event.starts_at)>now&&reg?.status==='registered';}).map(json=>({json}));""")
    release=w.table('Release worker lease',cfg,'health','update',{'last_seen':0},[
        {'keyName':'record_key','condition':'eq','keyValue':'worker-lock'},
        {'keyName':'last_seen','condition':'eq','keyValue':"={{ $('Acquire worker lease').first().json.last_seen }}"}])
    # An empty outbox still releases the lease; a crashed execution expires after 3 minutes.
    ready_node=next(n for n in w.nodes if n['name']==ready)
    ready_node['parameters']['jsCode']=ready_node['parameters']['jsCode'].replace('.map(json=>({json}));',".slice(0,20).map(json=>({json}));")
    ready_node['alwaysOutputData']=True
    w.link(end,ready)
    has=w.boolean('Has delivery','={{ !!$json.message_key }}');w.link(ready,has);w.link(has,release,1)
    claim=w.table('Claim pending atomically',cfg,'outbox','update',{'status':'sending','claimed_at':'={{ Date.now() }}','attempts':'={{ Number($json.attempts||0)+1 }}'},[
        {'keyName':'message_key','condition':'eq','keyValue':'={{ $json.message_key }}'}, {'keyName':'status','condition':'eq','keyValue':'pending'}])
    w.link(has,claim)
    token=(ROOT/'telegram-bot-token.txt').read_text(encoding='utf-8').strip()
    send=w.add('Send Telegram','httpRequest',{'method':'POST','url':'https://api.telegram.org/bot'+token+'/sendMessage',
        'sendBody':True,'specifyBody':'keypair','bodyParameters':{'parameters':[
            {'name':'chat_id','value':'={{ $json.external_id }}'},
            {'name':'text','value':'={{ $json.text }}'},
            {'name':'disable_web_page_preview','value':'true'}]},
        'options':{'timeout':20000,'response':{'response':{'fullResponse':True,'neverError':True}}}},4.2,onError='continueRegularOutput')
    dedupe=w.code('Unique claimed messages',"const seen=new Set();return $input.all().filter(i=>{const k=i.json.message_key;if(!k||seen.has(k))return false;seen.add(k);return true;});")
    w.link(claim,dedupe);w.link(dedupe,send)
    outcome=w.code('Delivery outcome',"""return $input.all().map((item,i)=>{const row=$('Unique claimed messages').all()[i].json;const response=item.json;const body=response.body||{};const success=body.ok===true;const rejected=body.ok===false&&[400,401,403,404,429].includes(Number(body.error_code));const retry=body.error_code===429;const proxy=Number(response.statusCode)===407;return {json:{...row,status:success?'sent':proxy?'local_pending':retry?'pending':rejected?'failed':'unknown',sent_at:success?new Date().toISOString():'',provider_id:success?String(body.result.message_id):'',last_error:success?'':proxy?'proxy_auth_required':retry?'rate_limited':rejected?'provider_rejected':'delivery_unconfirmed',next_attempt:retry?Date.now()+1000*Math.max(30,Number(body.parameters?.retry_after||60)):0}};});""")
    w.link(send,outcome)
    done=w.table('Store delivery result',cfg,'outbox','update',{k:'={{ $json.'+k+' }}' for k in ['status','sent_at','provider_id','last_error','next_attempt']},[
        {'keyName':'message_key','condition':'eq','keyValue':'={{ $json.message_key }}'}, {'keyName':'status','condition':'eq','keyValue':'sending'}])
    w.link(outcome,done)
    w.link(done,release)
    return w.export()


def deploy(cfg,key,workflow):
    identifier=cfg['workflows'].get(key)
    if identifier:
        # Do not silently edit an executing workflow during a later rerun.
        data=api('GET','/workflows/'+identifier)
        if data.get('active'):api('POST','/workflows/'+identifier+'/deactivate')
        result=api('PUT','/workflows/'+identifier,workflow)
    else: result=api('POST','/workflows',workflow)
    cfg['workflows'][key]=result['id'];STATE.write_text(json.dumps(cfg,indent=2),encoding='utf-8')
    # Exports include server-only service credentials; keep them private.
    (ROOT/'private'/('crm-'+key+'-workflow.json')).write_text(json.dumps(workflow,ensure_ascii=False,indent=2),encoding='utf-8')
    print('Deployed',key,result['id'])


if __name__=='__main__':
    cfg=config();ensure_tables(cfg)
    health=api('GET','/data-tables/'+cfg['tables']['health']+'/rows?limit=100')['data']
    if not any(r.get('record_key')=='worker-lock' for r in health):
        api('POST','/data-tables/'+cfg['tables']['health']+'/rows',{'data':[{'record_key':'worker-lock','last_seen':0,'status':'lock','details':'','backup_day':''}],'returnType':'count'})
    deploy(cfg,'control',control_workflow(cfg));deploy(cfg,'worker',worker_workflow(cfg))
    if '--activate' in sys.argv:
        for key,identifier in cfg['workflows'].items():
            api('POST','/workflows/'+identifier+'/activate');print('Activated',key)

