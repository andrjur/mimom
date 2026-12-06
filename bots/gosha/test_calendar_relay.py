import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock
from urllib.parse import parse_qs, urlparse
from calendar_google import GoogleCalendar
import calendar_relay


class RelayTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.config = {'enabled': True, 'client_id': 'client', 'client_secret': 'GOOGLE_SECRET',
            'redirect_uri': 'https://relay.example.org/webhook/gosha-calendar-oauth-callback',
            'relay': {'control_url': 'https://relay.example.org/webhook/gosha-calendar-control', 'secret': 'r'*48}}
        self.save()
        self.http = Mock()
        self.http.request.return_value.status_code = 200
        self.http.request.return_value.json.return_value = {'ok': True, 'status': 'waiting'}
        self.gateway = GoogleCalendar(self.root, self.http, cipher=lambda value, decrypt=False: value, clock=lambda: 1000)

    def save(self):
        (self.root/'calendar-google-client.json').write_text(json.dumps(self.config))

    def begin(self):
        return parse_qs(urlparse(self.gateway.begin(17)).query)['state'][0]

    def test_register_before_returning_link_and_no_google_secret_sent(self):
        state = self.begin()
        call = self.http.request.call_args
        self.assertTrue(call.args[1].endswith('/control/register') or call.args[1].endswith('-control/register'))
        self.assertEqual(call.kwargs['json']['state'], state)
        self.assertNotIn('GOOGLE_SECRET', str(call))
        with self.gateway.db() as db:
            self.assertEqual(db.execute('SELECT state FROM calendar_relay_pending').fetchone()[0], state.encode())

    def test_cross_origin_control_rejected(self):
        self.config['relay']['control_url'] = 'https://evil.example/webhook/gosha-calendar-control'
        self.save()
        with self.assertRaises(ValueError): self.gateway.config()

    def test_unauthenticated_response_never_treated_as_registered(self):
        self.http.request.return_value.status_code = 403
        with self.assertRaises(RuntimeError) as error: self.begin()
        self.assertNotIn('GOOGLE_SECRET', str(error.exception))
        self.assertNotIn('r'*48, str(error.exception))

    def test_pending_response_does_not_exchange_code(self):
        self.begin()
        self.gateway.finish = Mock()
        calendar_relay.poll_once(self.gateway, lambda uid: True)
        self.gateway.finish.assert_not_called()

    def test_finish_uses_local_authorization_and_then_erases(self):
        state = self.begin()
        self.http.request.return_value.json.return_value = {'ok': True, 'status': 'received', 'code': 'ONE_TIME'}
        allowed = lambda uid: uid == 17
        self.gateway.finish = Mock(return_value='17')
        calendar_relay.poll_once(self.gateway, allowed)
        self.gateway.finish.assert_called_once_with(state, 'ONE_TIME', allowed)
        self.assertTrue(self.http.request.call_args.args[1].endswith('/ack'))
        with self.gateway.db() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM calendar_relay_pending').fetchone()[0], 0)

    def test_revoked_state_acknowledged_without_replay(self):
        self.begin()
        self.http.request.return_value.json.return_value = {'ok': True, 'status': 'received', 'code': 'ONE_TIME'}
        self.gateway.finish = Mock(side_effect=ValueError('revoked'))
        calendar_relay.poll_once(self.gateway, lambda uid: False)
        calendar_relay.poll_once(self.gateway, lambda uid: False)
        self.assertEqual(self.gateway.finish.call_count, 1)


if __name__ == '__main__': unittest.main()
