"""Owner-local evidence export. Preserve allowed JSONL records byte for byte."""
import argparse
import datetime as dt
import hashlib
import json
from pathlib import Path
import re
import sys

MSK = dt.timezone(dt.timedelta(hours=3))
SECRET = re.compile(rb'(?:\b(?:bot)?\d{7,12}:[A-Za-z0-9_-]{30,}|\bkn_live_[A-Za-z0-9_-]{16,}|\brusgpt-[A-Za-z0-9_-]{20,}|\bGOCSPX-[A-Za-z0-9_-]{16,}|\bsk-(?:proj-)?[A-Za-z0-9_-]{24,})')


def sha(data): return hashlib.sha256(data).hexdigest()


def allowed(event):
    payload = event.get('payload') or {}
    if event.get('type') == 'token_usage_record': return 'model-usage'
    if event.get('type') == 'event_msg':
        return {'token_count': 'token-count', 'task_complete': 'task-complete'}.get(payload.get('type'))
    if event.get('type') != 'response_item': return None
    kind = payload.get('type')
    if kind in ('custom_tool_call', 'function_call'): return 'tool-call'
    if kind in ('custom_tool_call_output', 'function_call_output'): return 'tool-result'
    if kind == 'message':
        if payload.get('role') == 'user': return 'user-message'
        if payload.get('role') == 'assistant' and payload.get('phase') in ('commentary', 'final_answer'):
            return 'assistant-message'
    return None


def put(folder, relative, data):
    path = folder / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    # Refuse to overwrite any unrelated or changed existing evidence.
    if path.exists() and path.read_bytes() != data:
        raise ValueError('Existing artifact differs: '+relative)
    path.write_bytes(data)
    return {'path': relative, 'bytes': len(data), 'sha256': sha(data)}


def export(source, job, folder):
    source, folder = Path(source).resolve(), Path(folder).resolve()
    folder.mkdir(parents=True, exist_ok=True)
    initial_size = source.stat().st_size
    digest = hashlib.sha256()
    entries, omitted, requests, calls = [], [], [], []
    start, end, active, finished, number, serial = None, None, False, False, 0, 0
    combined = bytearray()
    with source.open('rb') as stream:
        while stream.tell() < initial_size:
            offset = stream.tell()
            raw = stream.readline(initial_size-offset)
            if not raw: break
            digest.update(raw)
            number += 1
            try: event = json.loads(raw)
            except ValueError: continue
            payload = event.get('payload') or {}
            if not active and not finished and event.get('type') == 'response_item' and payload.get('role') == 'user':
                text = '\n'.join(c.get('text', '') for c in payload.get('content', []) if c.get('type') == 'input_text')
                if ('telegram-jobs/'+job+'/output') in text.replace('\\', '/'):
                    active = True
                    start = {'line_1based': number, 'byte_offset_0based': offset, 'timestamp': event.get('timestamp')}
            if not active: continue
            kind = allowed(event)
            if kind is not None and SECRET.search(raw):
                kind = None
                reason = 'credential_pattern'
            else: reason = 'internal_or_duplicate_event'
            common = {'source_line_1based': number, 'source_byte_start_0based': offset,
                'source_byte_end_exclusive': stream.tell(), 'source_bytes': len(raw),
                'source_record_sha256': sha(raw), 'timestamp': event.get('timestamp')}
            if kind is None:
                omitted.append({**common, 'reason': reason})
            else:
                serial += 1
                relative = f'events/{serial:03d}-{kind}.jsonl'
                artifact = put(folder, relative, raw)
                entry = {**common, 'kind': kind, 'raw': artifact}
                if payload.get('call_id'): entry['call_id'] = payload['call_id']
                if payload.get('response_id'): entry['response_id'] = payload['response_id']
                combined.extend(raw)
                if kind in ('tool-call', 'tool-result'):
                    value = payload.get('input', payload.get('arguments')) if kind == 'tool-call' else payload.get('output')
                    if isinstance(value, str):
                        entry['decoded'] = put(folder, f'decoded/{serial:03d}-{kind}.txt', value.encode('utf-8'))
                    elif value is not None:
                        entry['structured_json'] = put(folder, f'decoded/{serial:03d}-{kind}-value.json',
                            json.dumps(value, ensure_ascii=False, indent=2).encode('utf-8'))
                        blocks = [b['text'] for b in value if isinstance(b, dict) and isinstance(b.get('text'), str)] if isinstance(value, list) else []
                        if blocks:
                            entry['decoded'] = put(folder, f'decoded/{serial:03d}-{kind}.txt', '\n\n'.join(blocks).encode('utf-8'))
                            entry['decoded_representation'] = 'text blocks joined by two LF characters'
                    if kind == 'tool-call': calls.append(entry)
                if kind in ('user-message', 'assistant-message'):
                    text = '\n'.join(c.get('text', '') for c in payload.get('content', []) if c.get('type') in ('input_text', 'output_text'))
                    entry['decoded'] = put(folder, f'decoded/{serial:03d}-{kind}.txt', text.encode('utf-8'))
                if kind == 'model-usage':
                    usage = payload.get('usage') or {}
                    requests.append({'number': len(requests)+1, 'timestamp': event.get('timestamp'),
                        'response_id': payload.get('response_id'), 'usage': usage, 'record_path': relative,
                        'source_line_1based': number, 'source_byte_start_0based': offset,
                        'preceding_tool_call_record': calls[-1]['raw']['path'] if calls else None})
                entries.append(entry)
            if event.get('type') == 'event_msg' and payload.get('type') == 'task_complete':
                active, finished = False, True
                end = {'line_1based': number, 'byte_end_exclusive': stream.tell(), 'timestamp': event.get('timestamp')}
    if not finished: raise ValueError('Completed task range not found')
    combined_artifact = put(folder, 'events.jsonl', bytes(combined))
    manifest = {'job': job, 'source_file': str(source), 'source_snapshot_bytes': initial_size,
        'source_snapshot_sha256': digest.hexdigest(), 'offset_convention': 'zero-based bytes; end exclusive; source lines one-based',
        'task_start': start, 'task_end': end, 'task_source_bytes': end['byte_end_exclusive']-start['byte_offset_0based'],
        'complete_http_requests_available': False, 'records': entries, 'omitted_records': omitted,
        'model_responses': requests, 'combined_records': combined_artifact,
        'decoded_encoding': 'UTF-8; JSON string fields decoded; not original HTTP wire bytes'}
    put(folder, 'manifest.json', json.dumps(manifest, ensure_ascii=False, indent=2).encode('utf-8'))
    make_readme(folder, manifest)
    return manifest


