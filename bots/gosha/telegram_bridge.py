import asyncio, datetime, hashlib, html, json, os, pathlib, re, secrets, subprocess, threading, time, uuid
os.sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent / 'bot-runtime-deps'))
os.sys.path.append(str(pathlib.Path(__file__).resolve().parent / 'bot-asr-deps'))
import requests
import traceback
from task_queue import TaskQueue
import message_batch
from telegram_rich import deliver as deliver_rich
from telegram_delivery_log import audit_api
from runtime_paths import codex_executable
from bot_log_report import record, start_reporter, topic
from telegram_incoming_log import audit_incoming
from proactive import Proactive
import prompt_lessons
import context_scopes
import context_history
import personal_corpus
import knyazev_fallback
import rusgpt_accounts
import media_plan
import text_skill_library
import voice_preferences
import youtube_sources
import vk_sources
import browser_sources
import gonka_agents
import primary_recovery
import skill_packages
import execution_permissions
import calendar_bot
import crm_bot
from crm_service import CrmService
import calendar_google
from calendar_service import CalendarService
from primary_recovery import PrimaryDeferred
import reliable_delivery
import usage_stats
from reliable_delivery import RetryTask
from receipt_images import Receipts
from media_transport import api_root, download as download_media

if '--check-startup' in os.sys.argv:
    youtube_sources.check_dependencies()
    calendar_google.check_configuration(pathlib.Path(__file__).resolve().parent)
    api_root(pathlib.Path(__file__).resolve().parent)
    print('Mandatory bot modules imported successfully')
    raise SystemExit(0)

ROOT = pathlib.Path(__file__).resolve().parent
# Keep this handle alive for the process lifetime. No second queue worker or poller.
if os.name == 'nt':
    import msvcrt
    _instance_file = (ROOT / 'telegram-bridge.lock').open('a+b')
    if _instance_file.tell() == 0:
        _instance_file.write(b'0'); _instance_file.flush()
    _instance_file.seek(0)
    try: msvcrt.locking(_instance_file.fileno(), msvcrt.LK_NBLCK, 1)
    except OSError: raise SystemExit('Bot is already running')
(ROOT / 'telegram-bridge.pid').write_text(str(os.getpid()), encoding='utf-8')
if os.name == 'nt':
    os.sys.stderr = (ROOT / 'telegram-startup.log').open('a', encoding='utf-8', buffering=1)
TOKEN = (ROOT / 'telegram-bot-token.txt').read_text(encoding='utf-8').strip()
STATE = ROOT / 'telegram-state.json'
PAIR = ROOT / 'telegram-pairing-code.txt'
API_ROOT = api_root(ROOT)
BASE = API_ROOT + '/bot' + TOKEN + '/'
JOBROOT = ROOT / 'telegram-jobs'
JOBROOT.mkdir(exist_ok=True)
POLL_LOG = ROOT / 'telegram-polling.log'
state = json.loads(STATE.read_text(encoding='utf-8')) if STATE.exists() else {}
if not state.get('owner') and not PAIR.exists():
    PAIR.write_text(secrets.token_hex(5), encoding='utf-8')

state_lock = threading.RLock()
def save():
    with state_lock:
        temporary = STATE.with_suffix('.tmp')
        temporary.write_text(json.dumps(state), encoding='utf-8')
        temporary.replace(STATE)

def profile(user_id):
    profiles = state.setdefault('profiles', {})
    key = str(user_id)
    if key not in profiles:
        profiles[key] = {}
        if user_id == state.get('owner'):
            for field in ('thread', 'publication'):
                if field in state: profiles[key][field] = state.pop(field)
    if user_id == state.get('owner'):
        profiles[key].setdefault('gonka_agents_mode', 'on')
    return profiles[key]

def authorized(user_id):
    return user_id == state.get('owner') or str(user_id) in state.get('authorized_users', {})

def create_invite():
    code = secrets.token_hex(8)
    state['invite'] = {'hash':hashlib.sha256(code.encode()).hexdigest(), 'expires':time.time()+900}
    save()
    return code

def redact(message):
    message = str(message).replace(TOKEN, '[BOT_TOKEN]')
    message = re.sub(r'\b\d{6,}:[A-Za-z0-9_-]{20,}', '[BOT_TOKEN]', message)
    return re.sub(r'(https?://)[^\s/@]+:[^\s/@]+@', r'\1[REDACTED]@', message)

def log_error(message):
    with (ROOT / 'telegram-error.log').open('a', encoding='utf-8') as log:
        log.write('\n' + datetime.datetime.now().isoformat(timespec='seconds') +
                  ' ' + redact(message) + '\n')

def log_poll(message):
    try:
        if POLL_LOG.exists() and POLL_LOG.stat().st_size > 1000000:
            POLL_LOG.write_text('', encoding='utf-8')
        with POLL_LOG.open('a', encoding='utf-8') as log:
            log.write(datetime.datetime.now().isoformat(timespec='seconds') + ' ' + redact(message) + '\n')
    except OSError:
        pass

def api(method, data, files=None):
    def invoke():
        response = requests.post(BASE + method, data=data, files=files, timeout=90)
        response.raise_for_status()
        result = response.json()
        if not result.get('ok'): raise RuntimeError('Telegram API error')
        return result.get('result')
    delivery = getattr(reliable_delivery.local, "delivery", None)
    if delivery is not None and method.startswith("send"):
        return delivery.call(method, data, files, lambda: audit_api(method, data, invoke))
    return audit_api(method, data, invoke)

def telegram_html(text):
    """Render a conservative Markdown subset using Telegram-supported HTML."""
    token = re.compile(r"(\[[^\]\n]+\]\(https?://[^\s)]+\)|`[^`\n]+`|\*\*[^*\n]+\*\*|(?<!\*)\*[^*\n]+\*(?!\*))")
    def inline(line):
        parts, pos = [], 0
        for match in token.finditer(line):
            parts.append(html.escape(line[pos:match.start()]))
            value = match.group()
            if value.startswith('['):
                label, url = value[1:].split('](', 1)
                parts.append('<a href="' + html.escape(url[:-1], quote=True) + '">' + html.escape(label) + '</a>')
            elif value.startswith('`'):
                parts.append('<code>' + html.escape(value[1:-1]) + '</code>')
            elif value.startswith('**'):
                parts.append('<b>' + html.escape(value[2:-2]) + '</b>')
            else:
                parts.append('<i>' + html.escape(value[1:-1]) + '</i>')
            pos = match.end()
        parts.append(html.escape(line[pos:]))
        return ''.join(parts)
    lines = []
    for line in text.split('\n'):
        heading = re.match(r'^#{1,6}\s+(.+)$', line)
        lines.append('<b>' + inline(heading.group(1)) + '</b>' if heading else inline(line))
    return '\n'.join(lines)

def message_chunks(message, limit=1800):
    """Split before rendering so tags never cross Telegram messages."""
    chunk = ''
    for line in message.splitlines(keepends=True):
        while len(line) > limit:
            if chunk:
                yield chunk
                chunk = ''
            cut = line.rfind(' ', 0, limit)
            cut = cut if cut > limit // 2 else limit
            yield line[:cut]
            line = line[cut:]
        if len(chunk) + len(line) > limit:
            yield chunk
            chunk = ''
        chunk += line
    if chunk:
        yield chunk

