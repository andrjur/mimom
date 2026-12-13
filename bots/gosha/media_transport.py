"""Cloud/local Telegram Bot API downloads with media-specific errors."""
import json
from pathlib import Path
import shutil
import time
from urllib.parse import urlparse


class MediaTooLarge(ValueError):
    """A confirmed cloud download limit, not a transient network failure."""
    needs_input = True


def api_root(root):
    config = Path(root) / 'telegram-api-config.json'
    if not config.exists(): return 'https://api.telegram.org'
    data = json.loads(config.read_text(encoding='utf-8'))
    url = data.get('local_api_url', '').rstrip('/')
    parsed = urlparse(url)
    if parsed.scheme not in ('http', 'https') or parsed.hostname not in ('127.0.0.1', 'localhost', '::1') or parsed.username or parsed.password or parsed.query or parsed.fragment or parsed.path:
        raise ValueError('Локальный Bot API должен иметь адрес loopback без пароля и пути, например http://127.0.0.1:8081.')
    return url


def size_error(category, size):
    label = 'Аудиозапись' if category in ('voice', 'audio', 'video_note', 'video') else 'Файл'
    message = label + (' размером ' + str(round(size / 1024 / 1024, 1)) + ' МБ' if size else '') + ' превышает предел загрузки облачного Bot API (20 МБ). '
    if category in ('voice', 'audio', 'video_note', 'video'):
        return message + 'Ограничение относится к размеру, а не длительности. Сохраните запись на этом компьютере и отправьте /audio с полным путём к файлу. Разрезать запись вручную не нужно. Для автоматического приёма больших вложений нужен локальный Bot API.'
    if category == 'document':
        return message + 'Для PDF сохраните файл на компьютере и используйте /readpdf с полным путём; для аудио используйте /audio. Автоматическая загрузка больших файлов требует локального Bot API.'
    return message + 'Нужен локальный Bot API или файл на этом компьютере.'


def download(api, session, token, root_url, file_id, target, size=None, category=None):
    local = root_url != 'https://api.telegram.org'
    if not local and size and size > 20 * 1024 * 1024:
        raise MediaTooLarge(size_error(category, size))
    try: info = api('getFile', {'file_id': file_id})
    except Exception as exc:
        response = getattr(exc, 'response', None)
        if response is not None and response.status_code == 400:
            try: too_big = 'file is too big' in response.json().get('description', '').lower()
            except (ValueError, AttributeError): too_big = False
            if too_big: raise MediaTooLarge(size_error(category, size)) from None
        raise
    if not local and info.get('file_size', 0) > 20 * 1024 * 1024:
        raise MediaTooLarge(size_error(category, info['file_size']))
    source = info.get('file_path', '')
    if local and Path(source).is_absolute():
        shutil.copyfile(source, target)
        return
    target = Path(target)
    temporary = target.with_name(target.name + '.part')
    for attempt in range(3):
        response = None
        try:
            response = session.get(root_url + '/file/bot' + token + '/' + source, timeout=120, stream=True)
            response.raise_for_status()
            with temporary.open('wb') as out:
                for chunk in response.iter_content(1024 * 1024):
                    if chunk: out.write(chunk)
            temporary.replace(target)
            return
        except (session.exceptions.ConnectionError, session.exceptions.Timeout):
            temporary.unlink(missing_ok=True)
            if attempt == 2: raise
            time.sleep(2 ** attempt)
        finally:
            if response is not None: response.close()
