import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
import vk_sources as vk

class VKSourceTests(unittest.TestCase):
    def test_only_exact_vk_hosts_and_valid_video_ids(self):
        self.assertEqual(vk.video_ids('https://vk.ru/clip-211657933_456239905?c=1 https://vk.com/video-211657933_456239905'), ['-211657933_456239905'])
        self.assertEqual(vk.video_ids('https://vk.ru.evil.test/clip-1_2 https://user@vk.ru/clip-1_2 https://vk.ru/clip-1_2/other'), [])

    def test_download_only_does_not_analyse(self):
        self.assertEqual(vk.prepare('скачай видео https://vk.ru/clip-1_2',1,'.',Mock()), ('',''))

    def test_failure_is_bounded_and_does_not_leak_exception(self):
        with tempfile.TemporaryDirectory() as tmp:
            context, text = vk.prepare('анализ https://vk.ru/clip-1_2',1,tmp,Mock(),downloader=Mock(side_effect=RuntimeError('secret')))
            self.assertIn('не удалось',context); self.assertNotIn('secret',context); self.assertEqual(text,'')

    def test_user_context_gonka_failure_keeps_transcript(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(vk,'sample_frames',return_value=(10,['f.jpg'])):
                ctx, text=vk.prepare('разбери https://vk.ru/clip-1_2',42,tmp,Mock(return_value='слова автора'),downloader=Mock(return_value=Path(tmp)/'x.mp4'),analyzer=Mock(side_effect=RuntimeError('secret')))
            self.assertEqual(text,'слова автора');self.assertIn('Knyazev временно недоступен',ctx);self.assertNotIn('secret',ctx)
            self.assertEqual((Path(tmp)/'vk/-1_2/transcript.txt').read_text(encoding='utf-8'),'слова автора')

if __name__ == '__main__': unittest.main()
