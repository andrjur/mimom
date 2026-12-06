import json
import unittest
import context_budget as cb


class ContextBudgetTests(unittest.TestCase):
    def test_large_history_stays_bounded_without_mutation(self):
        history = [{'role': role, 'content': str(n)+' запуск Саввы '+('я'*20000)}
                   for n in range(100) for role in ('user', 'assistant')]
        original = json.dumps(history)
        messages, info = cb.build('Правила', 'Как устроен Савва?', history, ['Заметка '*900]*10)
        self.assertLessEqual(info['text_bytes'], cb.SOFT_BYTES)
        self.assertEqual(messages[-1]['content'], 'Как устроен Савва?')
        self.assertEqual(json.dumps(history), original)
        self.assertGreater(info['history_clipped'], 0)
        self.assertLess(info['history_selected'], info['history_candidates'])

    def test_current_input_and_image_never_clipped(self):
        current = [{'type': 'text', 'text': 'я'*20000},
                   {'type': 'image_url', 'image_url': {'url': 'data:image/jpeg;base64,abc'}}]
        messages, info = cb.build('Правила', current, [{'role': 'user', 'content': 'Старое'}])
        self.assertEqual(messages[-1]['content'], current)
        self.assertTrue(info['expanded_for_current_input'])
        self.assertEqual(info['image_count'], 1)
        self.assertEqual(info['history_selected'], 0)

    def test_oversized_request_fails_before_network(self):
        with self.assertRaises(cb.ContextTooLarge): cb.build('Правила', 'я'*50000)

    def test_duplicate_current_and_history_not_replayed(self):
        history = [{'role': 'user', 'content': 'Задача','sent_at':100}, {'role': 'assistant', 'content': 'Ответ','sent_at':101}]*3
        messages, info = cb.build('Правила', 'Задача', history, reference_time=102)
        self.assertEqual(info['history_candidates'], 1)
        self.assertEqual([m['content'] for m in messages], ['Правила', 'Ответ', 'Задача'])

    def test_relevant_older_passage_retained(self):
        history = [{'role': 'user', 'content': 'Кодовое_слово альбатрос проект'},
                   *[{'role': 'assistant', 'content': str(n)+' прочее '*800} for n in range(20)]]
        messages, _ = cb.build('Правила', 'Кодовое_слово альбатрос')
        messages, _ = cb.build('Правила', 'Кодовое_слово альбатрос', history)
        self.assertIn('Кодовое_слово альбатрос проект', str(messages))

    def test_telegram_timestamp_window_boundary_future_and_missing_time(self):
        history = [{'role':'user','content':'Граница ровно полчаса','sent_at':2000},
                   {'role':'assistant','content':'Свежее сообщение целиком','sent_at':3799},
                   {'role':'user','content':'Старое сообщение '+('длинный архив '*100),'sent_at':1999},
                   {'role':'user','content':'Неизвестное время'},
                   {'role':'user','content':'FUTURE_MUST_NOT_LEAK','sent_at':3801}]
        messages, info = cb.build('', 'Новый вопрос', history, reference_time=3800)
        self.assertEqual(info['recent_originals'],2)
        self.assertEqual(info['summary_messages'],2)
        self.assertNotIn('FUTURE_MUST_NOT_LEAK',str(messages))
        self.assertIn({'role':'assistant','content':'Свежее сообщение целиком'},messages)
        self.assertNotIn(history[2]['content'],str(messages))
        self.assertLessEqual(info['text_bytes'],cb.SOFT_BYTES)

    def test_dense_half_hour_moves_oversized_history_to_digest_without_clipping_current(self):
        messages, info = cb.build('Rules','Current',[
            {'role':'user','content':'Архив '+('я'*20000),'sent_at':2999},
            {'role':'assistant','content':'Короткий ответ','sent_at':3000}],reference_time=3001)
        self.assertEqual(info['recent_originals'],1)
        self.assertEqual(info['summary_messages'],1)
        self.assertEqual(messages[-1]['content'],'Current')
        self.assertLessEqual(info['text_bytes'],cb.SOFT_BYTES)


if __name__ == '__main__': unittest.main()
