import test from 'node:test';
import assert from 'node:assert/strict';
import {createTelegramFetch} from './telegram.mjs';

test('Telegram uses the loopback proxy and preserves request and timeout',async()=>{
 let address,captured;const agent={};
 const transport=createTelegramFetch('http://127.0.0.1:18081',()=>({ProxyAgent:class{constructor(p){address=p;return agent}},fetch:async(url,options)=>{captured={url,options};return {ok:true}}}));
 const signal=new AbortController().signal;
 await transport('https://api.telegram.org/bot123:test/getMe',{method:'POST',body:'{}',signal});
 assert.equal(address,'http://127.0.0.1:18081');assert.equal(captured.options.dispatcher,agent);assert.equal(captured.options.signal,signal);assert.equal(captured.options.method,'POST');
 assert.throws(()=>transport('https://rus-gpt.com/api/v1/models'),/another provider/);
});
test('unconfigured and remote proxies are rejected before network activity',()=>{
 for(const address of ['', 'http://example.com:8080', 'http://user:pass@127.0.0.1:18081', 'https://127.0.0.1:18081'])assert.throws(()=>createTelegramFetch(address));
});
