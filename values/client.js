const $=s=>document.querySelector(s), storageKey='indikov-'+VERSION;
const empty=()=>({answers:{},step:0,words:['',''],episode:'',draft:''});
let state=empty();
try {const saved=JSON.parse(localStorage.getItem(storageKey));if(saved&&typeof saved==='object'){state={...state,...saved,answers:saved.answers||{}};state.step=Math.max(0,Math.min(3,Number(state.step)||0));state.words=Array.isArray(state.words)?state.words.slice(0,2):['',''];}}catch{}
const event=name=>{try{if(typeof window.ym==='function')window.ym(110070883,'reachGoal',name);}catch{}};
function save(){try{localStorage.setItem(storageKey,JSON.stringify(state));$('#save-status').textContent='Ответы сохранены в этом браузере.';}catch{$('#save-status').textContent='Сохранение в браузере недоступно. Скачай результат перед закрытием вкладки.';}}
function el(tag,text,cls){const n=document.createElement(tag);if(text!==undefined)n.textContent=text;if(cls)n.className=cls;return n;}
function focus(n){n.focus();n.scrollIntoView({behavior:'smooth',block:'start'});}
function showQuestions(){
 $('#intro').hidden=true;$('#quiz').hidden=false;$('#result').hidden=true;
 $('#step-title').textContent=`Часть ${state.step+1} из 4`;
 const answered=questions.filter(q=>Object.hasOwn(state.answers,q.id)).length;
 $('#progress').value=answered;$('#progress-label').textContent=`Отмечено ${answered} из 24`;
 $('#previous').disabled=state.step===0;$('#next').textContent=state.step===3?'Посмотреть результат':'Дальше';
 const list=$('#questions');list.replaceChildren();
 const labels=['Совсем не важно','Скорее не важно','По-разному','Важно','Очень важно','Не знаю'];
 questions.slice(state.step*6,state.step*6+6).forEach((q,i)=>{
  const group=el('fieldset');group.id='q-'+q.id;const legend=el('legend',`${state.step*6+i+1}. ${q.text}`);legend.tabIndex=-1;group.append(legend);
  const choices=el('div',undefined,'choices');labels.forEach((label,k)=>{const item=el('label');const input=document.createElement('input');input.type='radio';input.name=q.id;input.value=k===5?'skip':String(k);input.checked=state.answers[q.id]===(k===5?'skip':k);input.addEventListener('change',()=>{state.answers[q.id]=k===5?'skip':k;state.draft='';save();$('#progress').value=questions.filter(x=>Object.hasOwn(state.answers,x.id)).length;$('#progress-label').textContent=`Отмечено ${$('#progress').value} из 24`;$('#quiz-error').textContent='';});item.append(input,el('span',label));choices.append(item);});group.append(choices);list.append(group);
 });
 $('#quiz-error').textContent='';focus($('#step-title'));
}
function meter(label,value,small){const row=el('div',undefined,'meter-row');const head=el('div',undefined,'meter-label');head.append(el('span',label),el('span',value===null?'Нет данных':value.toFixed(2).replace('.',',')+' / 4'));const bar=document.createElement('meter');bar.min=0;bar.max=4;bar.value=value??0;bar.setAttribute('aria-label',label);row.append(head,bar);if(small)row.append(el('p',small,'small'));return row;}
function showResult(){
 const r=score(state.answers);$('#quiz').hidden=true;$('#intro').hidden=true;$('#result').hidden=false;
 const title=r.status==='insufficient'?'Пока мало ответов для сравнения':r.status==='balanced'?'Квадрального предпочтения не видно':r.status==='close'?'Несколько близких сочетаний предпочтений':`В ответах ближе сочетание «${r.ranking[0].name}»`;
 $('#result-title').textContent=title;
 $('#result-summary').textContent=r.status==='insufficient'?`Есть ${r.count} оценок из 24. Для сравнения нужны хотя бы две оценки по каждому аспекту. Можно вернуться к вопросам; ниже уже видны заполненные шкалы.`:r.status==='balanced'?'Оценки четырёх сочетаний близки. Этот опрос не даёт основания выбрать одну квадру. Посмотри на конкретные предпочтения и свой пример.':r.status==='close'?`Близкие результаты: ${r.contenders.map(q=>q.name).join(', ')}. Удержи эти версии и проверь их на примерах из жизни.`:'Это сходство ответов с одним набором ценностных аспектов в соционике. ТИМ и способности этот опрос не определяет.';
 const bars=$('#aspect-bars');bars.replaceChildren();r.scales.forEach(a=>bars.append(meter(a.label,a.mean,`${a.term}. Оценок: ${a.count} из 3.`)));
 const qb=$('#quadra-bars');qb.replaceChildren();if(r.sufficient)r.ranking.forEach(q=>qb.append(meter(q.name,q.value,q.aspects.map(id=>aspects.find(a=>a.id===id).label).join(' · '))));else qb.append(el('p','Квадральные баллы не показываем, пока данных недостаточно.'));
 const evidence=$('#evidence');evidence.replaceChildren();const high=questions.filter(q=>Number.isInteger(state.answers[q.id])&&state.answers[q.id]>=3);if(high.length){high.slice(0,6).forEach(q=>evidence.append(el('li',`${q.text} (${state.answers[q.id]} из 4)`)));}else evidence.append(el('li','Пока нет пунктов с оценкой 3 или 4. Это тоже повод уточнить формулировки и ситуацию.'));
 const allhigh=$('#more-evidence');allhigh.textContent=high.length>6?`Показаны первые 6 из ${high.length} высоко оценённых пунктов. В скачанном файле будут все ответы.`:'';
 const ranked=r.scales.filter(a=>a.mean!==null).sort((a,b)=>b.mean-a.mean);const cutoff=ranked[1]?.mean;const lead=cutoff===undefined?ranked:ranked.filter(a=>a.mean>=cutoff);
 $('#word-hint').textContent=lead.length?`Для размышления: ${lead.map(a=>a.label.toLowerCase()).join(', ')}. Это названия шкал. Твои два слова могут быть другими: например, свобода, мастерство, близость.`:'Начни со своей ситуации. Какие две вещи тебе особенно важно сохранить?';
 for(let i=0;i<2;i++)$('#value-'+i).value=String(state.words[i]||'');$('#episode').value=String(state.episode||'');$('#draft').value=String(state.draft||'');$('#draft-box').hidden=!state.draft;
 $('#limits').textContent=r.sufficient?`Заполнено оценок: ${r.count} из 24. Три пункта на аспект описывают самоотчёт о важности. Рабочая роль, усталость и желаемый образ себя тоже могут влиять на ответы. Для проверки возьми недавний эпизод и найди хотя бы одно несовпадение с результатом.`:'Неизвестные ответы остаются неизвестными. Пропуск не считается нулевой оценкой и не доказывает противоположное предпочтение.';
 focus($('#result-title'));save();
}
function buildDraft(){const r=score(state.answers);const openings=['Андрей, привет! Прошёл тест про ценностные предпочтения.','Привет, Андрей. Хочу обсудить результат опроса про ценности.','Андрей, здравствуйте! Собрал наблюдения после теста ценностей.'];const words=state.words.map(x=>String(x||'').trim()).filter(Boolean);let text=openings[Math.floor(Math.random()*openings.length)];text+='\n\nМои два слова: '+(words.length?words.join(' и '):'[пока хочу уточнить]')+'.';
 text+='\nПо опросу: '+(r.status==='leading'?`ближе сочетание «${r.ranking[0].name}», это рабочая гипотеза.`:r.status==='close'?`близки сочетания: ${r.contenders.map(q=>q.name).join(', ')}.`:r.status==='balanced'?'выраженного квадрального предпочтения нет.':'данных для сравнения пока недостаточно.');
 const highest=r.scales.filter(a=>a.mean!==null&&a.mean>=3);text+='\nВысоко оценил: '+(highest.length?highest.map(a=>a.label.toLowerCase()).join(', '):'[пока нет шкал со средним баллом от 3]')+'.';text+='\n\nМой пример: '+(state.episode.trim()||'[добавлю ситуацию: что выбирал, что сделал и почему]');text+='\n\nХочу понять, что здесь устойчивое, а что связано с текущей ситуацией. Где результат со мной не совпадает?\n\nОпрос: https://indikov.ru/values/';return text;}