def send(chat, message):
    for chunk in message_chunks(message):
        try:
            api('sendMessage', {'chat_id': chat, 'text': telegram_html(chunk), 'parse_mode': 'HTML'})
        except requests.HTTPError as exc:
            if exc.response is None or exc.response.status_code != 400:
                raise
            api('sendMessage', {'chat_id': chat, 'text': chunk})

def upload(chat, path, kind):
    method = {'photo':'sendPhoto', 'video':'sendVideo', 'voice':'sendVoice',
              'video_note':'sendVideoNote', 'document':'sendDocument'}[kind]
    field = {'photo':'photo', 'video':'video', 'voice':'voice',
             'video_note':'video_note', 'document':'document'}[kind]
    if path.stat().st_size > 49 * 1024 * 1024:
        send(chat, 'Файл больше 49 МБ, поэтому бот не может отправить его обычным способом: ' + path.name)
        return
    with path.open('rb') as stream:
        api(method, {'chat_id': chat}, {field:(path.name, stream)})

def download(file_id, target, file_size=None, category=None):
    return download_media(api, requests, TOKEN, API_ROOT, file_id, target, file_size, category)

def transcribe(path, report_dir=None, progress=None):
    from long_audio import transcribe as transcribe_long
    return transcribe_long(path, report_dir, progress=progress)

def synthesize(text, out, speaker='denis'):
    import piper_voice
    piper_voice.synthesize(text, out, speaker=speaker)

def digest(path):
    h = hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''): h.update(chunk)
    return h.hexdigest()

def offer_publication(chat, request_path, outbox):
    spec = json.loads(request_path.read_text(encoding='utf-8'))
    required = ('platform', 'account', 'caption', 'visibility', 'file')
    if not all(isinstance(spec.get(k), str) and spec[k].strip() for k in required):
        raise ValueError('Для подтверждения публикации не хватает площадки, аккаунта, подписи, видимости или файла.')
    path = pathlib.Path(spec['file']).resolve()
    if not path.is_file() or not path.is_relative_to(ROOT.parent.resolve()):
        raise ValueError('Файл публикации должен находиться в рабочей папке.')
    nonce = secrets.token_hex(8)
    approval = {k: spec[k] for k in required}
    account = profile(chat)
    approval.update({'file':str(path), 'sha256':digest(path), 'nonce':nonce,
                     'created':time.time(), 'thread':account.get('thread')})
    account['publication'] = approval
    save()
    message = ('Проверьте публикацию:\nПлощадка: ' + approval['platform'] +
               '\nАккаунт: ' + approval['account'] + '\nВидимость: ' + approval['visibility'] +
               '\nФайл: ' + path.name + '\nПодпись:\n' + approval['caption'][:2000] +
               '\n\nПодтвердите только если эти данные верны. Запрос действует 24 часа.')
    keyboard = {'inline_keyboard': [[
        {'text':'Подтвердить публикацию', 'callback_data':'publish:' + nonce},
        {'text':'Отменить', 'callback_data':'cancel:' + nonce}]]}
    api('sendMessage', {'chat_id':chat, 'text':message, 'reply_markup':json.dumps(keyboard)})

