"""Personal receipt preferences and a manually reviewed image allowlist."""
import json
from pathlib import Path
import secrets
import sqlite3
from contextlib import contextmanager

ROOT = Path(__file__).resolve().parent


class Receipts:
    def __init__(self, root=ROOT):
        self.root = Path(root)
        self.db_path = self.root / 'telegram-receipts.sqlite3'
        with self.db() as db:
            db.execute('CREATE TABLE IF NOT EXISTS preferences(user_id TEXT PRIMARY KEY, mode TEXT NOT NULL, last_image TEXT)')

    @contextmanager
    def db(self):
        connection = sqlite3.connect(self.db_path, timeout=30)
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    def mode(self, user):
        with self.db() as db:
            row = db.execute('SELECT mode FROM preferences WHERE user_id=?', (str(user),)).fetchone()
        return row[0] if row else 'safe'

    def command(self, user, text):
        if text.split(' ', 1)[0] != '/receipts':
            return None
        mode = text.partition(' ')[2].strip().casefold()
        if not mode:
            return ('Картинка при приёме задания: ' + self.mode(user) +
                '.\n/receipts safe - проверенные нейтральные картинки (по умолчанию для всех)'
                '\n/receipts off - без уведомления о приёме'
                '\n/receipts text - короткое «Принял»'
                '\n/receipts adult - разрешить также проверенные откровенные картинки для взрослых.'
                '\nНепроверенные файлы из общей папки не отправляются. Сейчас откровенная подборка не заполнена.')
        if mode not in ('safe', 'off', 'text', 'adult'):
            raise ValueError('Варианты: /receipts safe, off, text, adult')
        with self.db() as db:
            db.execute('INSERT INTO preferences(user_id,mode) VALUES (?,?) ON CONFLICT(user_id) DO UPDATE SET mode=excluded.mode', (str(user), mode))
        return 'Личная настройка приёма заданий: ' + mode + '.'

    def choose(self, user):
        mode = self.mode(user)
        if mode in ('off', 'text'):
            return mode, None
        manifest = self.root / 'receipt-images' / 'manifest.json'
        entries = json.loads(manifest.read_text(encoding='utf-8')) if manifest.is_file() else []
        with self.db() as db:
            row = db.execute('SELECT last_image FROM preferences WHERE user_id=?', (str(user),)).fetchone()
        allowed = []
        for entry in entries:
            if entry.get('rating') not in (('safe', 'adult') if mode == 'adult' else ('safe',)):
                continue
            path = (manifest.parent / entry['file']).resolve()
            if path.parent == manifest.parent.resolve() and path.is_file():
                allowed.append(path)
        candidates = [p for p in allowed if not row or str(p) != row[0]] or allowed
        if not candidates:
            return 'text', None
        chosen = secrets.choice(candidates)
        with self.db() as db:
            db.execute('INSERT INTO preferences(user_id,mode,last_image) VALUES (?,?,?) ON CONFLICT(user_id) DO UPDATE SET last_image=excluded.last_image', (str(user), mode, str(chosen)))
        return 'image', chosen
