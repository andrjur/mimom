import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
import crm_bot
from crm_service import CrmService


class CrmTests(unittest.TestCase):
    def test_parser_does_not_accept_actor_override(self):
        self.assertEqual(crm_bot.parse('/crm join practice'),('join',{'event_key':'practice'}))
        with self.assertRaises(ValueError): crm_bot.parse('/crm actor 840028108 status')
        self.assertFalse(crm_bot.matches('/criminal'))
        self.assertEqual(crm_bot.parse('/start crm_practice'),('join',{'event_key':'practice'}))

    def test_structured_fields(self):
        op,p=crm_bot.parse('/crm event p1 | 2026-12-01T19:00:00+03:00 | Практика | https://example.com | Условия')
        self.assertEqual(op,'event');self.assertEqual(p['event_key'],'p1')
        op,p=crm_bot.parse('/crm contact telegram 123 | Имя | клиенты | Заметка')
        self.assertEqual(p['external_id'],'123')
        with self.assertRaises(ValueError): crm_bot.parse('/crm news maybe')

    def test_duplicate_update_and_delivery_restart(self):
        with tempfile.TemporaryDirectory() as folder:
            handler=Mock(return_value='Сохранено')
            deliver=Mock(side_effect=[OSError('Offline'),None])
            service=CrmService(folder,Mock(),deliver,handler)
            service.enqueue(1,954230772,'/crm status');service.enqueue(1,954230772,'/crm status')
            service.run_once()
            with service.queue.connect() as db:db.execute("UPDATE tasks SET ready_at=0 WHERE status='pending'")
            service.run_once()
            self.assertEqual(handler.call_count,1)
            self.assertEqual(deliver.call_count,2)
            self.assertEqual(service.queue.count(),0)

    def test_user_error_finishes_without_retry(self):
        with tempfile.TemporaryDirectory() as folder:
            service=CrmService(folder,Mock(),Mock(),Mock(side_effect=ValueError('Нет прав')))
            service.enqueue(2,123,'/crm contacts');service.run_once()
            self.assertEqual(service.queue.count(),0)
            self.assertEqual((Path(folder)/'telegram-crm-jobs/crm-1/answer.txt').read_text(encoding='utf-8'),'Нет прав')

    def test_reserve_transport_ack_retry_does_not_resend(self):
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder)/'private').mkdir()
            row={'message_key':'reminder:test','external_id':'954230772','text':'TEST'}
            transport=Mock(return_value={'message_id':123})
            service=CrmService(folder,Mock(),Mock(),transport=transport)
            def request(root,actor,op,data=None):
                return {'rows':[row]} if op=='transport-pending' else {'ok':True}
            with patch('crm_service.crm_bot.request',side_effect=request):
                service.poll_outbox();service.poll_outbox()
            self.assertEqual(transport.call_count,1)

    def test_reserve_transport_ambiguous_send_is_not_repeated(self):
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder)/'private').mkdir()
            row={'message_key':'reminder:test','external_id':'954230772','text':'TEST'}
            transport=Mock(side_effect=TimeoutError())
            service=CrmService(folder,Mock(),Mock(),transport=transport)
            def request(root,actor,op,data=None):
                return {'rows':[row]} if op=='transport-pending' else {'ok':True}
            with patch('crm_service.crm_bot.request',side_effect=request) as api:
                service.poll_outbox();service.poll_outbox()
            self.assertEqual(transport.call_count,1)
            self.assertTrue(any(c.args[3].get('status')=='unknown' for c in api.call_args_list if c.args[2]=='transport-ack'))


if __name__=='__main__':unittest.main()