def deliver_result(chat, job, account, approved_publication, voice_reply, scope_input):
    from message_batch import input_warning
    partial_notice = input_warning(job)
    answer = job / "answer.txt"
    outbox = job / "output"
    reliable_delivery.local.delivery = reliable_delivery.Delivery(job / "delivery.json")
    try:
        response = answer.read_text(encoding='utf-8').strip()
        response = re.sub(r':codex-file-citation\{[^}]*\}', '', response)
        response = re.sub(r'(?<!!)\[[^\]]+\]\(<?[A-Za-z]:[/\\][^)]+\)', '', response).strip()
        response = response or ('Подготовлены доступные файлы.' if partial_notice else 'Задача выполнена.')
        if partial_notice:
            response = partial_notice + '\n\nЧастичный результат:\n' + response
        delivered_images = deliver_rich(chat, response, outbox, api, send, upload)
        for file in outbox.rglob('*'):
            if not file.is_file() or file.is_symlink(): continue
            if file.resolve() in delivered_images: continue
            suffix = file.suffix.lower()
            kind = ('video_note' if file.name.lower() == 'video_note.mp4' else
                    'voice' if file.name.lower() == 'voice.ogg' else
                    'photo' if suffix in ('.jpg','.jpeg','.png','.webp') else
                    'video' if suffix == '.mp4' else 'document')
            try: upload(chat, file, kind)
            except requests.HTTPError:
                try: upload(chat, file, 'document')
                except Exception: raise RetryTask('Не доставлен файл: ' + file.name)
        request = job / 'publish-request.json'
        if request.exists() and not approved_publication and not partial_notice:
            try: offer_publication(chat, request, outbox)
            except Exception: send(chat, 'Не удалось подготовить подтверждение публикации. Публикация не выполнена.')
        if voice_reply and voice_preferences.allowed(account, scope_input):
            try:
                mp3 = job / 'speech.wav'
                ogg = job / 'speech.ogg'
                synthesize(response, mp3, speaker=account.get('voice', 'denis'))
                subprocess.run(['ffmpeg','-hide_banner','-loglevel','error','-y','-i',str(mp3),'-c:a','libopus',str(ogg)], check=True, capture_output=True, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
                upload(chat, ogg, 'voice')
            except Exception: send(chat, 'Не получилось озвучить ответ. Текст ответа отправлен выше.')
    finally:
        reliable_delivery.local.delivery = None


def reserve_result(chat, account, text_prompt, scope_input, job, reason):
    provider = ('RusGPT / '+knyazev_fallback.text_providers.model_for(account, ROOT)
                if account.get('text_engine') == 'rusgpt' else 'Gonka / Knyazev AI')
    provider_id = 'rusgpt' if account.get('text_engine') == 'rusgpt' else 'gonka'
    parent_id = getattr(reliable_delivery.local, 'task_id', None)
    lesson=scope_input.startswith(prompt_lessons.MARKER+'\n')
    followup_id=None;due=0;known=False
    if not lesson and reason != 'manual text engine':
        due, known = primary_recovery.plan()
        followup_id, due, known = queue.schedule_primary(parent_id, due, known)
        record('primary_scheduled', user=str(chat), queue_id=followup_id, parent_id=parent_id,
               due=due, reset_known=bool(known), status='Ожидает основной движок')
    try:
        order=[('rusgpt',None)] if provider_id=='rusgpt' else [('gonka',model) for model in
            ('deepseek-v4-flash','glm-5.3-flash','minimax-2.7')]
        if provider_id=='gonka' and reason in ('Codex quota','scheduled text lesson'):order.append(('rusgpt',None))
        for selected, model in order:
            try:
                response=knyazev_fallback.generate(chat,account,text_prompt,job.name,skill_query=scope_input,
                    provider_override=selected,model_override=model)
                provider_id=selected
                provider=('RusGPT / '+knyazev_fallback.text_providers.model_for(account,ROOT) if selected=='rusgpt' else 'Gonka / '+str(model))
                break
            except knyazev_fallback.context_budget.ContextTooLarge: raise
            except Exception:
                if (selected,model)==order[-1]:raise
    except Exception as exc:
        if lesson: raise RetryTask('Учебный текст сохранён; доступные API временно не ответили') from None
        response = 'Текстовый резерв сейчас тоже недоступен. Исходное задание не потеряно, Codex выполнит его при восстановлении доступности.'
        if isinstance(exc, knyazev_fallback.context_budget.ContextTooLarge) or (isinstance(exc, ValueError) and '/rusgpt connect' in str(exc)):
            response = str(exc)
        log_poll('fallback unavailable error=' + type(exc).__name__)
    if followup_id is not None: response = primary_recovery.reserve_label(due, known, provider) + response
    (job / 'answer.txt').write_text(response, encoding='utf-8')
    reliable_delivery.atomic_json(job / 'ready.json', {'voice_reply': False, 'scope_input': scope_input,
        'engine': provider_id, 'primary_followup': followup_id})
    deliver_result(chat, job, account, None, False, scope_input)
    record('text_engine', job=job.name, user=str(chat), provider=provider, reason=reason, status='Предварительный ответ', primary_followup=followup_id)
    return response


def run(chat, prompt, attachment=None, voice_reply=False, approved_publication=None, clean_fillers=False, clean_words=(), read_pdf=False, local_pdf=None, local_audio=None, batch_messages=None, force_primary=False):
    account = profile(chat)
    skill_requested = chat == state.get('owner') and skill_packages.requested(prompt)
    # Scheduled practice uses bounded explicit context. Preserve the user's
    # main conversation without replaying it or replacing its thread id.
    lesson = prompt.startswith(prompt_lessons.MARKER + '\n')
    # A resumed CLI session would replay history outside the Telegram time window.
    # Keep every session in the private index; launch an explicitly bounded packet.
    resume_thread = None
    queue_id = getattr(reliable_delivery.local, 'task_id', None)
    job = JOBROOT / ('queue-' + str(queue_id) if queue_id is not None else uuid.uuid4().hex)
    inbound = job / 'input'
    outbox = job / 'output'
    inbound.mkdir(parents=True, exist_ok=True)
    outbox.mkdir(exist_ok=True)
    media = None
    scope_input = prompt
    stage = 'input'
    outcome = 'Выполнено'
    report_response = ''
    report_error = ''
    report_topic = topic(prompt + (' PDF озвучка' if read_pdf else ''))
    stats_handle = usage_stats.safe_begin(ROOT, job.name, chat)
    record('task_start', job=job.name, user=str(chat), request=prompt[:500],
           topic=report_topic, status='В работе')
    log_poll('task start job=' + job.name)
    try:
        if (job / 'ready.json').exists():
            from message_batch import input_warning
            if input_warning(job):
                outcome = 'Ожидает материалов'
            ready = json.loads((job / 'ready.json').read_text(encoding='utf-8'))
            stage = 'delivery'
            deliver_result(chat, job, account, approved_publication, ready['voice_reply'], ready['scope_input'])
            return outcome
        if lesson and not force_primary and knyazev_fallback.engine(account,chat,state.get('owner')) in ('auto','gonka','rusgpt'):
            report_response=reserve_result(chat,account,prompt,scope_input,job,'scheduled text lesson')[:3000]
            return outcome
        if batch_messages:
            from message_batch import prepare
            prompt, scope_input = prepare(batch_messages, inbound, job / 'transcription', download,
                lambda source, folder: transcribe(source, folder, progress=lambda done, total:
                    record('transcription_progress', job=job.name, user=str(chat), completed=done, total=total)))
            from message_batch import input_warning, NeedsInput
            if input_warning(job):
                outcome = 'Ожидает материалов'
                record('input_partial', job=job.name, user=str(chat),
                       manifest=str(job / 'input-manifest.json'), status=outcome)
                if approved_publication:
                    raise NeedsInput(input_warning(job) + ' Публикация не запущена.')
            attachment = None
        if local_pdf:
            media = pathlib.Path(local_pdf)
            if not media.is_absolute() or not media.is_file() or media.suffix.lower() != '.pdf':
                raise ValueError('PDF по указанному полному пути не найден.')
        audio_source = None
        if local_audio:
            audio_source = pathlib.Path(local_audio)
            if not audio_source.is_absolute() or not audio_source.is_file() or audio_source.suffix.lower() not in ('.ogg', '.opus', '.mp3', '.wav', '.m4a', '.mp4', '.webm', '.flac', '.aac'):
                raise ValueError('Аудио или видео по указанному полному пути не найдено. Используйте /audio "полный путь".')
            attachment = (None, audio_source.name, 'audio', audio_source.stat().st_size)
        if attachment:
            file_id, name, category, *meta = attachment
            safe_name = re.sub(r'[^\w.\-]', '_', name, flags=re.UNICODE)[:100] or 'file'
            media = inbound / safe_name
            if audio_source:
                import shutil
                shutil.copyfile(audio_source, media)
            else:
                download(file_id, media, meta[0] if meta else None, category)
            if clean_fillers:
                from filler_cleaner import clean, probe
                has_video = any(s.get('codec_type') == 'video' and
                                not s.get('disposition', {}).get('attached_pic')
                                for s in probe(media).get('streams', []))
                if category == 'video_note':
                    result, kind = outbox / 'video_note.mp4', 'video_note'
                elif has_video:
                    result, kind = outbox / 'cleaned.mp4', 'video'
                elif category == 'voice':
                    result, kind = outbox / 'cleaned.ogg', 'voice'
                else:
                    result, kind = outbox / 'cleaned.m4a', 'document'
                cuts, report = clean(media, result, category, clean_words,
                                     pause_mode=account.get('pause_mode', 'keep'))
                if not cuts:
                    status = ('Анализ смысла недоступен, поэтому спорные слова и паузы оставил. '
                              if not report['semantic_ok'] else '')
                    send(chat, status + 'Фрагментов для уверенного удаления не нашёл. Исходник сохранён.')
                    return
                points = ', '.join(f'{int(start // 60):02d}:{start % 60:04.1f}' for start, _ in cuts[:20])
                status = ('Анализ смысла недоступен: спорные слова и паузы сохранены. '
                          if not report['semantic_ok'] else '')
                send(chat, status + 'Убрал запинок: ' + str(report['fillers']) +
                     ', сократил пауз: ' + str(report['pauses']) + '. Места в исходнике: ' +
                     points + (', и другие.' if len(cuts) > 20 else '.') +
                     ' Послушайте склейки перед использованием: распознавание может ошибаться.')
                upload(chat, result, kind)
                return
            if category in ('voice','video_note','audio','video'):
                try:
                    stage = 'speech recognition'
                    transcript = transcribe(media, job / 'transcription', progress=lambda done, total:
                        record('transcription_progress', job=job.name, user=str(chat), completed=done, total=total))
                    if transcript:
                        prompt += '\nРаспознанная речь из файла: ' + transcript
                        if scope_input == 'Обработай вложение и ответь по существу.' or local_audio:
                            scope_input = transcript
                except Exception:
                    log_error('job=' + job.name + ' speech recognition\n' + traceback.format_exc())
                    prompt += '\nАвтоматически распознать речь не удалось. При необходимости обработай файл доступными инструментами.'
            prompt += '\nПользователь приложил файл: ' + str(media)
        if read_pdf:
            if not media or media.suffix.lower() != '.pdf':
                raise ValueError('Для озвучивания нужен PDF-файл.')
            from pdf_audio import read_pdf as narrate_pdf
            narrate_pdf(media, job / 'pdf-audio', chat, api,
                        speaker=account.get('voice', 'denis'))
            return
        stage = 'calendar'
        calendar_reply = calendar_bot.handle(ROOT, chat, scope_input, job.name, outbox)
        if calendar_reply is not None:
            answer = job / 'answer.txt'
            answer.write_text(calendar_reply, encoding='utf-8')
            reliable_delivery.atomic_json(job / 'ready.json', {'voice_reply': False, 'scope_input': scope_input, 'engine': 'calendar-direct'})
            # OAuth links contain one-time authorization state; keep them out of public reports.
            report_response = ('Создана личная ссылка подключения календаря.'
                               if 'accounts.google.com/o/oauth2/' in calendar_reply else calendar_reply[:3000])
            stage = 'delivery'
            deliver_result(chat, job, account, approved_publication, False, scope_input)
            return outcome
        stage = 'youtube transcript'
        source_context, source_transcript = youtube_sources.prepare(scope_input, chat, job, transcribe)
        if source_context:
            prompt += '\n\n' + source_context
            record('youtube_source', job=job.name, user=str(chat),
                   status='Расшифровка получена' if source_transcript else 'Нужен браузер',
                   characters=len(source_transcript))
        if source_transcript:
            stage = 'gonka helpers'
            prompt += gonka_agents.enrich(chat, account, scope_input, source_transcript, job)
        stage = 'VK video analysis'
        vk_context, vk_transcript = vk_sources.prepare(scope_input, chat, job, transcribe)
        if vk_context:
            prompt += '\n\n' + vk_context
            record('vk_source', job=job.name, user=str(chat),
                   status='Расшифровка получена' if vk_transcript else 'Недоступно',
                   characters=len(vk_transcript))
        prompt += context_scopes.prompt_context(account, scope_input)
        prompt += personal_corpus.prompt_context(chat, scope_input)
        try:
            media_plan.capture(chat, state.get('owner'), scope_input, job.name)
        except Exception:
            log_poll('media plan capture unavailable')
        prompt += browser_sources.context(scope_input)
        text_prompt = prompt
        if str(chat)==str(state.get('owner')):
            prompt += ('\nЕсли по просьбе владельца ссылаешься на работу в другом чате Codex, '
                       'укажи точный проверенный заголовок чата, его thread ID, дату последнего относящегося результата '
                       'и полный путь готового файла. Не ограничивайся словами «в другом окне». '
                       'Чтение журнала не является продолжением того чата; не утверждай передачу задания без подтверждения.')
        if not lesson:
            context_history.remember_thread(ROOT, chat, 'previous', account.get('thread'))
            # Keep the long account session; retries retain their own checkpoints.
            resume_thread = context_history.select_thread(ROOT, chat, job.name, account.get('thread'))
            if not resume_thread:
                prompt += context_history.packet(ROOT, chat, job.name, scope_input)
            if account.get('resume_handoff_job'):
                prompt += context_history.handoff_note(ROOT, chat, account['resume_handoff_job'])
        save()
        if skill_requested:
            prompt += ('\nВладелец явно просит создать и установить новый навык. Прочитай skill-creator. '
                       'Подготовь самодостаточный пакет в ' + str(outbox / 'skills') +
                       '/имя-навыка/SKILL.md с name и description в YAML. '
                       'Папка и name должны совпадать, используй латинские буквы и дефисы. '
                       'Бот установит новый пакет после успешного выполнения, прямой доступ к общей папке из CLI не нужен. '
                       'Не утверждай, что установка уже выполнена. Если источник не получен, не выдумывай методику и не создавай пакет по памяти.')
        prompt += ('\n\nПри повторной попытке сначала проверь готовые файлы в папке результата и историю. Не повторяй уже выполненные внешние действия. Продолжай незавершённую часть. Это запрос из Telegram. Все итоговые файлы, которые нужно отправить пользователю, '
                   'сохраняй только в папку ' + str(outbox) + '. Не сохраняй туда промежуточные файлы. '
                   'Если пользователь просит видеокружок, создай квадратный mp4 до 60 секунд с названием video_note.mp4. '
                   'Если просит голосовое сообщение как файл, используй имя voice.ogg. '
                   'Оформляй итоговый ответ в Telegram Rich Markdown: короткие абзацы, '
                   'заголовки, **выделения**, списки и ссылки по смыслу. '
                   'Иллюстрации ставь между нужными абзацами отдельной строкой '
                   '![Подпись](<полный путь к изображению в папке итоговых файлов>). '
                   'Можно несколько изображений в разных местах ответа, не более 50. '
                   'Не добавляй картинки только ради украшения. '
                   'Если создаёшь рилс из аудио, по умолчанию делай красивую анимацию по смыслу речи, '
                   'смену визуальных сцен, переходы и крупные синхронные субтитры. '
                   'Одна статичная обложка на всю озвучку не является готовым рилсом. '
                   'Используй подходящие монтажные навыки и Hallmark, сохраняй естественный голос и проверяй итоговый экспорт. '
                   'Для каруселей и презентационных слайдов каждый слайд делай отдельным '
                   'изображением и отдельным итоговым файлом slide-01, slide-02 и далее. '
                   'Никогда не объединяй несколько слайдов в одну картинку, сетку или коллаж, '
                   'если пользователь прямо не попросил именно общий обзор. '
                   'Перед выдачей проверь число файлов, порядок и каждый слайд отдельно. '
                   'Учитывай имеющиеся навыки и сообщи пользователю об ограничениях. '
                   'Никогда не используй длинное тире U+2014.')
        if chat == state.get('owner'):
            prompt += (' Личный блог пользователя позиционируется как авторский блог, '
                       'а не продвижение экспертных услуг, если пользователь не попросит иначе.')
        if approved_publication:
            prompt += ('\nПользователь нажал в Telegram кнопку подтверждения публикации. '
                       'Разрешена только конкретная публикация из следующих данных; проверь SHA256 файла, '
                       'площадку, аккаунт, подпись и видимость до размещения, иначе остановись. '
                       'Пользуйся навыком social-video-publishing, не обходи запросы платформы и не повторяй '
                       'публикацию без проверки предыдущего результата: ' +
                       json.dumps(approved_publication, ensure_ascii=False))
        else:
            prompt += ('\nОБЯЗАТЕЛЬНО: никогда не публикуй и не отправляй контент в социальные сети '
                       'на этом этапе, даже если пользователь сразу попросил публикацию. '
                       'Сначала подготовь и проверь ролик, аккаунт, подпись и видимость, покажи пользователю результат. '
                       'Когда всё готово к одной конкретной публикации, создай файл ' + str(job / 'publish-request.json') +
                       ' с JSON-полями platform, account, caption, visibility и file (абсолютный путь к видео). '
                       'Ничего не публикуй и заверши работу, чтобы бот запросил отдельное подтверждение. '
                       'При нехватке данных спроси пользователя и не создавай файл запроса.')
        answer = job / 'answer.txt'
        if re.search(r'нарис|рисун|картин|изображ|мем', scope_input, re.I):
            prompt += ('\nЕсли вызываешь image_gen, задай yield_time_ms=120000 в начальном exec и последующих wait. '
                       'Не опрашивай генерацию через одну секунду: каждая такая проверка создаёт новое обращение модели '
                       'с повторной передачей контекста. По завершении проверь каждую итоговую картинку один раз, '
                       'повторно открывай только при найденной ошибке или изменении.')
        prompt += ('\nТекстовые файлы в PowerShell читай с -LiteralPath и -Encoding UTF8, чтобы не перечитывать их из-за неверной кодировки. '
                   'Вывод инструментов ограничивай нужными строками и кратким результатом; полные материалы сохраняй в файлы. '
                   'Для веб-источников начинай с response_length=short, расширяй только нужный фрагмент. '
                   'Не читай полные журналы или справочники без необходимости. Не загружай task-traces для обычной работы: это архив аудита. '
                   'Полные пути и оригиналы доступны на диске; повторно используй уже проверенные результаты.')
        stage = 'codex launch'
        executable = codex_executable()
        image_input = media if media and media.suffix.lower() in ('.png','.jpg','.jpeg','.webp') else None
        cmd = execution_permissions.command(executable, ROOT.parent, answer, chat,
                                            state.get('owner'), resume_thread, image_input)
        record('execution_permissions', user=str(chat), job=job.name,
               sandbox=execution_permissions.sandbox_for(chat, state.get('owner')))
        selected_engine = 'codex' if force_primary else knyazev_fallback.engine(account, chat, state.get('owner'))
        if selected_engine=='auto' and primary_recovery.known_exhausted(ROOT):
            report_response=reserve_result(chat,account,text_prompt,scope_input,job,'Codex quota')[:3000]
            return outcome
        if force_primary:
            prompt += ('\nЭто отложенное выполнение исходного задания основным движком после предварительного текстового ответа. '
                       'Выполни именно приведённое исходное задание, включая создание файлов, если они запрошены. '
                       'Сначала проверь уже созданные результаты; не повторяй выполненные внешние действия.')
        if selected_engine in ('gonka', 'rusgpt'):
            if approved_publication:
                raise ValueError('Текстовый резерв не выполняет публикации. Переключите /engine codex.')
            response = reserve_result(chat, account, text_prompt, scope_input, job, 'manual text engine')
            report_response = response[:3000]
            return outcome
        result = usage_stats.capture_codex(ROOT, job.name, chat, lambda:
            subprocess.run(cmd, input=prompt, text=True, encoding='utf-8', errors='replace', capture_output=True, cwd=str(ROOT.parent), timeout=1800, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0)), thread=resume_thread)
        for line in result.stdout.splitlines():
            try:
                event = json.loads(line)
                if event.get('type') == 'thread.started' and not lesson:
                    context_history.remember_thread(ROOT, chat, job.name, event['thread_id'])
                    context_history.accept_thread(account, resume_thread, event['thread_id']); save()
            except (ValueError, KeyError): pass
        if result.returncode != 0 or not answer.exists():
            if force_primary and knyazev_fallback.quota_error(result.stderr + '\n' + result.stdout):
                due, known = primary_recovery.plan()
                raise PrimaryDeferred(due, known)
            if selected_engine == 'auto' and not approved_publication and knyazev_fallback.quota_error(result.stderr + '\n' + result.stdout):
                response = reserve_result(chat, account, text_prompt, scope_input, job, 'Codex quota')
                report_response = response[:3000]
                return outcome
            outcome = 'Ошибка'
            report_error = 'Codex exit=' + str(result.returncode) + '\n' + result.stderr[-8000:]
            log_error('job=' + job.name + ' codex exit=' + str(result.returncode) + '\n' + result.stderr[-8000:])
            raise RetryTask('Codex завершился без результата, код ' + str(result.returncode))
        if not lesson and account.pop('resume_handoff_job', None):
            save()
        if force_primary:
            response = answer.read_text(encoding='utf-8')
            answer.write_text('ОСНОВНОЙ ДВИЖОК: Codex. Выполнение ранее сохранённого задания.\n\n' + response, encoding='utf-8')
        if skill_requested:
            try:
                installed = skill_packages.install(outbox, pathlib.Path.home() / '.codex' / 'skills')
                if installed:
                    with answer.open('a', encoding='utf-8') as stream:
                        stream.write('\n\nБот установил навыки: ' + ', '.join(installed))
                    record('skills_installed', user=str(chat), job=job.name, paths=installed, status='Установлено')
            except Exception as exc:
                with answer.open('a', encoding='utf-8') as stream:
                    stream.write('\n\nПакет подготовлен, но установка не подтверждена: ' + type(exc).__name__ + '. Файлы передаю ниже.')
                log_error('skill installation: ' + type(exc).__name__)
        reliable_delivery.atomic_json(job / 'ready.json', {'voice_reply': voice_reply, 'scope_input': scope_input, 'engine': 'codex'})
        stage = 'delivery'
        report_response = answer.read_text(encoding='utf-8')[:3000]
        deliver_result(chat, job, account, approved_publication, voice_reply, scope_input)
    except (RetryTask, PrimaryDeferred):
        outcome = 'Повтор'
        raise
    except ValueError as exc:
        outcome = 'Ожидает материалов' if getattr(exc, 'needs_input', False) else 'Ошибка'
        report_error = str(exc)
        send(chat, str(exc))
    except Exception as exc:
        outcome = 'Ошибка'
        report_error = 'stage=' + stage + '\n' + traceback.format_exc()
        log_error('job=' + job.name + ' stage=' + stage + '\n' + traceback.format_exc())
        raise RetryTask('Этап ' + stage + ': ' + type(exc).__name__) from exc
    finally:
        usage_stats.safe_finish(ROOT, stats_handle, {'Выполнено':'completed', 'Ошибка':'failed', 'Повтор':'retry', 'Ожидает материалов':'needs_input'}.get(outcome, 'unknown'))
        if stats_handle and outcome != 'Повтор':
            notify_usage(stats_handle, job.name)
        record('task_end', job=job.name, user=str(chat), topic=report_topic,
               status=outcome, response=report_response, error=redact(report_error))
        log_poll('task finished job=' + job.name)
    return outcome

