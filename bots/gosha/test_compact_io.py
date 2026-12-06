import unittest
import compact_io
import json
from pathlib import Path
import tempfile
import codex_usage_session as sessions


class CompactTests(unittest.TestCase):
    def row(self, stage, incoming, outgoing, source='main'):
        return dict(stage=stage,input_tokens=incoming,output_tokens=outgoing,source=source)

    def test_big_hides_medium_but_not_child_or_zeros(self):
        rows=[self.row('skills',40000,5),self.row('wait',3000,10),
              self.row('image_child',3000,8000,'subagent'),self.row('child',0,0,'subagent')]
        text='\n'.join(compact_io.lines(rows))
        self.assertIn('40k/5',text);self.assertNotIn('ожидание',text)
        self.assertIn('подагент проверки изображений I/O 3k/8k',text)
        self.assertIn('подагент I/O 0/0',text)

    def test_medium_boundary_grouped_usage_and_unknown_not_zero(self):
        self.assertEqual(compact_io.lines([self.row('answer',2999,20)]),[])
        self.assertIn('3k/20',compact_io.lines([self.row('answer',3000,20)])[0])
        self.assertIn('40k/10',compact_io.lines([self.row('wait',20000,5)]*2)[0])
        self.assertIn('?/?',compact_io.lines([self.row('child',None,None,'subagent')])[0])

    def test_inventory_preserves_zero_calls_and_never_uses_parent_usage(self):
        rows=[dict(tool='exec',stage='skills',input_tokens=0,output_tokens=0)]*2
        self.assertEqual(compact_io.inventory_line(rows),'2 toolcalling: чтение инструкций ×2 I/O 0/0')
        self.assertEqual(compact_io.amount(1521024),'1.521M')
        self.assertEqual(compact_io.amount(10288),'10.3k')
        self.assertIn('0/0',compact_io.inventory_line([dict(tool='wait',stage='wait',input_tokens=0,output_tokens=0)]))

    def test_top_three_groups_are_ranked_without_minimum_usage(self):
        rows=[dict(tool=tool,input_tokens=incoming,output_tokens=outgoing) for tool,incoming,outgoing in
              [('small',1,1),('second',20,30),('largest',70,1),('third',10,20)]]
        text=compact_io.inventory_line(rows,limit=3)
        self.assertIn('4 toolcalling, топ-3:',text)
        self.assertIn('largest I/O 70/1',text)
        self.assertIn('second I/O 20/30',text)
        self.assertIn('third I/O 10/20',text)
        self.assertNotIn('small I/O',text)
        self.assertLess(text.index('largest'),text.index('second'))
        self.assertLess(text.index('second'),text.index('third'))
        self.assertIn('ещё групп: 1',text)
        self.assertIn('small I/O 1/1',compact_io.inventory_line(rows))
        zero=[dict(tool='zero',input_tokens=0,output_tokens=0)]
        self.assertIn('zero I/O 0/0',compact_io.inventory_line(zero,limit=3))

    def test_exact_response_usage_and_linked_child_not_thread_total(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)
            child='12345678-1234-1234-1234-123456789012'
            parent=root/'parent.jsonl'
            prompt=sessions.MARKER+str(root/'telegram-jobs/queue-1/output')+'. Не сохраняй промежуточные файлы.'
            events=[{'type':'response_item','payload':{'role':'user','content':[{'type':'input_text','text':prompt}]}},
                {'type':'response_item','payload':{'type':'function_call','name':'spawn_agent','call_id':'spawn-1','arguments':'check image'}},
                {'type':'token_usage_record','payload':{'response_id':'r1','usage':{'input_tokens':40000,'output_tokens':20},'thread_token_usage':{'input_tokens':9000000}}},
                {'type':'response_item','payload':{'type':'function_call_output','call_id':'spawn-1','output':json.dumps({'agent_id':child})}},
                {'type':'event_msg','payload':{'type':'task_complete'}}]
            parent.write_text('\n'.join(map(json.dumps,events)))
            (root/('rollout-'+child+'.jsonl')).write_text(json.dumps({'type':'token_usage_record','payload':{
                'response_id':'child-response','usage':{'input_tokens':3000,'output_tokens':8000},
                'thread_token_usage':{'input_tokens':88888888}}}))
            actions=sessions.observable_actions(root,'queue-1','',{'path':parent,'offset':0},sessions=root)
            rows=actions['stages']
            self.assertEqual(rows[0]['input_tokens'],40000)
            self.assertEqual(rows[1]['input_tokens'],3000)
            self.assertEqual(actions['tools'][0]['input_tokens'],40000)
            self.assertEqual(actions['tools'][0]['own_input_tokens'],0)
            self.assertIn('подагент проверки изображений I/O 3k/8k','\n'.join(compact_io.lines(rows)))

    def test_multiple_tools_in_one_model_response_share_cost_once(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);path=root/'session.jsonl'
            prompt=sessions.MARKER+str(root/'telegram-jobs/queue-1/output')+'. Не сохраняй промежуточные файлы.'
            events=[{'type':'response_item','payload':{'role':'user','content':[{'type':'input_text','text':prompt}]}},
                {'type':'response_item','payload':{'type':'function_call','name':'exec_command','arguments':'Get-Content SKILL.md'}},
                {'type':'response_item','payload':{'type':'function_call','name':'view_image','arguments':'{}'}},
                {'type':'token_usage_record','payload':{'response_id':'r','usage':{'input_tokens':40000,'output_tokens':10}}},
                {'type':'event_msg','payload':{'type':'task_complete'}}]
            path.write_text('\n'.join(map(json.dumps,events)))
            actions=sessions.observable_actions(root,'queue-1','',{'path':path,'offset':0})
            report=compact_io.inventory_line(actions['tools'])
            self.assertTrue(report.startswith('2 toolcalling:'))
            self.assertEqual(report.count('40k/10'),1)
            self.assertIn('общий шаг',report)


if __name__=='__main__':unittest.main()
