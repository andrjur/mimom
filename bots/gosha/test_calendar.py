import datetime as dt
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock
from urllib.parse import parse_qs, urlparse
import calendar_intents as intents
from calendar_google import GoogleCalendar, SCOPE, protect
from calendar_bot import handle

NOW = dt.datetime(2026, 11, 18, 8, tzinfo=dt.timezone.utc)


class CalendarTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name); self.out = self.root / 'job' / 'output'
        self.out.mkdir(parents=True)
        self.http = Mock()
        self.gateway = GoogleCalendar(self.root, self.http, cipher=lambda value, decrypt=False: value, clock=lambda: NOW.timestamp())

    def config(self):
        (self.root / 'calendar-google-client.json').write_text(json.dumps({'enabled': True, 'client_id': 'client', 'client_secret': 'SECRET', 'redirect_uri': 'https://calendar.example.org/calendar/oauth/callback'}))

    def account(self, user, grant='grant'):
        token = {'access_token': 'TOKEN_' + str(user), 'refresh_token': 'REFRESH', 'expires_at': NOW.timestamp() + 3600}
        with self.gateway.db() as db: db.execute('INSERT INTO calendar_accounts VALUES (?,?,?)', (str(user), json.dumps(token).encode(), grant))

    def test_relative_dates_and_personal_timezone(self):
        e = intents.parse('/calendar завтра в 15:00 на 30 минут Записать рилс', '+07:00', now=NOW)
        self.assertEqual(e['start'], '2026-11-19T15:00:00+07:00')
        self.assertEqual(e['end'], '2026-11-19T15:30:00+07:00')
        self.assertEqual(e['title'], 'Записать рилс')

    def test_hour_only_time_preserves_title_numbers(self):
        for day in ['завтра', 'послезавтра', '2026-11-21', '21.11.2026']:
            for hour in ['10', 'в 10', '10:00', '10.00']:
                with self.subTest(day=day, hour=hour):
                    event = intents.parse('/calendar ' + day + ' ' + hour + ' запуск it продукта с 0', now=NOW)
                    self.assertIn('T10:00:00+03:00', event['start'])
                    self.assertIn('T11:00:00+03:00', event['end'])
                    self.assertEqual(event['title'], 'запуск it продукта с 0')
        event = intents.parse('/calendar завтра 0 на 30 минут Ночной запуск 2', now=NOW)
        self.assertIn('T00:30:00', event['end'])
        for text in ['завтра 24 Ошибка', 'завтра 100 Ошибка', 'завтра 10:5 Ошибка', 'завтра 10запуск', 'завтра 10', 'завтра вечером Запуск']:
            with self.subTest(text=text), self.assertRaises(ValueError):
                intents.parse('/calendar ' + text, now=NOW)

    def test_no_ambiguous_or_past_calendar_write(self):
        for text in ['/calendar завтра вечером Рилс', '/calendar 2026-02-30 15:00 Ошибка', '/calendar сегодня 01:00 Поздно', '/calendar завтра 25:00 Ошибка', '/calendar завтра 15:00 0 Ноль']:
            with self.subTest(text=text), self.assertRaises(ValueError): intents.parse(text, now=NOW)
        self.assertFalse(intents.matches('Давай подумаем про календарь'))
        self.assertTrue(intents.matches('Добавь в календарь завтра в 15:00 на 30 минут Рилс'))

    def test_unconnected_calendar_is_honest_file_not_success(self):
        reply = handle(self.root, 1, '/calendar завтра 15:00 30 Рилс', 'one', self.out, self.gateway, NOW)
        self.assertIn('ещё не записано', reply)
        self.assertNotIn('Добавлено в ваш', reply)
        self.assertTrue((self.out / 'event.ics').exists())
        self.http.request.assert_not_called()

    def test_retry_freezes_relative_date_even_after_event_is_in_past(self):
        text = '/calendar завтра 15:00 30 Рилс'
        handle(self.root, 1, text, 'one', self.out, self.gateway, NOW)
        before = (self.out / 'event.ics').read_bytes()
        handle(self.root, 1, text, 'one', self.out, self.gateway, NOW + dt.timedelta(days=5))
        self.assertEqual(before, (self.out / 'event.ics').read_bytes())
        with self.assertRaises(ValueError): handle(self.root, 2, text, 'one', self.out, self.gateway, NOW)

    def test_settings_and_oauth_are_per_user(self):
        self.gateway.set_timezone(1, '+07:00')
        self.assertEqual(self.gateway.settings(1)[0], '+07:00')
        self.assertEqual(self.gateway.settings(2)[0], '+03:00')
        self.config()
        url = self.gateway.begin(1); q = parse_qs(urlparse(url).query)
        self.assertNotIn('SECRET', url)
        self.assertEqual(q['code_challenge_method'], ['S256'])
        self.http.request.return_value = Mock(status_code=200, json=lambda: {'access_token': 'ACCESS', 'refresh_token': 'REFRESH', 'scope': SCOPE})
        self.assertEqual(self.gateway.finish(q['state'][0], 'code', lambda uid: uid == 1), '1')
        self.assertIsNotNone(self.gateway.account(1)); self.assertIsNone(self.gateway.account(2))
        with self.assertRaises(ValueError): self.gateway.finish(q['state'][0], 'code', lambda uid: True)

    def test_expired_or_revoked_oauth_does_not_call_google(self):
        self.config(); url = self.gateway.begin(1); state = parse_qs(urlparse(url).query)['state'][0]
        with self.assertRaises(ValueError): self.gateway.finish(state, 'code', lambda uid: False)
        self.gateway.clock = lambda: NOW.timestamp() + 601
        with self.assertRaises(ValueError): self.gateway.finish(state, 'code', lambda uid: True)
        self.http.request.assert_not_called()

    def test_create_deduplicates_and_recovers_ambiguous_result(self):
        self.account(1)
        event = intents.parse('/calendar завтра 15:00 Рилс', now=NOW)
        identifier = intents.event_id(1, 'job')
        import hashlib
        result = {'id': identifier, 'htmlLink': 'https://calendar.google.com/event/test', 'extendedProperties': {'private': {'gosha_owner': hashlib.sha256(b'1').hexdigest()}}}
        self.http.request.side_effect = [TimeoutError(), Mock(status_code=409), Mock(status_code=200, json=lambda: result)]
        with self.assertRaises(RuntimeError): self.gateway.create(1, 'job', event)
        self.assertEqual(self.gateway.create(1, 'job', event), result['htmlLink'])
        self.assertEqual(self.gateway.create(1, 'job', event), result['htmlLink'])
        self.assertEqual(self.http.request.call_count, 3)
        self.assertNotEqual(intents.event_id(2, 'job'), identifier)
        self.assertEqual(self.http.request.call_args_list[0].kwargs['headers']['Authorization'], 'Bearer TOKEN_1')

    def test_relink_cannot_replay_pending_event_into_another_calendar(self):
        self.account(1); self.http.request.side_effect = TimeoutError()
        event = intents.parse('/calendar завтра 15:00 Рилс', now=NOW)
        with self.assertRaises(RuntimeError): self.gateway.create(1, 'job', event)
        with self.gateway.db() as db: db.execute("UPDATE calendar_accounts SET grant_id='different' WHERE user='1'")
        with self.assertRaises(ValueError): self.gateway.create(1, 'job', event)

    def test_ics_unicode_folding_and_escape(self):
        e = intents.parse('/calendar завтра 15:00 ' + 'Длинное название, с точкой; ' * 6, now=NOW)
        result = intents.ics(e, 'test')
        self.assertIn('\\,', result); self.assertIn('\\;', result)
        self.assertTrue(all(len(line.encode()) <= 74 for line in result.split('\r\n')))
        self.assertIn('20261119T120000Z', result)

    def test_scope_denial_does_not_store_credentials(self):
        self.config(); url = self.gateway.begin(1); state = parse_qs(urlparse(url).query)['state'][0]
        self.http.request.return_value = Mock(status_code=200, json=lambda: {'access_token': 'ACCESS', 'refresh_token': 'REFRESH', 'scope': 'unrelated'})
        with self.assertRaises(ValueError): self.gateway.finish(state, 'code', lambda uid: True)
        self.assertIsNone(self.gateway.account(1))

    def test_windows_dpapi_roundtrip(self):
        import os
        if os.name != 'nt': self.skipTest('Windows DPAPI')
        try: encrypted = protect(b'calendar-test-not-a-real-token')
        except RuntimeError:
            import subprocess
            actual_user = subprocess.check_output(['whoami'], text=True, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0)).lower()
            if 'codexsandbox' in actual_user:
                self.skipTest('Service account DPAPI unavailable; configured native bot preflight must verify it before restart')
            raise
        self.assertNotIn(b'calendar-test-not-a-real-token', encrypted)
        self.assertEqual(protect(encrypted, decrypt=True), b'calendar-test-not-a-real-token')

    def test_missing_account_after_ambiguous_write_does_not_offer_duplicate_import(self):
        self.account(1); self.config(); self.http.request.side_effect = TimeoutError()
        with self.assertRaises(RuntimeError): handle(self.root, 1, '/calendar завтра 15:00 Рилс', 'one', self.out, self.gateway, NOW)
        self.gateway.disconnect(1)
        with self.assertRaises(ValueError): handle(self.root, 1, '/calendar завтра 15:00 Рилс', 'one', self.out, self.gateway, NOW)
        self.assertFalse((self.out / 'event.ics').exists())

    def test_bridge_routes_calendar_before_any_model(self):
        import ast
        tree = ast.parse((Path(__file__).parent / 'telegram_bridge.py').read_text(encoding='utf-8'))
        run = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == 'run')
        calls = [(n.lineno, ast.unparse(n.func)) for n in ast.walk(run) if isinstance(n, ast.Call)]
        direct = min(line for line, name in calls if name == 'calendar_bot.handle')
        model = min(line for line, name in calls if name == 'subprocess.run')
        self.assertLess(direct, model)

    def test_calendar_queue_is_independent_and_retries_delivery_without_recreating(self):
        from calendar_service import CalendarService
        from task_queue import TaskQueue
        main = TaskQueue(self.root / 'main.sqlite3')
        main.enqueue(1, [1, 'Model job']); main.claim()  # Deliberately left running.
        handler = Mock(return_value='Added')
        delivered = Mock(side_effect=[RuntimeError('network'), None])
        service = CalendarService(self.root, Mock(), delivered, handler)
        first = service.enqueue(2, 1, '/calendar завтра 15:00 Рилс')
        self.assertEqual(first, service.enqueue(2, 1, '/calendar завтра 15:00 Рилс'))
        self.assertTrue(service.run_once())
        with service.queue.connect() as db: db.execute('UPDATE tasks SET ready_at=0')
        self.assertTrue(service.run_once())
        handler.assert_called_once()
        self.assertEqual(delivered.call_count, 2)
        self.assertEqual(service.queue.count(), 0)
        self.assertEqual(main.count(), 1)


if __name__ == '__main__': unittest.main()
