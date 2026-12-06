"""Read PDF pages and send a visible JPEG plus audio for each page."""
import hashlib
import json
import re
import subprocess
from pathlib import Path

import pymupdf
from PIL import Image
import piper_voice

def send_audio(api, chat, audio, thumbnail, title):
    with audio.open('rb') as sound, thumbnail.open('rb') as picture:
        return api('sendAudio', {'chat_id':chat, 'title':title}, {
            'audio':(audio.name, sound, 'audio/mpeg'),
            'thumbnail':(thumbnail.name, picture, 'image/jpeg')})

def send_picture(api, chat, picture, number):
    with picture.open('rb') as stream:
        return api('sendPhoto', {'chat_id':chat, 'caption':'Страница ' + str(number)},
                   {'photo':(picture.name, stream, 'image/jpeg')})

def read_pdf(source, work, chat, api, speaker='ruslan', page_limit=None):
    source, work = Path(source), Path(work)
    work.mkdir(parents=True, exist_ok=True)
    state_file = work / 'pdf-audio-progress.json'
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    doc = pymupdf.open(source)
    if doc.needs_pass:
        raise ValueError('PDF защищён паролем, поэтому прочитать его не удалось.')
    if not len(doc):
        raise ValueError('В PDF нет страниц.')
    if state_file.exists():
        state = json.loads(state_file.read_text(encoding='utf-8'))
        if state['sha256'] != digest or state['speaker'] != speaker:
            raise ValueError('Документ или голос изменился. Нужна новая озвучка.')
        if state.get('sending'):
            raise RuntimeError('Не удалось подтвердить отправку страницы ' + str(state['sending']) +
                               '. Проверьте её в Telegram перед продолжением, чтобы не получить дубликат.')
        if state.get('sending_photo'):
            raise RuntimeError('Не удалось подтвердить отправку изображения страницы ' + str(state['sending_photo']) +
                               '. Проверьте её в Telegram перед продолжением, чтобы не получить дубликат.')
    else:
        state = {'sha256':digest, 'speaker':speaker, 'sent':[], 'total':len(doc)}
    for index in range(min(len(doc), page_limit or len(doc))):
        number = index + 1
        if number in state['sent']:
            continue
        page = doc[index]
        text = page.get_text('text', sort=True)
        text = re.sub(r'\s+', ' ', text).strip()
        page_images = page.get_images(full=True)
        large_image = any(rect.get_area() > page.rect.get_area() * 0.4
                          for image in page_images for rect in page.get_image_rects(image[0]))
        if not text or (len(text) < 30 and large_image):
            raise ValueError('На странице ' + str(number) +
                             ' не найдено достаточно текста. Для неё нужно распознавание изображения.')
        wav = work / ('page-' + str(number).zfill(3) + '.wav')
        mp3 = work / ('page-' + str(number).zfill(3) + '.mp3')
        image = work / ('page-' + str(number).zfill(3) + '.jpg')
        pix = page.get_pixmap(matrix=pymupdf.Matrix(.25,.25), alpha=False)
        picture = Image.frombytes('RGB', (pix.width, pix.height), pix.samples)
        picture.thumbnail((320,320))
        picture.save(image, 'JPEG', quality=85, optimize=True)
        piper_voice.synthesize(text, wav, speaker=speaker)
        subprocess.run(['ffmpeg','-hide_banner','-loglevel','error','-y','-i',str(wav),
                        '-codec:a','libmp3lame','-q:a','4',str(mp3)],
                       check=True, capture_output=True,
                       creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        if mp3.stat().st_size > 49 * 1024 * 1024:
            raise ValueError('Аудио страницы ' + str(number) + ' слишком большое для Telegram.')
        if number not in state.setdefault('photos_sent', []):
            state['sending_photo'] = number
            state_file.write_text(json.dumps(state), encoding='utf-8')
            photo_result = send_picture(api, chat, image, number)
            if not isinstance(photo_result, dict) or not photo_result.get('message_id'):
                raise RuntimeError('Не удалось подтвердить отправку изображения страницы ' + str(number) + '.')
            state['photos_sent'].append(number)
            state.pop('sending_photo', None)
            state_file.write_text(json.dumps(state), encoding='utf-8')
        state['sending'] = number
        state_file.write_text(json.dumps(state), encoding='utf-8')
        reply = send_audio(api, chat, mp3, image, 'Страница ' + str(number))
        if not isinstance(reply, dict) or not reply.get('message_id'):
            raise RuntimeError('Не удалось подтвердить отправку страницы ' + str(number) + '.')
        state['sent'].append(number)
        state.pop('sending', None)
        state_file.write_text(json.dumps(state), encoding='utf-8')
    doc.close()
    return len(state['sent'])