function report(){const r=score(state.answers);return ['Ценности: соционическая линза',VERSION,'Дата сохранения: '+new Date().toLocaleDateString('ru-RU'),'','Мои слова: '+state.words.join(' / '),'Мой пример: '+state.episode,'','Шкалы (среднее от 0 до 4):',...r.scales.map(a=>`${a.label}: ${a.mean===null?'нет данных':a.mean.toFixed(2)} (${a.count}/3)`),'','Квадральные сочетания:',...(r.sufficient?r.ranking.map(q=>`${q.name}: ${q.value.toFixed(2)} / 4`):['Недостаточно данных']),'','Баллы описывают ответы, а не вероятность типа. Авторский опрос, психометрическая проверка не проводилась.','', 'Все пункты:',...questions.map(q=>`${q.text}\nОтвет: ${state.answers[q.id]==='skip'?'не знаю':state.answers[q.id]??'нет ответа'}`),'','Черновик обсуждения:',state.draft,'','https://indikov.ru/values/'].join('\n');}
$('#start').textContent=Object.keys(state.answers).length?'Продолжить с сохранёнными ответами':'Начать тест';
$('#start').addEventListener('click',()=>{event('values_start');showQuestions();});
$('#previous').addEventListener('click',()=>{if(state.step>0)state.step--;save();showQuestions();});
$('#quiz-form').addEventListener('submit',e=>{e.preventDefault();const missing=questions.slice(state.step*6,state.step*6+6).find(q=>!Object.hasOwn(state.answers,q.id));if(missing){$('#quiz-error').textContent='Отметь каждый пункт. Если не можешь выбрать, есть ответ «Не знаю».';focus($('#q-'+missing.id+' legend'));return;}if(state.step<3){state.step++;save();showQuestions();}else {event('values_complete');showResult();}});
$('#edit').addEventListener('click',()=>{state.step=0;showQuestions();});
for(let i=0;i<2;i++)$('#value-'+i).addEventListener('input',e=>{state.words[i]=e.target.value;save();});
$('#episode').addEventListener('input',e=>{state.episode=e.target.value;save();});
$('#make-draft').addEventListener('click',()=>{state.draft=buildDraft();$('#draft').value=state.draft;$('#draft-box').hidden=false;event('values_draft');save();focus($('#draft'));});
$('#draft').addEventListener('input',e=>{state.draft=e.target.value;save();});
$('#copy').addEventListener('click',async()=>{try{await navigator.clipboard.writeText($('#draft').value);$('#copy-status').textContent='Текст скопирован. Теперь открой Telegram и вставь его в сообщение.';}catch{$('#draft').select();$('#copy-status').textContent='Автокопирование недоступно. Текст выделен: скопируй его вручную.';}});
$('#download').addEventListener('click',()=>{const url=URL.createObjectURL(new Blob([report()],{type:'text/plain;charset=utf-8'}));const a=el('a');a.href=url;a.download='moi-cennosti.txt';document.body.append(a);a.click();a.remove();$('#report-text').value=report();$('#report-box').hidden=false;setTimeout(()=>URL.revokeObjectURL(url),1000);event('values_download');});
$('#reset').addEventListener('click',()=>{$('#reset-confirm').hidden=false;});
$('#cancel-reset').addEventListener('click',()=>{$('#reset-confirm').hidden=true;});
$('#confirm-reset').addEventListener('click',()=>{state=empty();try{localStorage.removeItem(storageKey);}catch{}$('#reset-confirm').hidden=true;$('#result').hidden=true;$('#quiz').hidden=true;$('#intro').hidden=false;$('#start').textContent='Начать тест';$('#save-status').textContent='Ответы и заметки удалены из этого браузера.';focus($('#intro-title'));});
