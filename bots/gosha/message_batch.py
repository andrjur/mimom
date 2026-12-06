"""Prepare every item in a combined request, preserving order and attachments."""
import re

DEFAULT_PROMPT = 'Обработай вложение и ответь по существу.'


def prepare(messages, inbound, transcription_dir, download, transcribe):
    sections = []
    scope_parts = []
    for number, item in enumerate(messages, 1):
        prompt, attachment = str(item[1]), item[2]
        scope_text = '' if prompt == DEFAULT_PROMPT else prompt
        section = ['Сообщение ' + str(number) + ':', prompt]
        if attachment:
            file_id, name, category, *metadata = attachment
            safe_name = re.sub(r'[^\w.\-]', '_', name, flags=re.UNICODE)[:100] or 'file'
            path = inbound / (str(number).zfill(2) + '-' + safe_name)
            download(file_id, path, metadata[0] if metadata else None, category)
            if category in ('voice', 'video_note', 'audio', 'video'):
                try:
                    transcript = transcribe(path, transcription_dir / str(number))
                except Exception:
                    transcript = None
                if transcript:
                    section.append('Распознанная речь из файла: ' + transcript)
                    scope_text = (scope_text + '\n' + transcript).strip()
                else:
                    section.append('Автоматически распознать речь не удалось. Исходный файл сохранён, обработай его доступными инструментами.')
            section.append('Пользователь приложил файл: ' + str(path))
        if scope_text:
            scope_parts.append(scope_text)
        sections.append('\n'.join(section))
    heading = ('Это одна задача из ' + str(len(messages)) + ' последовательных сообщений одного пользователя. '
               'Они объединены в цепочку по паузам между соседними сообщениями. '
               'Читай их вместе: поздние сообщения уточняют предыдущие. '
               'Указания вроде «это» и «по этому» сначала связывай с материалами этой группы. '
               'Сначала изучи всю цепочку. Не отвечай на каждый фрагмент отдельно. '
               'Дай один общий результат, учитывая все тексты, ссылки и вложения.\n\n')
    return heading + '\n\n'.join(sections), '\n'.join(scope_parts)