queue = TaskQueue(ROOT / 'telegram-queue.sqlite3', batch_window=60, config_path=ROOT / 'telegram-batch-config.json')
try:
    usage_stats.recover_interrupted(ROOT)
except Exception:
    log_poll('private usage recovery unavailable')
proactive = Proactive(ROOT / 'telegram-proactive.sqlite3')
receipts = Receipts(ROOT)


def notify_usage(handle, job):
    if handle is None: return
    try:
        if not usage_stats.prepare_notification(ROOT,state.get('owner'),handle,job): return
    except Exception:
        log_poll('private usage notification preparation unavailable')
        return
    def deliver_stats():
        try:
            usage_stats.notify_owner(ROOT, state.get('owner'), handle, job,
                lambda recipient, text: api('sendMessage', {'chat_id':recipient, 'text':text, 'disable_web_page_preview':True}))
        except Exception:
            log_poll('private usage notification unavailable')
    # A slow owner-only telemetry message must not block other users' tasks.
    threading.Thread(target=deliver_stats, name='owner-usage-report', daemon=True).start()


calendar_service = CalendarService(ROOT, send,
    lambda user, job: deliver_result(user, job, profile(user), None, False, 'Календарная команда'), stats_callback=notify_usage)
crm_service = CrmService(ROOT, send,
    lambda user, job: deliver_result(user, job, profile(user), None, False, 'CRM'),
    transport=lambda user,text: api('sendMessage',{'chat_id':user,'text':text,'disable_web_page_preview':True}), stats_callback=notify_usage)
