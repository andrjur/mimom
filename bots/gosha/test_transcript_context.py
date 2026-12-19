from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from transcript_context import excerpt,archive


class TranscriptTests(unittest.TestCase):
    def test_short_source_unchanged(self):
        self.assertEqual(excerpt('Короткий текст'),'Короткий текст')

    def test_long_source_is_bounded_and_late_query_found(self):
        source='\n'.join('('+str(n)+':00) '+('Общая тема. '*200) for n in range(100))+'\n(2:12:00) Удержание лояльность личности автора'
        result=excerpt(source,'лояльность')
        self.assertLessEqual(len(result.encode()),8000)
        self.assertIn('Удержание лояльность',result)
        self.assertIn('не полный конспект',result)

    def test_archive_preserves_complete_content(self):
        with TemporaryDirectory() as folder:
            source='Исходник '*20000
            result=archive(source,folder)
            self.assertEqual((Path(folder)/'prepared-transcript.txt').read_text(encoding='utf-8'),source)
            self.assertIn('Полная расшифровка',result)
            self.assertLess(len(result.encode()),9000)

if __name__=='__main__':unittest.main()
