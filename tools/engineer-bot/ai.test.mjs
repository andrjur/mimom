import test from 'node:test';import assert from 'node:assert/strict';import {handleAI,affordableReserves} from './ai.mjs';
const env={ENGINEER_AI_ENDPOINT:'https://knyazevai.work/v1/chat/completions',ENGINEER_AI_MODEL:'deepseek-v4-flash',ENGINEER_AI_KEY:'test-primary',ENGINEER_AI_FALLBACK_ENDPOINT:'https://rus-gpt.com/api/v1/chat/completions',ENGINEER_AI_FALLBACK_MODEL:'deepseek/deepseek-v4.1-flash-1017',ENGINEER_AI_FALLBACK_KEY:'test-backup'};
const ids=['deepseek/deepseek-v4.1-flash-1017','qwen/qwen3.8-flash','qwen/qwen3.8-omni-flash'];
const catalog=()=>({ok:true,json:async()=>({data:ids.map(id=>({id,output_types:['text'],pricing:{currency:'RUB',input:16,output:60,units:{input:'mtok',output:'mtok'}}}))})});
const user=()=>({consent:1,records:[{answers:{situation:'fictional example'}}]});
test('no request before consent and fallback gets a second explicit permission',async()=>{let u=user(),calls=[];const mock=async(url)=>{if(url.endsWith('/models'))return catalog();calls.push(url);return url.includes('knyazev')?{ok:false,status:503}:{ok:true,json:async()=>({choices:[{message:{content:'Одна гипотеза.'}}]})}};await handleAI(u,'/ai',env,mock);assert.equal(calls.length,0);await handleAI(u,'Разрешаю передачу ИИ',env,mock);assert.equal(calls.length,1);assert.equal(u.pending,'ai-fallback');await handleAI(u,'Разрешаю резервному ИИ',env,mock);assert.equal(calls.length,2);assert.ok(calls[1].includes('rus-gpt'))});
test('authorization and balance problems do not trigger fallback',async()=>{for(const status of [401,403,402]){let u=user(),n=0;await handleAI(u,'/ai',env);await handleAI(u,'Разрешаю передачу ИИ',env,async()=>{n++;return {ok:false,status}});assert.equal(n,1);assert.equal(u.pending,null)}});
test('cancelled fallback never receives data',async()=>{let u=user(),n=0;await handleAI(u,'/ai',env);await handleAI(u,'Разрешаю передачу ИИ',env,async()=>{n++;return {ok:false,status:429}});await handleAI(u,'Отмена',env,async()=>{n++;throw Error()});assert.equal(n,1)});

test('budget rejects expensive, unknown and mismatched currency models',async()=>{
 for(const field of ['input','output','currency','units']){const c=await catalog().json();for(const m of c.data)m.pricing[field]=field==='currency'?'USD':field==='units'?{}:101;assert.deepEqual(await affordableReserves(env,async()=>({ok:true,json:async()=>c})),[])}
 assert.deepEqual(await affordableReserves(env,async()=>({ok:true,json:async()=>({data:[]})})),[]);
});
test('reserve chain advances only on transient failures and stops at first answer',async()=>{
 const u=user();u.pending='ai-fallback';const calls=[];
 const result=await handleAI(u,'Разрешаю резервному ИИ',env,async(url,o)=>{if(url.endsWith('/models'))return catalog();const m=JSON.parse(o.body).model;calls.push(m);return m===ids[0]?{ok:false,status:503}:{ok:true,json:async()=>({choices:[{message:{content:'Ответ'}}]})}});
 assert.deepEqual(calls,ids.slice(0,2));assert.ok(result[0].text.includes(ids[1]));
});
test('reserve authentication and balance errors stop model iteration',async()=>{
 for(const status of [401,402,403]){const u=user();u.pending='ai-fallback';let n=0;await handleAI(u,'Разрешаю резервному ИИ',env,async url=>{if(url.endsWith('/models'))return catalog();n++;return {ok:false,status}});assert.equal(n,1)}
});
test('missing catalog sends no private record to reserve',async()=>{
 const u=user();u.pending='ai-fallback';let n=0;await handleAI(u,'Разрешаю резервному ИИ',env,async(url,o)=>{n++;assert.equal(o.method,undefined);return {ok:false,status:503}});assert.equal(n,1);
});

test('short Gonka analysis requests fast mode',async()=>{const u=user();u.pending='ai-primary';await handleAI(u,'Разрешаю передачу ИИ',env,async(url,o)=>{const body=JSON.parse(o.body);assert.equal(body.enable_thinking,false);return {ok:true,json:async()=>({choices:[{message:{content:'Ответ'}}]})}})});