wake_queue = threading.Event()
last_heartbeat = 0

def enqueue(update_id, args, source_time=None):
    task_id, status = queue.enqueue(update_id, args, source_time=source_time)
    try:
        context_history.remember_message(ROOT,args[0],task_id,update_id,args[1],source_time)
    except Exception:
        log_poll('context timestamp archive unavailable; durable queue preserved')
    # The durable write precedes acknowledgement and Telegram offset advancement.
    if status == 'pending':
        record('task_queued', user=str(args[0]), queue_id=task_id,
               request=str(args[1])[:500], status='В очереди')
        # Acknowledge once after the quiet window, outside the polling loop.
        # Slow photo uploads must not prevent adjacent messages from arriving.
    wake_queue.set()

def queue_worker():
    repair_file = ROOT / 'telegram-primary-repair-request.json'
    if repair_file.exists():
        try:
            repair = json.loads(repair_file.read_text(encoding='utf-8'))
            if not repair.get('applied'):
                for parent_id in repair.get('parent_ids', []):
                    task_id, due, known = queue.schedule_primary(parent_id, time.time(), False)
                    record('primary_repair_scheduled', parent_id=parent_id, queue_id=task_id, status='Возвращено основному движку')
                repair['applied'] = True
                reliable_delivery.atomic_json(repair_file, repair)
        except Exception as exc:
            log_error('primary repair: ' + type(exc).__name__)
    recovery_file = ROOT / 'telegram-recovery-request.json'
    if recovery_file.exists():
        recovery = json.loads(recovery_file.read_text(encoding='utf-8'))
        if not recovery.get('applied'):
            for task_id in recovery.get('task_ids', []):
                with queue.connect() as db:
                    row = db.execute('SELECT payload,status FROM tasks WHERE id=?', (task_id,)).fetchone()
                    if not row or row[1] not in ('failed', 'interrupted'):
                        continue
                    args = json.loads(row[0])
                    if len(args) > 4 and args[4]:
                        continue
                    db.execute("UPDATE tasks SET status='pending',ready_at=?,batch_open=0 WHERE id=?", (time.time(), task_id))
                record('task_restored', user=str(args[0]), queue_id=task_id, status='Возвращено в очередь')
            recovery['applied'] = True
            reliable_delivery.atomic_json(recovery_file, recovery)
    for task_id, args in queue.recover_retryable():
        record('task_interrupted', user=str(args[0]), queue_id=task_id, status='Прервано')
        try:
            send(args[0], 'Сохранённое задание восстановлено после перезапуска.' if not (len(args) > 4 and args[4]) else 'Прерванная публикация сохранена для проверки результата. Автоматически повторять её не буду.')
        except Exception:
            log_poll('interruption notification failed')
    while True:
        wake_queue.clear()
        claimed = queue.claim()
        if not claimed:
            wake_queue.wait(2)
            continue
        task_id, args = claimed
        result_status = 'done'
        reliable_delivery.local.task_id = task_id
        approval = args[4] if len(args) > 4 else None
        first_attempt = False
        try:
            if not authorized(args[0]):
                raise ValueError('Доступ к боту отозван.')
            approval = args[4] if len(args) > 4 else None
            if approval:
                path = pathlib.Path(approval['file'])
                if (time.time() - approval['created'] > 86400 or
                        not path.is_file() or digest(path) != approval['sha256'] or
                        profile(args[0]).get('thread') != approval.get('thread')):
                    raise ValueError('Параметры публикации изменились или срок подтверждения истёк. Подготовьте публикацию заново.')
            with queue.connect() as db:
                first_attempt = db.execute('SELECT attempts FROM tasks WHERE id=?', (task_id,)).fetchone()[0] == 1
            if first_attempt and not str(args[1]).lstrip().startswith('/') and not approval:
                try:
                    mode, picture = receipts.choose(args[0])
                    if mode == 'image':
                        with picture.open('rb') as stream:
                            api('sendPhoto', {'chat_id':args[0]}, {'photo':(picture.name, stream)})
                    elif mode == 'text':
                        send(args[0], 'Принял.')
                except Exception:
                    # A timeout may mean the photo arrived; do not retry it.
                    log_poll('receipt failed id=' + str(task_id))
            if args[2] is None and (args[1] in ('/new', '/scope', '/scopes', '/engine', '/skills') or args[1].startswith(('/scope ', '/engine ', '/skills '))):
                reply = text_skill_library.command(profile(args[0]), args[1])
                if reply is None:
                    reply = knyazev_fallback.command(profile(args[0]), args[1], args[0], state.get('owner'))
                if reply is None:
                    reply = context_scopes.command(profile(args[0]), args[1])
                save()
                send(args[0], reply)
            else:
                run_status = run(*args, force_primary=bool(queue.primary_followup(task_id)))
                if run_status == 'Ошибка':
                    result_status = 'failed'
                elif run_status == 'Ожидает материалов':
                    result_status = 'needs_input'
        except PrimaryDeferred as exc:
            queue.defer_primary(task_id, exc.due, exc.known)
            result_status = None
            record('primary_deferred', user=str(args[0]), queue_id=task_id,
                   due=exc.due, reset_known=exc.known, status='Ожидает основной движок')
        except RetryTask as exc:
            if approval:
                result_status = 'needs_review'
                record('task_needs_review', user=str(args[0]), queue_id=task_id, status='Нужна проверка', error=redact(str(exc)))
            else:
                delay = queue.retry(task_id, redact(str(exc)))
                result_status = None
                record('task_retry', user=str(args[0]), queue_id=task_id, status='Повтор запланирован', retry_in=delay, error=redact(str(exc)))
                if first_attempt:
                    try: send(args[0], 'Возник временный сбой. Задание сохранено, повторю автоматически. Повторно присылать его не нужно.')
                    except Exception: pass
        except Exception as exc:
            result_status = 'failed'
            log_error('queue id=' + str(task_id) + '\n' + traceback.format_exc())
            if isinstance(exc, (requests.RequestException, TimeoutError, ConnectionError)):
                if approval:
                    result_status = 'needs_review'
                else:
                    delay = queue.retry(task_id, type(exc).__name__)
                    result_status = None
                    record('task_retry', user=str(args[0]), queue_id=task_id,
                           status='Повтор запланирован', retry_in=delay, error=type(exc).__name__)
            try: send(args[0], 'Не удалось выполнить задание: ' + redact(str(exc)))
            except Exception: pass
        finally:
            reliable_delivery.local.task_id = None
            reliable_delivery.local.delivery = None
            if result_status is not None:
                queue.finish(task_id, result_status)

