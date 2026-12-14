import {yandexBusy} from './ics.mjs';
const minute=60000,duration=20*minute;
const json=(status,data)=>Response.json(data,{status,headers:{'Cache-Control':'no-store','X-Content-Type-Options':'nosniff','X-Robots-Tag':'noindex'}});
const authReady=e=>['GOOGLE_CLIENT_ID','GOOGLE_CLIENT_SECRET','GOOGLE_REFRESH_TOKEN','GOOGLE_CALENDAR_ID'].every(k=>e[k])&&(e.YANDEX_ICS_SOURCES||['YANDEX_CALDAV_URL','YANDEX_LOGIN','YANDEX_APP_PASSWORD'].every(k=>e[k]));
export function windows(now){const day=new Date(now+3*60*minute).toISOString().slice(0,10),next=new Date(Date.parse(day+'T00:00:00+03:00')+86400000+3*60*minute).toISOString().slice(0,10);return {today:{start:Date.parse(day+'T15:00:00+03:00'),end:Date.parse(day+'T20:00:00+03:00')},tomorrow:{start:Date.parse(next+'T10:00:00+03:00'),end:Date.parse(next+'T13:00:00+03:00')}};}
export function freeSlots(window,busy,now){const result=[];for(let t=window.start;t+duration<=window.end;t+=duration)if(t>now+5*minute&&!busy.some(x=>t<x.end&&t+duration>x.start))result.push(t);return result;}
const iso=n=>new Date(n).toISOString();
const ical=n=>iso(n).replace(/[-:]/g,'').replace(/\.\d{3}/,'');
function icalTime(s){if(!/^\d{8}T\d{6}Z$/.test(s))throw Error('Unsupported freebusy date');return Date.parse(s.slice(0,4)+'-'+s.slice(4,6)+'-'+s.slice(6,8)+'T'+s.slice(9,11)+':'+s.slice(11,13)+':'+s.slice(13,15)+'Z');}
export function parseFreeBusy(raw){const text=raw.replace(/\r?\n[ \t]/g,'');if(!text.includes('BEGIN:VFREEBUSY'))throw Error('CalDAV freebusy unavailable');const out=[];for(const line of text.split(/\r?\n/)){if(!line.startsWith('FREEBUSY'))continue;const split=line.indexOf(':'),head=line.slice(0,split);if(/FBTYPE=FREE(?:;|$)/.test(head))continue;for(const pair of line.slice(split+1).split(',')){const [a,b]=pair.split('/');const start=icalTime(a);let end;if(b?.startsWith('P')){const m=b.match(/^P(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?$/);if(!m)throw Error('Unsupported freebusy duration');end=start+(Number(m[1]||0)*86400+Number(m[2]||0)*3600+Number(m[3]||0)*60+Number(m[4]||0))*1000;}else end=icalTime(b||'');if(!Number.isFinite(start)||!Number.isFinite(end)||end<=start)throw Error('Invalid freebusy interval');out.push({start,end});}}return out;}
async function googleToken(env){const r=await fetch('https://oauth2.googleapis.com/token',{method:'POST',body:new URLSearchParams({client_id:env.GOOGLE_CLIENT_ID,client_secret:env.GOOGLE_CLIENT_SECRET,refresh_token:env.GOOGLE_REFRESH_TOKEN,grant_type:'refresh_token'}),signal:AbortSignal.timeout(12000)});if(!r.ok)throw Error('booking_google_auth_'+r.status);const d=await r.json();if(!d.access_token)throw Error('Google auth unavailable');return d.access_token;}
async function busyIntervals(env,window,token){
 const ids=(env.GOOGLE_BUSY_CALENDAR_IDS||env.GOOGLE_CALENDAR_ID).split(',').map(x=>x.trim());
 const google=fetch('https://www.googleapis.com/calendar/v3/freeBusy',{method:'POST',headers:{Authorization:'Bearer '+token,'Content-Type':'application/json'},body:JSON.stringify({timeMin:iso(window.start),timeMax:iso(window.end),timeZone:'Europe/Moscow',items:ids.map(id=>({id}))}),signal:AbortSignal.timeout(12000)}).then(async r=>{if(!r.ok)throw Error('booking_google_freebusy_'+r.status);const d=await r.json();return ids.flatMap(id=>{const c=d.calendars?.[id];if(!c||c.errors?.length)throw Error('booking_google_freebusy_data');return c.busy.map(x=>({start:Date.parse(x.start),end:Date.parse(x.end)}));});});
 let yandex;
 if(env.YANDEX_ICS_SOURCES)yandex=yandexBusy(env,window);
 else {const url=new URL(env.YANDEX_CALDAV_URL);if(url.protocol!=='https:'||!['caldav.yandex.ru','caldav.yandex.com'].includes(url.hostname))throw Error('Invalid calendar endpoint');yandex=fetch(url,{method:'REPORT',headers:{Authorization:'Basic '+btoa(env.YANDEX_LOGIN+':'+env.YANDEX_APP_PASSWORD),'Content-Type':'application/xml; charset=utf-8',Depth:'1'},body:`<?xml version="1.0" encoding="utf-8"?><C:free-busy-query xmlns:C="urn:ietf:params:xml:ns:caldav"><C:time-range start="${ical(window.start)}" end="${ical(window.end)}"/></C:free-busy-query>`,signal:AbortSignal.timeout(12000)}).then(async r=>{if(!r.ok)throw Error('Yandex calendar unavailable');return parseFreeBusy(await r.text());});}
 const all=(await Promise.all([google,yandex])).flat();if(all.some(x=>!Number.isFinite(x.start)||!Number.isFinite(x.end)))throw Error('Calendar response invalid');return all;
}
async function eventFor(env,token,id){const r=await fetch('https://www.googleapis.com/calendar/v3/calendars/'+encodeURIComponent(env.GOOGLE_CALENDAR_ID)+'/events/'+id,{headers:{Authorization:'Bearer '+token},signal:AbortSignal.timeout(12000)});if(r.status===404)return null;if(!r.ok)throw Error('Calendar confirmation unavailable');return r.json();}
function label(n,options){return new Intl.DateTimeFormat('ru-RU',{timeZone:'Europe/Moscow',...options}).format(n);}
export default {async fetch(request,env){const u=new URL(request.url),now=Date.now();if(!authReady(env))return json(503,{message:'Календарь записи ещё подключается. Согласуйте время с Андреем в переписке.'});try{
 if(u.pathname==='/api/booking/slots'&&request.method==='GET'){
  const day=u.searchParams.get('day');if(!['today','tomorrow'].includes(day))return json(400,{message:'Выберите сегодня или завтра'});const window=windows(now)[day],token=await googleToken(env);const busy=await busyIntervals(env,window,token);
  const held=await env.DB.prepare("SELECT start_at AS start,end_at AS end FROM appointment_bookings WHERE start_at<? AND end_at>? AND status IN ('holding','pending','confirmed')").bind(window.end,window.start).all();
  return json(200,{slots:freeSlots(window,[...busy,...held.results],now).map(start=>({start:iso(start),label:label(start,{hour:'2-digit',minute:'2-digit'})+'–'+label(start+duration,{hour:'2-digit',minute:'2-digit'}),dateLabel:label(start,{day:'numeric',month:'long'})}))});
 }
 if(u.pathname!=='/api/booking/reserve'||request.method!=='POST')return json(404,{message:'Страница не найдена'});
 if(request.headers.get('Origin')!=='https://indikov.ru'&&!(env.LOCAL_TEST==='true'&&request.headers.get('Origin')==='http://127.0.0.1:4782'))return json(403,{message:'Откройте форму записи на сайте'});
 if(!request.headers.get('Content-Type')?.includes('application/json'))return json(415,{message:'Неверный формат'});
 const raw=await request.text();if(raw.length>1500)return json(413,{message:'Слишком длинная форма'});let data;try{data=JSON.parse(raw)}catch{return json(400,{message:'Проверьте форму'})}
 const id=request.headers.get('Idempotency-Key')||'';const name=String(data.name||'').trim(),email=String(data.email||'').trim().toLowerCase();const start=Date.parse(data.start),end=start+duration;
 if(!/^[a-f0-9-]{36}$/.test(id)||!name||name.length>80||!/^\S+@\S+\.\S+$/.test(email)||email.length>180||data.consent!==true)return json(400,{message:'Укажите имя, email и согласие на запись'});
 const old=await env.DB.prepare('SELECT * FROM appointment_bookings WHERE id=?').bind(id).first();
 if(old&&(old.start_at!==start||old.email!==email))return json(409,{message:'Эта попытка относится к другой записи. Обновите страницу'});
 const token=await googleToken(env);
 if(old?.status==='confirmed')return json(200,{status:'confirmed'});
 if(old?.status==='pending'||old?.status==='holding'){
  const existing=await eventFor(env,token,old.event_id);
  if(existing?.status!=='cancelled'&&existing?.extendedProperties?.private?.bookingId===id){await env.DB.prepare("UPDATE appointment_bookings SET status='confirmed',updated_at=? WHERE id=?").bind(now,id).run();return json(200,{status:'confirmed'});}
  return json(202,{status:'pending'});
 }
 const window=Object.values(windows(now)).find(w=>start>=w.start&&end<=w.end&&(start-w.start)%duration===0);
 if(!window||start<=now+5*minute)return json(409,{message:'Это время уже недоступно. Выберите другое окно'});
 const address=(request.headers.get('CF-Connecting-IP')||'unknown')+':'+Math.floor(now/600000);
 const bucket=[...new Uint8Array(await crypto.subtle.digest('SHA-256',new TextEncoder().encode(address)))].map(n=>n.toString(16).padStart(2,'0')).join('');
 const attempt=await env.DB.prepare('INSERT INTO appointment_attempts(bucket,attempts) VALUES(?,1) ON CONFLICT(bucket) DO UPDATE SET attempts=attempts+1 RETURNING attempts').bind(bucket).first();if(attempt.attempts>8)return json(429,{message:'Слишком много попыток. Напишите Андрею'});
 const busy=await busyIntervals(env,window,token);if(!freeSlots(window,busy,now).includes(start))return json(409,{message:'Это время уже занято. Выберите другое окно'});
 const eventId='b'+id.replaceAll('-','');
 const hold=await env.DB.prepare("INSERT INTO appointment_bookings(id,start_at,end_at,status,name,email,event_id,updated_at) VALUES(?,?,?,'holding',?,?,?,?) ON CONFLICT(start_at) DO UPDATE SET id=excluded.id,status='holding',name=excluded.name,email=excluded.email,event_id=excluded.event_id,updated_at=excluded.updated_at WHERE appointment_bookings.status='failed' RETURNING id").bind(id,start,end,name,email,eventId,now).first();if(!hold)return json(409,{message:'Это окно уже выбрали. Обновите свободное время'});
 // Persist uncertainty before contacting Google: a timeout must not reopen a booked slot.
 await env.DB.prepare("UPDATE appointment_bookings SET status='pending' WHERE id=?").bind(id).run();
 const r=await fetch('https://www.googleapis.com/calendar/v3/calendars/'+encodeURIComponent(env.GOOGLE_CALENDAR_ID)+'/events?sendUpdates=all',{method:'POST',headers:{Authorization:'Bearer '+token,'Content-Type':'application/json'},body:JSON.stringify({id:eventId,summary:'Бесплатное знакомство с Андреем',description:'Знакомство, 20 минут. Участник: '+name,visibility:'private',start:{dateTime:iso(start),timeZone:'Europe/Moscow'},end:{dateTime:iso(end),timeZone:'Europe/Moscow'},attendees:[{email}],extendedProperties:{private:{bookingId:id}}}),signal:AbortSignal.timeout(15000)});
 if(!r.ok)return json(202,{status:'pending'});
 const created=await r.json();if(created.id!==eventId)return json(202,{status:'pending'});
 await env.DB.prepare("UPDATE appointment_bookings SET status='confirmed',updated_at=? WHERE id=?").bind(Date.now(),id).run();return json(200,{status:'confirmed'});
 }catch(error){const errorCode=/^booking_[a-z0-9_]{1,70}$/.test(error?.message||'')?error.message:'booking_calendar_data_unavailable';return json(503,{message:'Не удалось проверить оба календаря. Свободные окна не показываем. Повторите позже или напишите Андрею.',errorCode});}}};
