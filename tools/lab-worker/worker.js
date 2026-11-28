const ORIGIN = 'https://indikov.ru';
const headers = { 'Access-Control-Allow-Origin': ORIGIN, 'Vary': 'Origin', 'Cache-Control': 'no-store', 'Content-Type': 'application/json; charset=utf-8', 'X-Content-Type-Options': 'nosniff' };
const json = (body, status = 200) => new Response(JSON.stringify(body), { status, headers });
export default {
  async fetch(request, env) {
    if (request.headers.get('Origin') !== ORIGIN) return json({error:'Недопустимый источник запроса.'}, 403);
    if (request.method === 'OPTIONS') return new Response(null, {status:204, headers:{...headers, 'Access-Control-Allow-Methods':'POST, OPTIONS', 'Access-Control-Allow-Headers':'Content-Type', 'Access-Control-Max-Age':'600'}});
    if (request.method !== 'POST') return json({error:'Метод не поддерживается.'},405);
    if (!env.RUS_GPT_API_KEY) return json({error:'Проводник пока не подключён.'},503);
    if (!(request.headers.get('content-type') || '').toLowerCase().startsWith('application/json')) return json({error:'Неверный формат запроса.'},415);
    // Stream with a hard cap instead of trusting Content-Length.
    const reader = request.body?.getReader(); if (!reader) return json({error:'Пустой запрос.'},400);
    let chunks=[], size=0; while (true) { const {done,value}=await reader.read(); if(done) break; size+=value.length; if(size>8192){await reader.cancel();return json({error:'Слишком длинный запрос.'},413)} chunks.push(value); }
    let data; try {const all=new Uint8Array(size);let offset=0;for(const chunk of chunks){all.set(chunk,offset);offset+=chunk.length}data=JSON.parse(new TextDecoder().decode(all))} catch {return json({error:'Неверный формат запроса.'},400)}
    const message = typeof data?.message === 'string' ? data.message.trim() : '';
    if (!message || message.length > 1500 || Object.keys(data).some(k=>k!=='message')) return json({error:'Введите сообщение до 1500 символов.'},400);
    const ip=request.headers.get('CF-Connecting-IP'); if(!ip) return json({error:'Не удалось проверить лимит.'},403);
    const bytes=await crypto.subtle.digest('SHA-256',new TextEncoder().encode(ip + ':' + new Date().toISOString().slice(0,10)));
    const hash=Array.from(new Uint8Array(bytes),x=>x.toString(16).padStart(2,'0')).join('');
    const limiter=env.LIMITER.get(env.LIMITER.idFromName('global'));
    const allowed=await limiter.fetch('https://limiter/check',{method:'POST',body:JSON.stringify({hash})});
    if(!allowed.ok) return json({error:'Лимит запросов исчерпан. Попробуй завтра.'},429);
    try {
      const response=await fetch('https://rus-gpt.com/api/v1/chat/completions',{method:'POST',headers:{'Authorization':`Bearer ${env.RUS_GPT_API_KEY}`,'Content-Type':'application/json'},body:JSON.stringify({model:'qwen/qwen3.8-omni-flash',messages:[{role:'system',content:'Ты доброжелательный ИИ-проводник по саморефлексии для новичков. Отвечай по-русски, кратко и понятно. Предложи 1-2 открытых вопроса и один небольшой добровольный шаг. Не ставь диагнозы, не определяй тип личности как факт, не обещай лечения или изменения убеждений. Не проводи глубокие травматические практики, гипноз или медитации. При признаках непосредственной опасности призови обратиться в экстренные службы и к близкому человеку. Не проси имён и личных данных.'},{role:'user',content:message}],max_tokens:400,temperature:0.5}),signal:AbortSignal.timeout(25000)});
      if(!response.ok) return json({error:'Проводник временно недоступен. Попробуй позже.'},502);
      const result=await response.json();const reply=result?.choices?.[0]?.message?.content;
      if(typeof reply!=='string'||!reply.trim()) return json({error:'Не удалось получить ответ. Попробуй позже.'},502);
      return json({reply:reply.slice(0,5000)});
    } catch {return json({error:'Проводник временно недоступен. Попробуй позже.'},502)}
  }
};
export class Limiter {
  constructor(state){this.state=state}
  async fetch(request){const {hash}=await request.json(); const day=new Date().toISOString().slice(0,10); const allowed=await this.state.storage.transaction(async tx=>{let record=await tx.get('counts'); if(!record||record.day!==day)record={day,total:0,users:{}}; if(record.total>=100||(record.users[hash]||0)>=5)return false;record.total++;record.users[hash]=(record.users[hash]||0)+1;await tx.put('counts',record);return true});return new Response(null,{status:allowed?204:429})}
}
