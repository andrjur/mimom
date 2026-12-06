"""Named priorities inside one user's persistent conversation. Never erase a thread."""
import re


def setup(account):
    account.setdefault('scopes', {'гоша': {'name': 'Гоша', 'description': 'Общий помощник', 'notes': []}})
    account.setdefault('active_scope', 'гоша')
    return account['scopes']


def command(account, text):
    scopes = setup(account)
    if text == '/new':
        number = len(scopes) + 1
        name = 'Тема' + str(number)
        while name.casefold() in scopes:
            number += 1; name = 'Тема' + str(number)
        scopes[name.casefold()] = {'name': name, 'description': '', 'notes': []}
        account['active_scope'] = name.casefold()
        return 'Выбрана новая тема ' + name + '. Прежний диалог и контекст сохранены. Вернуться: начните сообщение с имени темы или отправьте /scope Имя.'
    if text in ('/scope', '/scopes'):
        return 'Темы этого личного диалога:\n' + '\n'.join(
            ('→ ' if key == account['active_scope'] else '') + scope['name'] + ': ' + scope.get('description', '')
            for key, scope in scopes.items()) + '\nСоздать или выбрать: /scope Имя Описание\nЗаметка в текущую тему: /scope note Текст\nПервое слово сообщения может выбирать зарегистрированное имя. История остаётся общей для ваших тем.'
    if not text.startswith('/scope '): return None
    body = text[len('/scope '):].strip()
    name, _, description = body.partition(' ')
    if name == 'note':
        if not description: raise ValueError('После /scope note напишите заметку.')
        notes = scopes[account['active_scope']].setdefault('notes', [])
        if len(notes) >= 100: raise ValueError('В теме уже 100 заметок. Новые не сохранены, старые не удалены.')
        notes.append(description[:4000])
        return 'Заметка сохранена в теме ' + scopes[account['active_scope']]['name'] + '.'
    if not re.fullmatch(r'[A-Za-zА-Яа-яЁё][A-Za-zА-Яа-яЁё0-9_-]{0,39}', name):
        raise ValueError('Имя темы: одно слово, до 40 символов. Пример: /scope Напарник Помогает двигать дела')
    key = name.casefold()
    if key not in scopes:
        if len(scopes) >= 100: raise ValueError('Достигнут лимит 100 тем. Старые темы не удалены.')
        scopes[key] = {'name': name, 'description': description[:2000], 'notes': []}
    elif description: scopes[key]['description'] = description[:2000]
    account['active_scope'] = key
    return 'Приоритетная тема: ' + scopes[key]['name'] + '. История диалога сохранена. Обращайтесь к этой теме первым словом сообщения.'


def prompt_context(account, text):
    scopes = setup(account)
    match = re.match(r'^\s*([\wА-Яа-яЁё-]+)(?=\s|[,!:]|$)', text)
    if match and match[1].casefold() in scopes:
        account['active_scope'] = match[1].casefold()
    key = account.get('active_scope', 'гоша')
    if key not in scopes: key = 'гоша'; account['active_scope'] = key
    active = scopes[key]
    others = [scope['name'] + ': ' + scope.get('description', '') +
              ('; краткие заметки: ' + ' / '.join(note[:200] for note in scope.get('notes', [])[-2:]) if scope.get('notes') else '')
              for name, scope in scopes.items() if name != key]
    return ('\n\nПриоритетная тема этого пользователя: ' + active['name'] + '. '
            + active.get('description', '') + '\nЗаметки темы:\n' + '\n'.join(active.get('notes', []))
            + '\nДругие темы этого же пользователя: ' + '; '.join(others)
            + '\nСначала отвечай по текущей теме. Уместный контекст других тем этого личного диалога учитывай как вспомогательный. '
              'Это приоритет внутри общего разговора, не стирание памяти и не изоляция тем. '
              'Не подмешивай личные диалоги других Telegram-пользователей. '
              'Первое слово выбирает тему только среди зарегистрированных имён. Не считай любое первое слово именем. '
              'Если пользователь хочет новое имя, предложи /scope Имя Описание.')