if state.get('owner') and not state.get('initial_multi_user_invite'):
    try:
        code = create_invite()
        send(state['owner'], 'Одноразовый код для подключения ещё одного аккаунта: ' + code + '\nКод действует 15 минут и предоставляет полный доступ к боту. Передайте его только тому, кому доверяете. Для нового кода отправьте /invite.')
        state['initial_multi_user_invite'] = True
        save()
    except Exception:
        log_poll('initial invite delivery failed')

def process_update(update):
    audit_incoming(update, authorized)
    # Credentials must be intercepted before observation, queueing or model context.
    secret_msg = update.get('message') or {}
    secret_user = (secret_msg.get('from') or {}).get('id')
    secret_chat = secret_msg.get('chat') or {}
    secret_text = (secret_msg.get('text') or secret_msg.get('caption') or '').strip()
    if secret_text and secret_text.split()[0].split('@')[0].lower() in ('/stats', '/statistics', '/статистика'):
        stats_reply = usage_stats.command(ROOT, secret_user, secret_chat.get('id'), secret_chat.get('type'), secret_text, state.get('owner'))
        if secret_chat.get('type') == 'private' and secret_chat.get('id') == secret_user:
            send(secret_user, stats_reply)
        return
    credential_owner = (secret_user is not None and secret_chat.get('type') == 'private'
                        and secret_user == secret_chat.get('id') and authorized(secret_user))
    if secret_text.startswith(('rusgpt-', '/rusgpt key ')) and not credential_owner:
        return
    if credential_owner:
        account = profile(secret_user)
        if rusgpt_accounts.matches(account, secret_text):
            reply = rusgpt_accounts.command(ROOT, secret_user, account, secret_text)
            save()
            if secret_text.startswith(('rusgpt-', '/rusgpt key ')):
                try:
                    api('deleteMessage', {'chat_id':secret_user, 'message_id':secret_msg['message_id']})
                except Exception:
                    pass
            send(secret_user, reply)
            return
    proactive.observe(update, state.get('owner'))
    callback = update.get('callback_query')
    if callback:
        api('answerCallbackQuery', {'callback_query_id':callback['id']})
        user = callback.get('from', {})
        message = callback.get('message', {})
        chat = message.get('chat', {})
        if not authorized(user.get('id')) or chat.get('type') != 'private': return
        action, _, nonce = callback.get('data', '').partition(':')
        account = profile(user['id'])
        if action == 'pause' and nonce in ('keep', 'natural'):
            account['pause_mode'] = nonce; save()
            send(chat['id'], 'Настройка пауз: ' + ('сохранять все.' if nonce == 'keep' else 'осторожно сокращать длинные, сохраняя смысловые.'))
            return
        approval = account.get('publication')
        if not approval or not secrets.compare_digest(nonce, approval['nonce']):
            send(chat['id'], 'Этот запрос уже недействителен.'); return
        if action == 'cancel':
            account.pop('publication', None); save()
            send(chat['id'], 'Публикация отменена.'); return
        if action != 'publish': return
        if time.time() - approval['created'] > 86400:
            account.pop('publication', None); save()
            send(chat['id'], 'Срок подтверждения истёк. Подготовьте публикацию заново.'); return
        path = pathlib.Path(approval['file'])
        if not path.is_file() or digest(path) != approval['sha256']:
            account.pop('publication', None); save()
            send(chat['id'], 'Файл изменился или пропал. Подготовьте публикацию заново.'); return
        if account.get('thread') != approval.get('thread'):
            send(chat['id'], 'Разговор изменился. Подготовьте публикацию заново.'); return
        enqueue(update['update_id'], [chat['id'], 'Выполни подтверждённую публикацию.', None, False, approval])
        account.pop('publication', None); save()
        return
    msg = update.get('message', {})
    if msg.get('date'):
        log_poll('message received lag_seconds=' + str(max(0, int(time.time() - msg['date']))))
    chat = msg.get('chat', {})
    user = msg.get('from', {})
    if chat.get('type') != 'private' or not user.get('id'): return
    text = (msg.get('text') or msg.get('caption') or '').strip()
    if not state.get('owner'):
        if PAIR.exists() and secrets.compare_digest(text, PAIR.read_text(encoding='utf-8').strip()):
            state['owner'] = user['id']; save(); PAIR.unlink(missing_ok=True)
            send(chat['id'], 'Подключение готово. Отправьте задачу.')
        elif text == '/start': send(chat['id'], 'Отправьте код привязки, который показан в Codex.')
        return
    # CRM self-service does not grant access to the general assistant or other users.
    # The sender is taken from Telegram, never from command arguments.
    if (text.lower().startswith('/crm') or text.startswith('/start crm_')) and crm_bot.matches(text):
        if chat['id'] != user['id']: return
        crm_service.enqueue(update['update_id'], user['id'], text)
        return
    if not authorized(user['id']):
        candidate = text.removeprefix('/start ').strip()
        invite = state.get('invite', {})
        candidate_hash = hashlib.sha256(candidate.encode()).hexdigest()
        if invite and time.time() < invite.get('expires', 0) and secrets.compare_digest(candidate_hash, invite.get('hash', '')):
            state.setdefault('authorized_users', {})[str(user['id'])] = {'name':user.get('first_name',''), 'username':user.get('username','')}
            state.pop('invite', None); profile(user['id']); save()
            send(chat['id'], 'Аккаунт привязан. Отправьте задачу.')
            send(state['owner'], 'Новый аккаунт подключён. Его Telegram ID: ' + str(user['id']))
        elif text == '/start':
            send(chat['id'], 'Для подключения нужен персональный одноразовый код от владельца бота.')
        return
    try:
        proactive_reply = proactive.command(chat['id'], text, state['owner'], update_id=update['update_id'])
    except ValueError as exc:
        send(chat['id'], str(exc))
        return
    if proactive_reply is not None:
        record('proactive_command', user=str(user['id']), status='Выполнено',
               command=text.split(' ', 1)[0])
        send(chat['id'], proactive_reply)
        return
    user_label = {'name': ' '.join(filter(None, (user.get('first_name'), user.get('last_name')))),
                  'username': user.get('username', '')}
    if state.setdefault('user_labels', {}).get(str(user['id'])) != user_label:
        state['user_labels'][str(user['id'])] = user_label
        save()
    if text == '/invite' and user['id'] == state['owner']:
        code = create_invite()
        send(chat['id'], 'Одноразовый код: ' + code + '\nДействует 15 минут и даёт полный доступ к боту. Передайте его только нужному человеку. Он должен отправить код боту в личном чате.')
        return
    if text == '/users' and user['id'] == state['owner']:
        accounts = state.get('authorized_users', {})
        lines = [str(uid) + ' ' + str(info.get('name','')) for uid, info in accounts.items()]
        send(chat['id'], 'Подключённые дополнительные аккаунты:\n' + ('\n'.join(lines) if lines else 'Пока нет.'))
        return
    if text.startswith('/revoke ') and user['id'] == state['owner']:
        target = text.split(maxsplit=1)[1].strip()
        removed = state.get('authorized_users', {}).pop(target, None)
        if removed is not None:
            state.get('profiles', {}).pop(target, None); save()
            send(chat['id'], 'Доступ аккаунта ' + target + ' отозван.')
        else: send(chat['id'], 'Дополнительный аккаунт не найден.')
        return
    if text == '/start':
        send(chat['id'], 'Отправьте задачу, документ, изображение, аудио, видео или видеокружок. Сообщения с паузой не больше 60 секунд собираются в одну цепочку. Обработка начинается через минуту после последнего сообщения, ответ общий по всем материалам. Темы по имени: /scope и /scopes. /new создаёт новую тему без стирания истории. Большая локальная аудиозапись: /audio "полный путь". Инициативные сообщения: /proactive. Картинка при приёме задания: /receipts.')
        return
    if text and calendar_bot.intents.matches(text):
        calendar_service.enqueue(update['update_id'], chat['id'], text)
        return
    if text == '/youtube':
        send(chat['id'], 'Пришлите ссылку YouTube с задачей или /youtube ссылка. Сначала получаю готовые субтитры, затем пробую локальное распознавание доступного аудио. Помощники Gonka: /agents status, /agents on, /agents off.')
        return
    if text.startswith('/youtube '):
        text = 'Сделай конспект видео по полной расшифровке: ' + text[len('/youtube '):].strip()
    agents_reply = gonka_agents.command(profile(user['id']), text)
    if agents_reply is not None:
        save()
        send(chat['id'], agents_reply)
        return
    try:
        receipt_reply = receipts.command(user['id'], text)
    except ValueError as exc:
        send(chat['id'], str(exc)); return
    if receipt_reply is not None:
        send(chat['id'], receipt_reply)
        return
    voice_preferences.observe(profile(user['id']), text)
    if not profile(user['id']).get('voice_enabled', True):
        save()
    voice_setting_reply = voice_preferences.command(profile(user['id']), text)
    if voice_setting_reply is not None:
        save(); send(chat['id'], voice_setting_reply); return
    if text in ('/voice denis', '/voice ruslan'):
        selected = text.split()[1]
        profile(user['id'])['voice'] = selected; save()
        send(chat['id'], 'Голос изменён: ' + selected + '.')
        return
    if text == '/pauses':
        mode = profile(user['id']).get('pause_mode', 'keep')
        keyboard = {'inline_keyboard': [[
            {'text':'Сохранять паузы', 'callback_data':'pause:keep'},
            {'text':'Сокращать длинные', 'callback_data':'pause:natural'}]]}
        label = 'сохранять все' if mode == 'keep' else 'осторожно сокращать длинные'
        api('sendMessage', {'chat_id':chat['id'], 'text':'Паузы при очистке речи. Сейчас: ' + label + '.',
                            'reply_markup':json.dumps(keyboard)})
        return
    if text == '/queue':
        send(chat['id'], 'Задач в работе и очереди: ' + str(queue.count()) + '. Календарных: ' + str(calendar_service.queue.count()))
        return
    if text == '/context':
        send(chat['id'], knyazev_fallback.context_report(chat['id']))
        return
    if text in ('/new', '/scope', '/scopes', '/engine', '/skills') or text.startswith(('/scope ', '/engine ', '/skills ')):
        enqueue(update['update_id'], [chat['id'], text, None, False])
        return
    if text == '/audio':
        send(chat['id'], 'Для большой записи, сохранённой на компьютере: /audio "полный путь к аудио или видео". Длительность не ограничена размером загрузки Telegram, запись обрабатывается внутренними фрагментами.')
        return
    local_audio = None
    if text.startswith('/audio '):
        local_audio = text[len('/audio '):].strip().strip('"')
    pdf_document = msg.get('document') or msg.get('reply_to_message', {}).get('document') or {}
    pdf_hint = 'pdf' in text.lower() or str(pdf_document.get('file_name', '')).lower().endswith('.pdf')
    pdf_request = bool(re.match(r'^/readpdf(?:\s|$)', text, re.IGNORECASE) or
                       (pdf_hint and re.search(r'(озвуч|аудиокниг)', text, re.IGNORECASE)))
    local_pdf = None
    if re.match(r'^/readpdf\s+', text, re.IGNORECASE):
        candidate = text[len('/readpdf'):].strip().strip('"')
        if pathlib.Path(candidate).is_absolute():
            local_pdf = candidate
    clean_request = bool(re.search(
        r'(?:^/clean(?:\s|$)|(?:убер|удал|выреж|очист)[\wё\s,.-]{0,45}(?:паразит|запинк))',
        text, flags=re.IGNORECASE))
    clean_words = []
    if re.match(r'^/clean\s+', text, flags=re.IGNORECASE):
        clean_words = [x.lower() for x in re.findall(r'[а-яё]+', text[6:].lower())][:20]
    media_message = msg
    if pdf_request and not msg.get('document'):
        reply = msg.get('reply_to_message', {})
        if reply.get('document'):
            media_message = reply
        elif not local_pdf:
            profile(user['id'])['pending_pdf_audio'] = True; save()
            send(chat['id'], 'Пришлите PDF. Я озвучу его по страницам и отправлю каждую запись с изображением страницы.')
            return
    if clean_request and not any(msg.get(k) for k in ('voice','video_note','video','audio','document')):
        reply = msg.get('reply_to_message', {})
        if any(reply.get(k) for k in ('voice','video_note','video','audio','document')):
            media_message = reply
        else:
            profile(user['id'])['pending_clean'] = True
            profile(user['id'])['clean_words'] = clean_words
            save()
            send(chat['id'], 'Пришлите аудио, видео или видеокружок. Я удалю явные запинки и сохраню исходник.')
            return
    attachment = None
    voice_reply = 'ответь голосом' in text.lower() or 'ответ голосом' in text.lower()
    if media_message.get('photo'):
        attachment = (media_message['photo'][-1]['file_id'], 'photo.jpg', 'photo', media_message['photo'][-1].get('file_size'))
    else:
        for category in ('document','voice','video_note','video','audio'):
            item = media_message.get(category)
            if item:
                ext = {'voice':'.ogg','video_note':'.mp4','video':'.mp4','audio':'.mp3','document':'.bin'}[category]
                attachment = (item['file_id'], item.get('file_name') or category + ext, category, item.get('file_size'))
                voice_reply = voice_reply or category == 'voice'
                break
    if not text and not attachment and not local_pdf: send(chat['id'], 'Этот тип сообщения пока не поддерживается.'); return
    pending = profile(user['id']).get('pending_clean')
    clean_request = bool(clean_request or (attachment and pending))
    pdf_request = bool(local_pdf or ((pdf_request or profile(user['id']).get('pending_pdf_audio'))
                       and attachment and attachment[1].lower().endswith('.pdf')))
    if pdf_request:
        profile(user['id']).pop('pending_pdf_audio', None); save()
    if clean_request and attachment:
        if not clean_words and pending:
            clean_words = profile(user['id']).get('clean_words', [])
        profile(user['id']).pop('pending_clean', None)
        profile(user['id']).pop('clean_words', None)
        save()
    enqueue(update['update_id'], [chat['id'], text or 'Обработай вложение и ответь по существу.', attachment, voice_reply, None, clean_request, clean_words, pdf_request, local_pdf, local_audio], source_time=msg.get('date'))