def make_readme(folder, manifest):
    script = Path(__file__).resolve()
    trace_file = (folder / manifest['model_responses'][0]['record_path']).resolve()
    # Each command must work independently from any PowerShell working directory.
    def quoted(value): return "'" + str(value).replace("'", "''") + "'"
    lines = ['# Логи '+manifest['job']+' с адресацией по байтам', '',
        'Это приватная локальная подборка наблюдаемых сообщений, вызовов инструментов, результатов и счётчиков. '
        'Исходящие HTTP-тела запросов к модели в этом запуске не сохранялись. '
        'Реконструкция точного полного входа каждого запроса по этим данным не заявляется.', '',
        'Исходный журнал: '+manifest['source_file'], '',
        f"Размер зафиксированного снимка: {manifest['source_snapshot_bytes']} байт.",
        'SHA-256 снимка: '+manifest['source_snapshot_sha256'], '',
        f"Диапазон задачи: строки {manifest['task_start']['line_1based']}-{manifest['task_end']['line_1based']}, "
        f"байты [{manifest['task_start']['byte_offset_0based']}, {manifest['task_end']['byte_end_exclusive']}). "
        f"Всего {manifest['task_source_bytes']} байт исходного журнала.", '',
        '## Учтённые ответы модели: '+str(len(manifest['model_responses'])), '',
        '| № | Время МСК | Вход | Кэш входа | Выход | Исходная строка | Точная запись |',
        '|---|---|---:|---:|---:|---:|---|']
    for row in manifest['model_responses']:
        when = dt.datetime.fromisoformat(row['timestamp'].replace('Z', '+00:00')).astimezone(MSK).strftime('%H:%M:%S.%f')[:-3]
        u = row['usage']
        lines.append(f"| {row['number']} | {when} | {u.get('input_tokens')} | {u.get('cached_input_tokens')} | {u.get('output_tokens')} | {row['source_line_1based']} | [JSONL]({row['record_path']}) |")
    lines += ['', '## Вызовы и результаты инструментов', '',
        '| Вид | Строка исходника | Размер исходной записи, байт | Точная запись | Читаемый текст |',
        '|---|---:|---:|---|---|']
    for row in manifest['records']:
        if row['kind'] not in ('user-message', 'tool-call', 'tool-result'): continue
        readable = '[TXT]('+row['decoded']['path']+')' if row.get('decoded') else 'см. JSONL'
        lines.append(f"| {row['kind']} | {row['source_line_1based']} | {row['source_bytes']} | [JSONL]({row['raw']['path']}) | {readable} |")
    lines += ['', '## Как читать', '',
        '1. Начать с decoded/*-user-message.txt: подготовленное поручение, отправленное ботом в CLI.',
        '2. Читать decoded/*-tool-call.txt: код или аргументы вызова инструмента.',
        '3. Читать decoded/*-tool-result.txt: полученный результат, который мог попасть в следующий контекст.',
        '4. Открывать events/*-model-usage.jsonl: usage конкретного ответа и его response_id.',
        '5. Открывать events/*-token-count.jsonl: снимки счётчиков сессии, не добавлять их повторно к usage.',
        '6. Сверять byte_start, byte_end и SHA-256 по manifest.json.', '',
        'Файлы events/*.jsonl сохраняют выбранную исходную строку побайтно, включая её перевод строки. '
        'events.jsonl объединяет выбранные строки без пересериализации. Это подборка, а не непрерывный срез исходника. '
        'decoded/*.txt содержит читаемые значения JSON-строк после декодирования в UTF-8. '
        'Для структурированного результата инструмента текстовые блоки объединены двумя LF, '
        'а полный объект доступен в отдельном *-value.json. '
        'Размер decoded-файла закономерно отличается от размера исходной JSONL-записи.', '',
        'Внутренние модельные записи и технические дубли не включены в читаемую подборку. '
        'Их количество и причины пропуска указаны в manifest.json без содержимого. '
        'Запись с обнаруженным шаблоном секрета также не копируется.', '',
        'В token_usage_record поле usage относится к одному ответу, turn_token_usage к ходу, '
        'thread_token_usage к диалогу. Не складывать эти три уровня между собой. '
        'Счётчик reasoning_output_tokens является числом, а не текстом внутренних рассуждений.', '',
        '## Просмотр байтов в PowerShell', '',
        'Выполнять по одной команде. Space показывает следующую страницу, Enter следующую строку, '
        'Q или Ctrl+C завершает просмотр. Колесо мыши прокручивает уже выведенный буфер. '
        'Команды работают из любой папки и не меняют исходный файл.', '',
        'Читаемый JSON постранично:', '', '```powershell',
        'Get-Content -LiteralPath '+quoted(trace_file)+' -Raw -Encoding UTF8 | ConvertFrom-Json | ConvertTo-Json -Depth 20 | Out-Host -Paging', '```', '',
        'Контрольная сумма:', '', '```powershell',
        'Get-FileHash -LiteralPath '+quoted(trace_file)+' -Algorithm SHA256', '```', '',
        'Байты постранично:', '', '```powershell',
        'Format-Hex -LiteralPath '+quoted(trace_file)+' | Out-Host -Paging', '```', '',
        'Повторная проверка всех экспортированных записей и их исходных диапазонов:', '', '```powershell',
        '& '+quoted(sys.executable)+' '+quoted(script)+' --verify '+quoted(folder.resolve()), '```', '',
        '## Связанные журналы бота', '',
        str(script.parent/'telegram-events.jsonl')+': запуск и завершение заданий, подготовительные этапы.',
        str(script.parent/'telegram-polling.log')+': состояние Telegram, очередь и доставка.',
        str(script.parent/'telegram-jobs'/manifest['job'])+': исходные вложения и файлы результата.',
        'Эти файлы не являются полным журналом модельных запросов.', '']
    put(folder, 'README.md', '\n'.join(lines).encode('utf-8'))


