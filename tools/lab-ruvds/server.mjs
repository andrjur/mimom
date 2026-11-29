import {createServer} from 'node:http';
import {createRequire} from 'node:module';
import {webcrypto} from 'node:crypto';
import worker from './worker.mjs';
globalThis.crypto ??= webcrypto;
const sqlite3=createRequire(import.meta.url)('sqlite3');
const db=new sqlite3.Database('/var/lib/indikov-lab/limits.sqlite');
db.serialize(()=>db.run('CREATE TABLE IF NOT EXISTS counts(day TEXT NOT NULL,key TEXT NOT NULL,n INTEGER NOT NULL, PRIMARY KEY(day,key))'));
const limits={prepare(sql){let args=[];return {bind(...v){args=v;return this},run(){return new Promise((resolve,reject)=>db.run(sql,args,function(err){err?reject(err):resolve({meta:{changes:this.changes}})}))},first(){return new Promise((resolve,reject)=>db.get(sql,args,(err,row)=>err?reject(err):resolve(row||null)))}}}};
const server=createServer(async(req,res)=>{try{
 let chunks=[],size=0;for await(const chunk of req){size+=chunk.length;if(size>1500000){res.writeHead(413);return res.end()}chunks.push(chunk)}
 const headers=new Headers();if(req.headers.origin)headers.set('Origin',req.headers.origin);if(req.headers['content-type'])headers.set('Content-Type',req.headers['content-type']);
 const ip=req.headers['x-real-ip'];if(typeof ip!=='string'||!ip){res.writeHead(403);return res.end()};headers.set('CF-Connecting-IP',ip);
 const path=req.url==='/api/enneagram'?'/enneagram':'/';
 const request=new Request('http://localhost'+path,{method:req.method,headers,body:chunks.length?Buffer.concat(chunks):undefined});
 const reply=await worker.fetch(request,{RUS_GPT_API_KEY:process.env.RUS_GPT_API_KEY,LIMITS:limits});res.writeHead(reply.status,Object.fromEntries(reply.headers));res.end(Buffer.from(await reply.arrayBuffer()));
 }catch{res.writeHead(500,{'Content-Type':'application/json','Cache-Control':'no-store'});res.end('{"error":"Сервис временно недоступен"}')}});
server.listen(8787,'127.0.0.1');
