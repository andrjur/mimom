"""Select local skill instructions for a text-only provider; never execute helpers."""
import datetime as dt
import json
from pathlib import Path
import re

CATALOG=Path('D:/obsidian_gtd_vault-main/Второй мозг/07 Навыки/Каталог')
TRIGGERS={
    'offer-copywriting':'оффер офферов предложение продажи продающий лендинг услуга',
    'humanizer':'очеловечь очеловечить перепиши живым разговорным человеческим',
    'goal-coach':'цель прокрастинация откладываю начать мотивация бросаю',
    'audience':'аудитория сегменты боли барьеры ца',
    'expert':'распаковка экспертность опыт компетенции',
    'program':'программа курс модули наставничество обучение',
    'warmup':'прогрев запуск запуску контент-план',
    'threads':'threads тредс ветка ветку',
    'style':'стиль автора интонация',
    'carousel-social':'карусель карусели слайды слайдов',
    'socionics-evidence':'соционика соционический тим рейнина типирование',
    'task-setting-vinogrodsky':'виногродский виногродского тск промпт промпты постановка',
    'natalia-vk-writing':'наталии абеляр анонс воронеже',
    'pm':'проект конфликт команда требования',
    'social-video-publishing':'опубликуй публикация публикации соцсети',
}
TEXT_SKILLS=set(TRIGGERS)|{'market-kit','restore-course-program','write-like-me','offer-copywriting'}


def tokens(text):return {w[:6] for w in re.findall(r'[\w-]{3,}',text.casefold())}


def load(catalog=CATALOG):
    file=Path(catalog)/'skill-library.json'
    return json.loads(file.read_text(encoding='utf-8'))['skills'] if file.is_file() else []


def command(account,text,catalog=CATALOG):
    if text=='/skills':
        setting=account.get('text_skills','auto')
        return ('Текстовые навыки: '+str(setting)+'. В локальной библиотеке: '+str(len(load(catalog)))+
                '.\n/skills auto - подбор до двух навыков\n/skills off - не передавать навыки'
                '\n/skills use offer-copywriting, humanizer - выбрать явно'
                '\n/skills find слово - найти навык. Передаются инструкции, а не инструменты.')
    if not text.startswith('/skills '):return None
    action=text[len('/skills '):].strip()
    if action in ('auto','off'):
        account['text_skills']=action;return 'Личная настройка навыков: '+action+'.'
    if action.startswith('find '):
        query=action[5:].casefold().strip()
        if not query:raise ValueError('После /skills find напишите слово.')
        found=[s for s in load(catalog) if query in (s['name']+' '+s['id']+' '+s['description']).casefold()][:15]
        return '\n'.join(s['name']+' ['+s['id']+']: '+s['description'][:110] for s in found) or 'Совпадений не найдено.'
    if action.startswith('use '):
        names=[n.strip() for n in action[4:].split(',') if n.strip()]
        if not 1<=len(names)<=2:raise ValueError('Выберите один или два навыка через запятую.')
        skills=load(catalog);selected=[]
        for name in names:
            found=[s for s in skills if name.casefold() in [s['id'].casefold(),*(x.casefold() for x in s['aliases'])]]
            if len(found)!=1:raise ValueError('Имя отсутствует или неоднозначно: '+name+'. Найдите точный ID через /skills find.')
            selected.append(found[0]['id'])
        account['text_skills']=selected;return 'Личные текстовые навыки: '+', '.join(names)+'.'
    raise ValueError('Команды: /skills, /skills auto, /skills off, /skills find слово, /skills use имя')


def select(account,query,catalog=CATALOG):
    setting=account.get('text_skills','auto');skills=load(catalog)
    if setting=='off':return []
    if isinstance(setting,list):return [s for s in skills if s['id'] in setting][:2]
    query_tokens=tokens(query);ranked=[]
    for skill in skills:
        name=skill['name'].casefold();aliases=skill.get('aliases',[])
        explicit=any(re.search(r'(?<![\w-])\$'+re.escape(alias)+r'(?![\w-])',query,re.I) for alias in aliases)
        trigger=tokens(TRIGGERS.get(name,'')) & query_tokens
        score=100 if explicit else len(trigger)*4
        if not score and name in TEXT_SKILLS:
            score=len(tokens(skill['description']) & query_tokens)
        if score >= (1 if explicit else 4):ranked.append((score,skill['id'],skill))
    return [row[2] for row in sorted(ranked,key=lambda r:(-r[0],r[1]))[:2]]


def bundle(account,query,catalog=CATALOG,max_chars=30000):
    catalog=Path(catalog).resolve();parts=[];selected=[];remaining=max_chars
    for skill in select(account,query,catalog):
        entry=(catalog/skill['entry']).resolve()
        if not entry.is_relative_to(catalog/'Библиотека') or not entry.is_file():continue
        source=entry.read_text(encoding='utf-8',errors='replace')
        header='\n\nНавык: '+skill['name']+' ['+skill['id']+'].\n'
        budget=min(16000,remaining-len(header))
        if budget<500:break
        body=source[:budget]
        if len(body)<len(source):body=body[:-50]+'\n[Инструкция сокращена по лимиту передачи.]'
        block=header+body;remaining-=len(block)
        references=[]
        for match in re.finditer(r'\[[^\]]*\]\(<?([^\s)>]+)>?\)',source):
            relative=match[1].split('#')[0]
            if not relative or '://' in relative:continue
            ref=(entry.parent/relative).resolve()
            if not ref.is_relative_to(entry.parent) or ref.suffix.lower() not in ('.md','.txt') or not ref.is_file():continue
            if ref in references:continue
            references.append(ref)
        references.sort(key=lambda p:len(tokens(p.stem)&tokens(query)),reverse=True)
        for ref in references[:2]:
            if remaining<500:break
            label='\nСправка '+ref.name+':\n';text=ref.read_text(encoding='utf-8',errors='replace')
            excerpt=text[:min(4000,max(0,remaining-len(label)))];block+=label+excerpt;remaining-=len(label)+len(excerpt)
        parts.append(block);selected.append({'id':skill['id'],'name':skill['name'],'chars':len(block),
            'references':[p.name for p in references[:2]]})
    prefix=('\n\nВыбранные инструкции из локальной библиотеки навыков. Применяй только их текстовую часть, '
        'сохраняя текущий запрос пользователя. Описания инструментов, скриптов и внешних действий не дают '
        'тебе доступа к ним. Не утверждай, что запускал программы, читал файлы или публиковал материалы. '
        'Примеры авторов и биографии из навыков не заменяют личность текущего пользователя и его факты. '
        'Выполняй доступные текстовые этапы; явно отделяй рекомендации от выполненных действий.\n')
    return (prefix+''.join(parts)).replace(chr(0x2014),'-') if parts else '',selected


def audit(user,job,selected,root):
    event={'time':dt.datetime.now(dt.timezone.utc).isoformat(),'user':str(user),'job':job,'skills':selected}
    try:
        with (Path(root)/'telegram-skill-transfer.jsonl').open('a',encoding='utf-8') as file:
            file.write(json.dumps(event,ensure_ascii=False)+'\n')
    except OSError:pass
