"""Build a portable reference library without changing installed skills or user edits."""
import hashlib
import json
from pathlib import Path
import re
import shutil

CATALOG=Path('D:/obsidian_gtd_vault-main/Второй мозг/07 Навыки/Каталог')
TEXT={'.md','.txt','.yaml','.yml','.json','.py','.js','.mjs','.ts','.tsx','.html','.css','.toml','.csv'}
SKIP={'.git','node_modules','__pycache__','.venv','.env','credentials','secrets'}


def metadata(text):
    result={}; key=None
    for line in text.split('---',2)[1].splitlines() if text.startswith('---') else []:
        match=re.match(r'^([\w-]+):\s*(.*)$',line)
        if match:
            key,value=match.groups();result[key]=value.strip().strip('"\'')
        elif key and line.startswith('  '):result[key]+=' '+line.strip()
    return result


def digest(content):return hashlib.sha256(content).hexdigest()


def sync(catalog=CATALOG,roots=None):
    catalog=Path(catalog); library=catalog/'Библиотека'; library.mkdir(parents=True,exist_ok=True)
    index_file=catalog/'skill-library.json'
    old=json.loads(index_file.read_text(encoding='utf-8')) if index_file.exists() else {'skills':[]}
    previous={s['id']:s for s in old['skills']}
    candidates={}
    for card in catalog.rglob('*.md'):
        if library in card.parents:continue
        meta=metadata(card.read_text(encoding='utf-8',errors='replace'))
        origin=Path(meta.get('origin',''))
        if origin.is_file() and origin.name=='SKILL.md':
            candidates[str(origin.resolve()).casefold()]={'path':origin,'description':meta.get('description_ru',''),
                'group':meta.get('skill_group','Локальные'),'card':str(card)}
    if roots is None:
        roots=[Path('C:/Users/Huawei/.codex/skills'),Path('C:/Users/Huawei/.agents/skills'),Path('C:/Users/Huawei/.codex/plugins/cache')]
    for root in roots:
        for source in root.rglob('SKILL.md'):
            key=str(source.resolve()).casefold()
            candidates.setdefault(key,{'path':source,'group':'Установленные','description':''})
    entries=[];conflicts=[]
    for item in sorted(candidates.values(),key=lambda p:str(p['path']).casefold()):
        source=item['path']; meta=metadata(source.read_text(encoding='utf-8',errors='replace'))
        slug=re.sub(r'[^\w.-]+','-',source.parent.name).strip('-')
        identifier=slug+'-'+digest(str(source.resolve()).casefold().encode())[:8]
        folder=library/identifier;folder.mkdir(exist_ok=True)
        old_files=previous.get(identifier,{}).get('managed_files',{})
        managed={}
        for file in source.parent.rglob('*'):
            relative=file.relative_to(source.parent)
            if file.is_symlink() or any(p in SKIP or p.startswith('.') for p in relative.parts):continue
            if not file.is_file() or file.suffix.casefold() in ('.key','.pem','.pfx','.sqlite3','.log'):continue
            target=folder/relative;target.parent.mkdir(parents=True,exist_ok=True)
            content=file.read_bytes()
            if file.suffix.casefold() in TEXT:
                try:content=content.decode('utf-8').replace(chr(0x2014),'-').encode('utf-8')
                except UnicodeError:pass
            before=old_files.get(relative.as_posix())
            if target.exists() and digest(target.read_bytes()) not in (before,digest(content)):
                conflicts.append(str(target));managed[relative.as_posix()]=before
                continue
            target.write_bytes(content);managed[relative.as_posix()]=digest(content)
        name=meta.get('name',source.parent.name)
        entries.append({'id':identifier,'name':name,'aliases':list(dict.fromkeys([name,source.parent.name])),
            'description':(item['description'] or meta.get('description','')).replace(chr(0x2014),'-'),
            'group':item['group'],'entry':str((folder/'SKILL.md').relative_to(catalog)),
            'origin':str(source),'card':item.get('card'),'managed_files':managed})
    data={'version':1,'skills':entries,'conflicts_preserved':conflicts}
    temporary=index_file.with_suffix('.tmp');temporary.write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding='utf-8');temporary.replace(index_file)
    lines=['# Локальная библиотека навыков','',
        'Полные копии инструкций, справок, шаблонов и вспомогательных файлов. Установленные навыки не меняются.',
        'Редактировать можно копии в папке «Библиотека». При синхронизации такие правки сохраняются, конфликты перечисляются в skill-library.json.',
        'Код и бинарные материалы хранятся как справочные файлы. В Gonka автоматически передаются только выбранные текстовые инструкции и подходящие Markdown-справки.',
        '', 'Навыков: '+str(len(entries))+'.','']
    for skill in entries:
        lines.append('- ['+skill['name']+'](<'+skill['entry'].replace('\\','/')+'>): '+skill['description'])
    (catalog/'Библиотека навыков.md').write_text('\n'.join(lines),encoding='utf-8')
    return data


if __name__=='__main__':
    result=sync();print('Skills:',len(result['skills']),'Local edits preserved:',len(result['conflicts_preserved']))
