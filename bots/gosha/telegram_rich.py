"""Native Telegram Rich Markdown, with ordered delivery for older APIs."""
from contextlib import ExitStack
import json
from pathlib import Path
import re

IMAGE = re.compile(r'^\s*!\[([^\]\n]*)\]\(\s*(?:<([^>\n]+)>|([^\s)]+))(?:\s+"([^"\n]*)")?\s*\)\s*$', re.MULTILINE)


def parts(markdown, outbox):
    root = Path(outbox).resolve()
    result, consumed, cursor = [], set(), 0
    fences = [(m.start(), m.end()) for m in re.finditer(r'(?ms)^```[^\n]*\n.*?^```[^\n]*(?:\n|$)', markdown)]
    for match in IMAGE.finditer(markdown):
        if any(start <= match.start() < end for start, end in fences):
            continue
        if match.start() > cursor:
            result.append(('text', markdown[cursor:match.start()]))
        target = match.group(2) or match.group(3)
        caption = match.group(4) or match.group(1)
        if re.match(r'^https?://', target, re.I):
            result.append(('photo', target, caption))
        else:
            path = Path(target)
            if not path.is_absolute(): path = root / path
            path = path.resolve()
            if (path.is_relative_to(root) and path.is_file() and
                    path.suffix.lower() in ('.jpg', '.jpeg', '.png', '.webp') and
                    path.stat().st_size <= 10 * 1024 * 1024):
                result.append(('photo', path, caption))
                consumed.add(path)
            else:
                result.append(('text', '\n[Изображение недоступно]\n'))
        cursor = match.end()
    if cursor < len(markdown): result.append(('text', markdown[cursor:]))
    return result, consumed


def deliver(chat, markdown, outbox, api, send, upload):
    """Do not retry ambiguous network errors: the message may already be sent."""
    blocks, consumed = parts(markdown, outbox)
    media = []
    rendered = []
    with ExitStack() as stack:
        files = {}
        for block in blocks:
            if block[0] == 'text':
                rendered.append(block[1])
                continue
            _, target, caption = block
            media_id = 'image_' + str(len(media))
            if isinstance(target, Path):
                files[media_id] = (target.name, stack.enter_context(target.open('rb')))
                source = 'attach://' + media_id
            else:
                source = target
            media.append({'id': media_id, 'media': {'type': 'photo', 'media': source}})
            # JSON escaping is not Markdown escaping. Captions stay in text blocks.
            rendered.append('\n\n![](tg://photo?id=' + media_id + ')\n\n')
            if caption: rendered.append(caption + '\n\n')
        text = ''.join(rendered).strip()
        if len(text) <= 32768 and len(media) <= 50:
            rich = {'markdown': text}
            if media: rich['media'] = media
            try:
                api('sendRichMessage', {'chat_id': chat, 'rich_message': json.dumps(rich, ensure_ascii=False)}, files or None)
                return consumed
            except Exception as exc:
                if getattr(getattr(exc, 'response', None), 'status_code', None) not in (400, 404):
                    raise
                # An explicit rejection is safe to fall back from.
        for block in blocks:
            if block[0] == 'text':
                if block[1].strip(): send(chat, block[1].strip())
            else:
                _, target, caption = block
                if isinstance(target, Path): upload(chat, target, 'photo')
                else: api('sendPhoto', {'chat_id': chat, 'photo': target})
                if caption: send(chat, caption)
    return consumed
