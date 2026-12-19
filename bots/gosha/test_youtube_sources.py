import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock
import youtube_sources as yt


class YouTubeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.job = self.root / 'job'

    def test_exact_host_and_supported_urls(self):
        self.assertEqual(yt.video_ids('https://youtu.be/hpQFME4jgrw?t=3 https://www.youtube.com/shorts/hpQFME4jgrw'), ['hpQFME4jgrw'])
        self.assertEqual(yt.video_ids('https://youtube.com.evil.test/watch?v=hpQFME4jgrw https://evil.test/hpQFME4jgrw'), [])
        self.assertEqual(yt.video_ids('https://youtube.com/watch?v=../../private'), [])

    def test_subtitles_precede_download_and_asr(self):
        api, download, asr = Mock(return_value='Готовые субтитры'), Mock(), Mock()
        result = yt.fetch('hpQFME4jgrw', 1, self.job, asr, self.root, api, download)
        self.assertEqual(result['source'], 'subtitles_api')
        download.assert_not_called(); asr.assert_not_called()

    def test_ytdlp_captions_before_audio(self):
        api = Mock(side_effect=RuntimeError('Unavailable'))
        download = Mock(return_value='Субтитры')
        asr = Mock()
        result = yt.fetch('hpQFME4jgrw', 1, self.job, asr, self.root, api, download)
        self.assertEqual(result['source'], 'subtitles_ytdlp')
        self.assertFalse(download.call_args.args[2]); asr.assert_not_called()

    def test_asr_fallback_then_persistent_cache(self):
        api = Mock(side_effect=RuntimeError())
        download = Mock(side_effect=[RuntimeError(), self.root / 'audio.webm'])
        asr = Mock(return_value='Распознанная речь')
        result = yt.fetch('hpQFME4jgrw', 1, self.job, asr, self.root, api, download)
        self.assertEqual(result['source'], 'local_whisper')
        again = yt.fetch('hpQFME4jgrw', 1, self.root / 'next', asr, self.root, api, download)
        self.assertEqual(again, result)
        self.assertEqual(api.call_count, 1)
        self.assertEqual(asr.call_count, 1)

    def test_cache_does_not_cross_users(self):
        api = Mock(side_effect=['first private supplied source', 'second'])
        yt.fetch('hpQFME4jgrw', 1, self.job, Mock(), self.root, api, Mock())
        result = yt.fetch('hpQFME4jgrw', 2, self.job, Mock(), self.root, api, Mock())
        self.assertEqual(result['text'], 'second')

    def test_browser_handoff_can_precede_expensive_audio_download(self):
        api=Mock(side_effect=RuntimeError());download=Mock(side_effect=RuntimeError());asr=Mock()
        result=yt.fetch('hpQFME4jgrw',1,self.job,asr,self.root,api,download,allow_asr=False)
        self.assertEqual(result['source'],'unavailable')
        asr.assert_not_called();self.assertEqual(download.call_count,1)
        self.assertFalse(download.call_args.args[2])

    def test_browser_failure_manifest_without_raw_exception_secrets(self):
        bad = Mock(side_effect=RuntimeError('secret-token-value'))
        result = yt.fetch('hpQFME4jgrw', 1, self.job, bad, self.root, bad, bad)
        self.assertEqual(result['source'], 'unavailable')
        manifest = (self.job / 'youtube/hpQFME4jgrw/browser-request.json').read_text(encoding='utf-8')
        self.assertNotIn('secret-token-value', manifest)
        self.assertIn('Computer Use', manifest)

    def test_caption_cleanup(self):
        f = self.root / 'test.vtt'
        f.write_text('WEBVTT\n\n00:00:00.000 --> 00:00:01.000\n<c>Привет &amp; пока</c>\nПривет &amp; пока\n', encoding='utf-8')
        self.assertEqual(yt.caption_text(f), 'Привет & пока')

    def test_download_only_does_not_start_transcription(self):
        fetcher = Mock()
        self.assertEqual(yt.prepare('Скачай https://youtu.be/hpQFME4jgrw и пришли видео', 1,
                                   self.job, Mock(), self.root, fetcher), ('', ''))
        fetcher.assert_not_called()

    def test_full_transcript_saved_when_inline_context_is_bounded(self):
        text = 'Источник ' * 10000
        fetcher = Mock(return_value={'source': 'subtitles_api', 'text': text})
        context, full = yt.prepare('Конспект https://youtu.be/hpQFME4jgrw', 1,
                                   self.job, Mock(), self.root, fetcher)
        self.assertEqual(full, text)
        self.assertIn('сокращён', context)
        self.assertEqual((self.job / 'youtube/hpQFME4jgrw/transcript.txt').read_text(encoding='utf-8'), text)


if __name__ == '__main__':
    unittest.main()
