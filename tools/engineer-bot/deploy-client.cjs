const fs=require('fs'),path=require('path'),crypto=require('crypto'),cp=require('child_process');
async function main(){let cfg;
if(process.argv[2]==='--env'){
 const raw=fs.readFileSync(process.argv[3],'utf8').replace(/^\uFEFF/,'');const v={};for(const line of raw.split(/\r?\n/)){const m=line.match(/^\s*([A-Z_]+)\s*=\s*(.*?)\s*$/);if(m)v[m[1]]=m[2].replace(/^["']|["']$/g,'')}
 for(const name of ['TELEGRAM_BOT_TOKEN','GONKA_API_KEY','RUSGPT_API_KEY'])if(!v[name]||v[name].startsWith('PASTE_'))throw Error('Fill '+name+' in your private file. No request sent.');
 cfg={token:v.TELEGRAM_BOT_TOKEN,aiEndpoint:'https://knyazevai.work/v1/chat/completions',aiModel:v.GONKA_MODEL||'deepseek-v4-flash',aiKey:v.GONKA_API_KEY,fallbackEndpoint:'https://rus-gpt.com/api/v1/chat/completions',fallbackModel:v.RUSGPT_MODEL||'deepseek/deepseek-v4.1-flash-1017',fallbackKey:v.RUSGPT_API_KEY,fallbackModels:v.RUSGPT_MODELS||'qwen/qwen3.8-flash,qwen/qwen3.8-omni-flash'};
}else{let input='';for await(const s of process.stdin)input+=s;cfg=JSON.parse(input);input=''}
console.log('Connecting to RUVDS. Credentials will be checked on the server.');
const dir=__dirname,files={};for(const name of ['main.mjs','dialog.mjs','store.mjs','ai.mjs']){const b=fs.readFileSync(path.join(dir,name));files[name]={data:b.toString('base64'),sha256:crypto.createHash('sha256').update(b).digest('hex')}}
const bootstrap=fs.readFileSync(path.join(dir,'install-server.py')).toString('base64');
const key='C:/Users/Huawei/Documents/Codex/2026-11-28/referenced-chatgpt-conversation-this-is-an/work/server-access/indikov_ed25519';const known=path.join(process.env.USERPROFILE,'.ssh','known_hosts');
const child=cp.spawn('ssh',['-o','BatchMode=yes','-o','IdentitiesOnly=yes','-o','StrictHostKeyChecking=yes','-o','UserKnownHostsFile='+known,'-i',key,'root@201.50.113.115',`python3 -c "import base64;exec(base64.b64decode('${bootstrap}'))"`],{stdio:['pipe','inherit','inherit'],windowsHide:true});child.stdin.on('error',()=>{});child.stdin.end(JSON.stringify({...cfg,files}));await new Promise((resolve,reject)=>{child.on('error',()=>reject(Error('SSH could not start')));child.on('exit',c=>c===0?resolve():reject(Error('SSH installation failed. Credentials were not printed.')))});}
main().catch(e=>{console.error(e.message);process.exitCode=1});
