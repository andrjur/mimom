import {createRequire} from 'node:module';
const require=createRequire(import.meta.url);

// Reuse the server's existing loopback HTTP CONNECT proxy for Telegram only.
export function createTelegramFetch(proxy,load=()=>require('undici')){
 if(!proxy)throw Error('Telegram proxy must be configured');
 const u=new URL(proxy);
 if(u.protocol!=='http:'||u.hostname!=='127.0.0.1'||u.username||u.password||u.pathname!=='/'||u.search||u.hash)throw Error('Expected private loopback HTTP proxy');
 const {fetch,ProxyAgent}=load();const dispatcher=new ProxyAgent(proxy);
 return (url,options={})=>{
  if(new URL(url).origin!=='https://api.telegram.org')throw Error('Telegram transport cannot send to another provider');
  return fetch(url,{...options,dispatcher});
 };
}
