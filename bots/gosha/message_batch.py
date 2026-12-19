"""Prepare every item in a combined request, preserving order and attachments."""
import json
import re

from media_transport import MediaTooLarge
from reliable_delivery import atomic_json

DEFAULT_PROMPT = 'Обработай вложение и ответь по существу.'


class NeedsInput(ValueError):
    needs_input = True


def input_warning(job):
    """Deterministic delivery guard, also used when resuming a ready result."""
    path = job / 'input-manifest.json'
    if not path.exists():
        return ''
    manifest = json.loads(path.read_text(encoding='utf-8'))
    missing = [entry for entry in manifest['attachments'] if entry['status'] == 'unavailable']
    if not missing:
        return ''
    names = ', '.join(entry['name'] for entry in missing)
    return ('Неполный комплект материалов. Не получены: ' + names + '. '
            'Результат основан только на доступных текстах и файлах. '
            'Эти вложения ещё нужно передать отдельно; они не изучены.')


def prepare(messages, inbound, transcription_dir, download, transcribe):
    sections = []
    scope_parts = []
    manifest = {'version': 1, 'state': 'preparing', 'attachments': []}
    manifest_path = transcription_dir.parent / 'input-manifest.json'
    atomic_json(manifest_path, manifest)
    for number, item in enumerate(messages, 1):
        prompt, attachment = str(item[1]), item[2]
        scope_text = '' if prompt == DEFAULT_PROMPT else prompt
        section = ['Сообщение ' + str(number) + ':', prompt]
        if attachment:
            file_id, name, category, *metadata = attachment
            safe_name = re.sub(r'[^\w.\-]', '_', name, flags=re.UNICODE)[:100] or 'file'
            path = inbound / (str(number).zfill(2) + '-' + safe_name)
            entry = {'message': number, 'name': safe_name, 'category': category,
                     'size': metadata[0] if metadata else None, 'status': 'downloading'}
            manifest['attachments'].append(entry)
            atomic_json(manifest_path, manifest)
            try:
                download(file_id, path, entry['size'], category)
            except MediaTooLarge as exc:
                entry.update(status='unavailable', reason='cloud_size_limit')
                section.append('Вложение НЕ получено и НЕ изучено: ' + safe_name + '. ' + str(exc))
                if scope_text:
                    scope_parts.append(scope_text)
                sections.append('\n'.join(section))
                atomic_json(manifest_path, manifest)
                continue
            except Exception as exc:
                # Retry transport failures normally; never turn them into a successful draft.
                entry.update(status='retryable_error', error_kind=type(exc).__name__)
                manifest['state'] = 'interrupted'
                atomic_json(manifest_path, manifest)
                raise
            entry.update(status='available', path=str(path))
            atomic_json(manifest_path, manifest)
            if category in ('voice', 'video_note', 'audio', 'video'):
                try:
                    transcript = transcribe(path, transcription_dir / str(number))
                except Exception:
                    transcript = None
                if transcript:
                    from transcript_context import archive
                    entry['speech'] = 'transcribed'
                    bounded = archive(transcript, transcription_dir / str(number), prompt)
                    section.append('Распознанная речь из файла: ' + bounded)
                    scope_text = (scope_text + '\n' + bounded).strip()
                else:
                    entry['speech'] = 'unavailable'
                    section.append('Автоматически распознать речь не удалось. Исходный файл сохранён, обработай его доступными инструментами.')
            section.append('Пользователь приложил файл: ' + str(path))
        if scope_text:
            scope_parts.append(scope_text)
        sections.append('\n'.join(section))
    missing = any(entry['status'] == 'unavailable' for entry in manifest['attachments'])
    manifest['state'] = 'partial' if missing else 'complete'
    atomic_json(manifest_path, manifest)
    notice = input_warning(transcription_dir.parent)
    if missing and not any(entry['status'] == 'available' for entry in manifest['attachments']):
        raise NeedsInput(notice + ' Пока ни одно вложение не доступно, вызов ИИ не запущен.')
    heading = ('Это одна задача из ' + str(len(messages)) + ' последовательных сообщений одного пользователя. '
               'Они объединены в цепочку по паузам между соседними сообщениями. '
               'Читай их вместе: поздние сообщения уточняют предыдущие. '
               'Указания вроде «это» и «по этому» сначала связывай с материалами этой группы. '
               'Сначала изучи всю цепочку. Не отвечай на каждый фрагмент отдельно. '
               'Дай один общий результат, учитывая все тексты, ссылки и вложения.\n\n')
    if notice:
        heading = (notice + '\nПодготовь только частичный результат с явным перечнем пробелов. '
                   'Не выдумывай содержимое отсутствующих файлов и не объявляй всю задачу завершённой. '
                   'Не публикуй результат и не выполняй внешних действий по неполному комплекту.\n\n' + heading)
    return heading + '\n\n'.join(sections), '\n'.join(scope_parts)
