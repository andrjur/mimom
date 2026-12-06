import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
import export_task_trace as trace


def event(kind, payload):
    return {'timestamp': '2026-12-06T04:19:12.205Z', 'type': kind, 'payload': payload}


class TraceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory(); self.root = Path(self.tmp.name)
    def tearDown(self): self.tmp.cleanup()

    def source(self, extra=None):
        events = [event('response_item', {'type':'message','role':'developer','content':[{'type':'input_text','text':'INTERNAL_NOT_EXPORTED'}]}),
            event('response_item', {'type':'message','role':'user','content':[{'type':'input_text','text':'C:/work/telegram-jobs/queue-1/output'}]}),
            event('response_item', {'type':'custom_tool_call','call_id':'call-1','input':"print('готово')"}),
            event('token_usage_record', {'response_id':'response-1','usage':{'input_tokens':100,'cached_input_tokens':50,'output_tokens':10}}),
            event('response_item', {'type':'custom_tool_call_output','call_id':'call-1','output':'готово\r\n'}),
            event('response_item', {'type':'reasoning','summary':'INTERNAL_REASONING_NOT_EXPORTED'}),
            event('event_msg', {'type':'item_completed','item':{'content':'INTERNAL_DUPLICATE_NOT_EXPORTED'}})]
        if extra: events.extend(extra)
        events.extend([event('event_msg', {'type':'token_count','info':{'total_token_usage':{'input_tokens':100}}}),
            event('response_item', {'type':'message','role':'assistant','phase':'final_answer','content':[{'type':'output_text','text':'Готово'}]}),
            event('event_msg', {'type':'task_complete'})])
        path=self.root/'session.jsonl'
        path.write_bytes(b''.join(json.dumps(e,ensure_ascii=False).encode()+b'\r\n' for e in events))
        return path

    def test_exact_source_bytes_unicode_crlf_and_decoded_values(self):
        folder=self.root/'trace';source=self.source()
        result=trace.export(source,'queue-1',folder)
        self.assertEqual(trace.verify(folder),len(result['records']))
        tool=next(r for r in result['records'] if r['kind']=='tool-result')
        self.assertEqual((folder/tool['decoded']['path']).read_bytes(),'готово\r\n'.encode())
        self.assertTrue((folder/tool['raw']['path']).read_bytes().endswith(b'\r\n'))
        self.assertEqual(len(result['model_responses']),1)

    def test_internal_records_and_secret_patterns_never_exported(self):
        extra=[event('response_item',{'type':'custom_tool_call_output','output':'https://api.telegram.org/bot123456789:'+('A'*35)+'/getMe'})]
        folder=self.root/'trace';result=trace.export(self.source(extra),'queue-1',folder)
        for path in folder.rglob('*'):
            if not path.is_file():continue
            data=path.read_bytes()
            self.assertNotIn(b'INTERNAL_NOT_EXPORTED',data)
            self.assertNotIn(b'INTERNAL_REASONING_NOT_EXPORTED',data)
            self.assertNotIn(b'INTERNAL_DUPLICATE_NOT_EXPORTED',data)
            self.assertNotIn(b'A'*35,data)
        self.assertIn('credential_pattern',[r['reason'] for r in result['omitted_records']])

    def test_verification_detects_corrupted_export(self):
        folder=self.root/'trace';result=trace.export(self.source(),'queue-1',folder)
        (folder/result['records'][0]['raw']['path']).write_bytes(b'changed')
        with self.assertRaises(AssertionError):trace.verify(folder)

    def test_structured_tool_output_has_readable_and_full_json_versions(self):
        extra=[event('response_item',{'type':'custom_tool_call_output','output':[
            {'type':'input_text','text':'Первый блок'}, {'type':'input_text','text':'Второй блок'}]})]
        folder=self.root/'trace';result=trace.export(self.source(extra),'queue-1',folder)
        row=next(r for r in result['records'] if r.get('structured_json'))
        self.assertEqual((folder/row['decoded']['path']).read_bytes(),'Первый блок\n\nВторой блок'.encode())
        self.assertEqual(len(json.loads((folder/row['structured_json']['path']).read_bytes())),2)
        self.assertEqual(trace.verify(folder),len(result['records']))


if __name__=='__main__':unittest.main()
