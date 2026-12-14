import ICAL from 'ical.js';
const moscow=new ICAL.Timezone({component:new ICAL.Component(ICAL.parse('BEGIN:VTIMEZONE\r\nTZID:Europe/Moscow\r\nBEGIN:STANDARD\r\nDTSTART:19700101T000000\r\nTZOFFSETFROM:+0300\r\nTZOFFSETTO:+0300\r\nEND:STANDARD\r\nEND:VTIMEZONE'))});
function timestamp(time){if(time.isDate||time.zone===ICAL.Timezone.localTimezone)return ICAL.Time.fromData({year:time.year,month:time.month,day:time.day,hour:time.hour,minute:time.minute,second:time.second,isDate:false},moscow).toUnixTime()*1000;return time.toUnixTime()*1000;}
export function calendarBusy(text,window){
 const root=new ICAL.Component(ICAL.parse(text));if(root.name!=='vcalendar')throw Error('Invalid calendar');
 for(const zone of root.getAllSubcomponents('vtimezone'))ICAL.TimezoneService.register(new ICAL.Timezone({component:zone}));
 const components=root.getAllSubcomponents('vevent'),events=components.map(c=>new ICAL.Event(c)),busy=[],seen=new Set();
 const masters=new Map(events.filter(e=>!e.isRecurrenceException()).map(e=>[e.uid,e]));
 for(const e of events.filter(e=>e.isRecurrenceException())){if(masters.has(e.uid))masters.get(e.uid).relateException(e);else masters.set(e.uid,e);}
 const add=(item,start,end)=>{if(String(item.component.getFirstPropertyValue('status')||'').toUpperCase()==='CANCELLED'||String(item.component.getFirstPropertyValue('transp')||'').toUpperCase()==='TRANSPARENT')return;const a=timestamp(start),b=timestamp(end);if(!Number.isFinite(a)||!Number.isFinite(b)||b<a)throw Error('Invalid calendar interval');const key=a+':'+b;if(a<window.end&&b>window.start&&!seen.has(key)){seen.add(key);busy.push({start:a,end:b});}};
 for(const event of events.filter(e=>e.isRecurrenceException()))add(event,event.startDate,event.endDate);
 for(const event of masters.values()){
  if(!event.isRecurring()){add(event,event.startDate,event.endDate);continue;}
  const iterator=event.iterator();let n=0,next;while((next=iterator.next())){if(++n>200000)throw Error('Calendar recurrence limit');if(timestamp(next)>window.end+2*86400000)break;const occurrence=event.getOccurrenceDetails(next);add(occurrence.item,occurrence.startDate,occurrence.endDate);}
 }
 return busy;
}
export async function yandexBusy(env,window){
 const sources=JSON.parse(env.YANDEX_ICS_SOURCES||'null');if(!Array.isArray(sources)||sources.length<1||sources.length>10)throw Error('Calendar sources missing');
 return (await Promise.all(sources.map(async source=>{const url=new URL(source.ics);if(url.protocol!=='https:'||url.hostname!=='calendar.yandex.ru'||url.pathname!=='/export/ics.xml')throw Error('Invalid calendar endpoint');const r=await fetch(url,{signal:AbortSignal.timeout(25000),redirect:'manual'});if(!r.ok)throw Error('Calendar unavailable');const text=await r.text();if(text.length>12000000)throw Error('Calendar too large');return calendarBusy(text,window);}))).flat();
}