start_reporter()
log_poll('bot started features=durable_queue,rich_markdown,outgoing_audit,proactive,message_batching_configurable_60s source_sha256=' + digest(pathlib.Path(__file__))[:16])
try:
    for pending_id,pending_job in usage_stats.pending_notifications(ROOT):
        notify_usage((pending_id,0),pending_job)
except Exception:
    log_poll('private usage notification recovery unavailable')
threading.Thread(target=queue_worker, daemon=True, name='task-queue').start()
calendar_service.start()
crm_service.start()
try:
    calendar_oauth_server = calendar_google.start_callback(calendar_google.GoogleCalendar(ROOT), authorized)
    if calendar_oauth_server:
        relay_enabled = bool(calendar_google.GoogleCalendar(ROOT).config().get('relay'))
        log_poll('calendar OAuth relay available through outbound requests' if relay_enabled else 'calendar OAuth listener available on loopback')
except Exception as exc:
    calendar_oauth_server = None
    log_poll('calendar OAuth listener unavailable: ' + type(exc).__name__)
proactive.start(api, authorized, record, log_error,
    lesson_dispatch=lambda item, config: prompt_lessons.dispatch(ROOT, queue, wake_queue, item, config))
offset = state.get('offset')
while True:
    try:
        data = {'timeout': 25, 'allowed_updates': json.dumps(['message','callback_query'])}
        if offset is not None: data['offset'] = offset
        updates = api('getUpdates', data)
        if time.monotonic() - last_heartbeat >= 300:
            log_poll('polling ok')
            last_heartbeat = time.monotonic()
        for update in updates:
            with queue.connect() as db:
                existing = db.execute('SELECT task_id FROM task_updates WHERE update_id=?', (update['update_id'],)).fetchone()
            if not existing:
                process_update(update)
            offset = update['update_id'] + 1
            state['offset'] = offset
            save()
    except Exception as exc:
        status = getattr(getattr(exc, 'response', None), 'status_code', None)
        log_poll('polling error: ' + type(exc).__name__ + (' HTTP ' + str(status) if status else '') + ' ' + str(exc))
        if status == 409:
            try:
                description = exc.response.json().get('description', '')
                log_poll('polling conflict details: ' + str(description)[:500])
            except (ValueError, AttributeError):
                pass
        time.sleep(5)
