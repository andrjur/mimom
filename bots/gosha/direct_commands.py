"""Local help and access management, never delegated to a language model."""
import hashlib
import secrets
import time

COMMANDS = {'/help','/start','/tools','/invite','/users','/admins','/admin','/unadmin','/revoke'}
HELP = '''Гоша: справка

Напиши задачу или приложи документ, фото, голосовое, аудио или видео. Обычные сообщения с паузой до минуты объединяются в одну задачу. Команды справки и доступа отвечают сразу, без ИИ и ожидания этой минуты.

/scopes: список тем
/scope Имя Описание: выбрать или создать тему
/scope note Текст: заметка в текущей теме
/new: новая тема с сохранением прежней истории
/audio "полный путь": распознать речь в локальной записи
/readpdf "полный путь": озвучить локальный PDF
/engine: настройки движка
/skills: каталог навыков
/tools: инструменты и ограничения
/stats: статистика
/queue: очередь
/proactive: инициативные сообщения
/receipts: картинка при приёме задания
/help: эта справка'''
TOOLS = '''Инструменты Гоши

Основной движок Codex: доступные ему файлы, поиск, браузер, навыки и другие подключённые инструменты. Фактический набор зависит от текущей среды и прав.
Текстовый резерв Gonka/RusGPT: текстовый ответ, без исполнения инструментов Codex.
Собственные обработчики бота: темы, очередь, доступ, статистика, календарь и CRM при настроенном подключении, обработка медиа при наличии зависимостей.

Эта справка встроена в код. Никаких инструментов или моделей для её выдачи не вызывается.'''


def command(text):
    parts = text.strip().split(maxsplit=1)
    head = parts[0].split('@')[0].lower() if parts else ''
    return head, parts[1].strip() if len(parts)>1 else ''


def handles(text):
    head, arg = command(text)
    # Deep-link invitation redemption belongs to the existing enrollment path.
    return head in COMMANDS and not (head == '/start' and arg)


def role(state, uid):
    if uid is None: return None
    if state.get('owner') is not None and str(uid) == str(state['owner']): return 'owner'
    info = state.get('authorized_users',{}).get(str(uid))
    if info is None: return None
    return 'admin' if info.get('role') == 'admin' else 'user'


def valid_invite(state, invite):
    # Legacy owner invitations have no issuer field.
    return role(state, invite.get('issuer',state.get('owner'))) in ('owner','admin')


def handle(state, uid, chat_id, chat_type, text, save):
    head, arg = command(text)
    if head not in COMMANDS: return None
    if chat_type != 'private' or uid != chat_id: return ''
    access = role(state,uid)
    if access is None: return 'Для подключения нужен одноразовый код от владельца или администратора бота.'
    if head in ('/help','/start'):
        extra = ''
        if access in ('owner','admin'):
            extra = '\n\nУправление доступом:\n/invite: одноразовый код на 15 минут\n/invite cancel: отменить действующий код\n/users: подключённые пользователи\n/admins: администраторы\n/revoke ID: отозвать доступ пользователя'
        if access == 'owner': extra += '\n/admin ID: назначить подключённого пользователя администратором\n/unadmin ID: снять роль администратора\n/demo stats: расход публичного демо\n/demo on или /demo off: включить или остановить приём демозапросов'
        return HELP+extra
    if head == '/tools': return TOOLS
    if access not in ('owner','admin'): return 'Эта команда доступна владельцу и администраторам.'
    users = state.get('authorized_users',{})
    if head == '/invite':
        if arg == 'cancel':
            invite=state.get('invite',{})
            if access!='owner' and invite.get('issuer')!=uid:
                return 'Администратор может отменить только свой код.'
            state.pop('invite',None); save(); return 'Действующий код приглашения отменён.'
        if arg: return 'Используй /invite или /invite cancel.'
        code = secrets.token_hex(8)
        state['invite'] = {'hash':hashlib.sha256(code.encode()).hexdigest(),
                           'expires':time.time()+900,'issuer':uid}
        save()
        return ('Одноразовый код: '+code+'\nДействует 15 минут и даёт доступ к ассистенту, без роли администратора. '
                'Получатель должен отправить код боту в личном чате. Новый код заменяет прежний.')
    if head in ('/users','/admins'):
        rows = [str(state['owner'])+' · владелец']
        rows += [str(key)+' · '+str(info.get('name',''))+' · '+('администратор' if info.get('role')=='admin' else 'пользователь')
                 for key, info in sorted(users.items()) if head=='/users' or info.get('role')=='admin']
        return ('Подключённые аккаунты:\n' if head=='/users' else 'Администраторы:\n')+'\n'.join(rows)
    if head in ('/admin','/unadmin') and access!='owner':
        return 'Назначать и снимать администраторов может только владелец.'
    if not arg.isdigit() or int(arg)<=0: return 'Укажи Telegram ID: '+head+' 123456789'
    target=str(int(arg))
    if target==str(state['owner']): return 'Роль и доступ владельца этими командами не меняются.'
    if target not in users: return 'Подключённый пользователь с таким ID не найден.'
    if head=='/revoke':
        if access!='owner' and users[target].get('role')=='admin':
            return 'Администратор не может отозвать доступ другого администратора.'
        users.pop(target)
        if str(state.get('invite',{}).get('issuer'))==target: state.pop('invite',None)
        save()
        return 'Доступ аккаунта '+target+' отозван. История и настройки сохранены. Уже выполняющиеся задачи не остановлены.'
    if head=='/admin': users[target]['role']='admin'
    else:
        users[target].pop('role',None)
        if str(state.get('invite',{}).get('issuer'))==target: state.pop('invite',None)
    save()
    return ('Администратор назначен: ' if head=='/admin' else 'Роль администратора снята: ')+target
