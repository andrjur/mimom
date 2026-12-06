import csv
import datetime as dt
import json
from pathlib import Path
import sqlite3
import tempfile
import time
import unittest
from unittest.mock import patch
import media_plan
from proactive import Proactive, MSK


class MediaPlanTests(unittest.TestCase):
    def test_csv_drives_todays_message_and_filters_cancelled(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'План.csv'
            with path.open('w',encoding='utf-8-sig',newline='') as out:
                w=csv.DictWriter(out,fieldnames=['ID','Дата','Формат','Тема','Крючок','Что записать','Призыв','Статус'],delimiter=';')
                w.writeheader()
                for id,status in [('R1','записать'),('R2','отменено')]:
                    w.writerow({'ID':id,'Дата':'2026-12-01','Формат':'рилс','Тема':'тема '+id,'Крючок':'старт','Что записать':'рассказ','Призыв':'вопрос','Статус':status})
            result=media_plan.daily_text(dt.datetime(2026,12,1,10,tzinfo=MSK),path)
            self.assertIn('тема R1',result)
            self.assertNotIn('тема R2',result)

    def test_daily_rule_is_additive_and_does_not_duplicate(self):
        with tempfile.TemporaryDirectory() as d:
            service=Proactive(Path(d)/'rules.sqlite3')
            now=dt.datetime(2026,12,1,10,tzinfo=MSK).timestamp()
            config={'clock':'10:00','text':'media'}
            with service.db() as db:
                db.execute('INSERT INTO rules(recipient,kind,config,next_run,enabled) VALUES(?,?,?,?,1)',(1,'media_plan',json.dumps(config),now))
            with patch.object(media_plan,'daily_text',return_value='today topics'):
                service.due(now)
                service.due(now)
            self.assertEqual(service.claim()['text'],'today topics')
            self.assertIsNone(service.claim())

    def test_only_owner_is_captured_and_secrets_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertFalse(media_plan.capture(2,1,'чужая тема', 'job2',d))
            self.assertFalse(media_plan.capture(1,1,'api_key=secret', 'job3',d))
            self.assertTrue(media_plan.capture(1,1,'Моя тема для видео', 'job1',d))
            with sqlite3.connect(Path(d)/'private-inbox.sqlite3') as db:
                self.assertEqual(db.execute('select count(*) from ideas').fetchone()[0],1)
            db.close()

    def test_public_export_excludes_sources_and_private(self):
        with tempfile.TemporaryDirectory() as d:
            folder=Path(d)
            fields=['ID','Тема','Публично','Источник']
            with (folder/'План.csv').open('w',encoding='utf-8-sig',newline='') as out:
                w=csv.DictWriter(out,fieldnames=fields,delimiter=';');w.writeheader()
                w.writerow({'ID':'1','Тема':'публичное','Публично':'да','Источник':'private-source'})
                w.writerow({'ID':'2','Тема':'private-topic','Публично':'нет'})
            data=media_plan.export_public(folder)
            self.assertEqual(len(data),1)
            self.assertNotIn('private', (folder/'plan.json').read_text(encoding='utf-8'))


if __name__=='__main__': unittest.main()