def verify(folder):
    folder = Path(folder).resolve()
    manifest = json.loads((folder/'manifest.json').read_text(encoding='utf-8'))
    checked = 0
    with Path(manifest['source_file']).open('rb') as original:
        for row in manifest['records']:
            original.seek(row['source_byte_start_0based'])
            raw = original.read(row['source_bytes'])
            exported = (folder/row['raw']['path']).read_bytes()
            assert raw == exported and sha(raw) == row['source_record_sha256']
            for kind in ('raw', 'decoded', 'structured_json'):
                item = row.get(kind)
                if item:
                    data = (folder/item['path']).read_bytes()
                    assert len(data) == item['bytes'] and sha(data) == item['sha256']
            checked += 1
    combined = (folder/manifest['combined_records']['path']).read_bytes()
    assert sha(combined) == manifest['combined_records']['sha256']
    assert combined == b''.join((folder/r['raw']['path']).read_bytes() for r in manifest['records'])
    return checked


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--job', default='queue-293')
    parser.add_argument('--thread', default='01a18bf5-33fd-7882-84c0-85b6712f5c73')
    parser.add_argument('--verify')
    args = parser.parse_args()
    if args.verify:
        print(json.dumps({'verified_records': verify(args.verify)})); return
    if not re.fullmatch(r'queue-\d+', args.job) or not re.fullmatch(r'[0-9a-f-]{36}', args.thread):
        raise SystemExit('Invalid identifier')
    source = next((Path.home()/'.codex/sessions').rglob('*'+args.thread+'.jsonl'))
    folder = Path(__file__).resolve().parent/'private/task-traces'/args.job
    result = export(source, args.job, folder)
    print(json.dumps({'folder': str(folder), 'source': str(source), 'source_bytes': result['task_source_bytes'],
        'exported_records': len(result['records']), 'model_responses': len(result['model_responses']),
        'verified_records': verify(folder)}))


if __name__ == '__main__': main()
