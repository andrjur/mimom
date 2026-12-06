"""Read-only numerical audit. Never export raw prompts, instructions or secrets."""
import argparse
import json
from pathlib import Path
import re


def inspect(session, job):
    latest, active, catalog, steps, outputs = None, False, None, [], []
    prompt_chars, continuity_chars, selected = None, None, set()
    skill_names, catalog_chars = [], None
    for line in session.open(encoding='utf-8'):
        try: event = json.loads(line)
        except ValueError: continue
        payload = event.get('payload') or {}
        if event.get('type') == 'response_item' and payload.get('type') == 'message':
            text = '\n'.join(c.get('text', '') for c in payload.get('content', []) if c.get('type') in ('input_text', 'output_text'))
            if payload.get('role') == 'developer' and '### Available skills' in text:
                catalog = text.split('### Available skills', 1)[1].split('</skills_instructions>', 1)[0]
            if payload.get('role') == 'user':
                active = ('telegram-jobs/'+job+'/output') in text.replace('\\', '/')
                if active:
                    prompt_chars = len(text)
                    starts = [text.find(marker) for marker in ('Недавняя текстовая переписка этого пользователя',
                        'Выбранные фрагменты переписки с резервным движком')]
                    start = min((value for value in starts if value >= 0), default=-1)
                    end = text.find('При повторной попытке сначала проверь')
                    continuity_chars = end-start if 0 <= start < end else 0
                    if catalog:
                        skill_names = re.findall(r'^- (.+?): .*?\(file:', catalog, re.M)
                        catalog_chars = len(catalog)
        if event.get('type') == 'event_msg' and payload.get('type') == 'token_count':
            usage = (payload.get('info') or {}).get('total_token_usage')
            if isinstance(usage, dict):
                if active and latest and usage.get('input_tokens') != latest.get('input_tokens'):
                    delta = {k: usage[k]-latest[k] for k in ('input_tokens', 'cached_input_tokens', 'output_tokens', 'reasoning_output_tokens')
                             if type(usage.get(k)) is int and type(latest.get(k)) is int}
                    if all(v >= 0 for v in delta.values()): steps.append(delta)
                latest = usage
        if active and event.get('type') == 'response_item':
            if payload.get('type') in ('function_call', 'custom_tool_call'):
                value = payload.get('arguments', payload.get('input', ''))
                if isinstance(value, str):
                    selected.update(re.findall(r'([A-Za-z0-9_-]+)/SKILL\.md', value.replace('\\\\','/')))
            if payload.get('type') in ('function_call_output', 'custom_tool_call_output'):
                outputs.append(len(str(payload.get('output', ''))))
        if active and event.get('type') == 'event_msg' and payload.get('type') == 'task_complete': break
    if not steps: raise ValueError('Completed task with counters not found')
    totals = {k: sum(row.get(k, 0) for row in steps) for k in steps[0]}
    return {'job': job, 'counted_model_requests': len(steps), 'requests': steps, 'totals': totals,
            'uncached_input_tokens': totals['input_tokens']-totals['cached_input_tokens'],
            'prepared_user_prompt_chars': prompt_chars, 'reserve_continuity_block_chars': continuity_chars,
            'tool_output_chars': outputs, 'skill_catalog_chars': catalog_chars,
            'skill_catalog_entry_count': len(skill_names), 'skill_catalog_unique_names': list(dict.fromkeys(skill_names)),
            'selected_skill_documents_observed': sorted(selected),
            'note': 'Characters are not tokens. Cached counters cannot identify semantic cache contents.'}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--job', default='queue-293')
    parser.add_argument('--thread', default='01a18bf5-33fd-7882-84c0-85b6712f5c73')
    args = parser.parse_args()
    if not re.fullmatch(r'queue-\d+', args.job) or not re.fullmatch(r'[0-9a-f-]{36}', args.thread):
        raise SystemExit('Invalid job or thread identifier')
    session = next((Path.home()/'.codex/sessions').rglob('*'+args.thread+'.jsonl'))
    result = inspect(session, args.job)
    folder = Path(__file__).resolve().parent.parent/'outputs'
    target = folder/('context-audit-'+args.job+'.json')
    target.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    inventory = folder/('skill-inventory-'+args.job+'.md')
    inventory.write_text('# Каталог навыков в снимке '+args.job+'\n\n'
        'В начальном каталоге '+str(result['skill_catalog_entry_count'])+' записей и '
        +str(len(result['skill_catalog_unique_names']))+' уникальных имён. '
        'Это названия, описания и пути, а не полный текст всех SKILL.md. '
        'В вызовах инструментов замечены документы: '+', '.join(result['selected_skill_documents_observed'])+'.\n\n'
        +'\n'.join(str(i)+'. '+name for i, name in enumerate(result['skill_catalog_unique_names'], 1))+'\n', encoding='utf-8')
    print(json.dumps({'report': str(target), 'inventory': str(inventory), 'requests': len(result['requests']), 'totals': result['totals']}))


if __name__ == '__main__': main()
