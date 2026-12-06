import json
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
import wave
import context_scopes as scopes
import long_audio
import media_transport as transport

sys.path.append(str(Path(__file__).with_name('bot-asr-deps')))


class ScopeTests(unittest.TestCase):
    def test_new_preserves_thread_and_scope_notes(self):
        account = {'thread': 'original'}
        scopes.command(account, '/scope Напарник Эффективность')
        scopes.command(account, '/scope note Закончить проект')
        scopes.command(account, '/new')
        self.assertEqual(account['thread'], 'original')
        text = scopes.prompt_context(account, 'Напарник, помоги')
        self.assertIn('Закончить проект', text)
        self.assertEqual(account['active_scope'], 'напарник')

    def test_named_prefix_case_and_shared_context(self):
        account = {}
        scopes.command(account, '/scope Напарник Эффективность')
        scopes.command(account, '/scope Помощница Выполняет поручения')
        text = scopes.prompt_context(account, 'напарник: что важно?')
        self.assertEqual(account['active_scope'], 'напарник')
        self.assertIn('Помощница', text)
        scopes.prompt_context(account, 'Расскажи про Напарника')
        self.assertEqual(account['active_scope'], 'напарник')

    def test_profiles_do_not_share_scope_notes(self):
        first, second = {}, {}
        scopes.command(first, '/scope note PRIVATE')
        self.assertNotIn('PRIVATE', scopes.prompt_context(second, 'Гоша привет'))


class TransportTests(unittest.TestCase):
    def test_big_voice_never_suggests_pdf_and_does_not_call_cloud(self):
        api = Mock()
        with self.assertRaises(ValueError) as context:
            transport.download(api, Mock(), 'secret', 'https://api.telegram.org', 'id', 'out.ogg', 25921976, 'voice')
        self.assertIn('/audio', str(context.exception))
        self.assertNotIn('PDF', str(context.exception))
        self.assertNotIn('/readpdf', str(context.exception))
        api.assert_not_called()

    def test_local_api_large_file_copy(self):
        with tempfile.TemporaryDirectory() as directory:
            source, target = Path(directory) / 'original.ogg', Path(directory) / 'copy.ogg'
            source.write_bytes(b'large-file-content')
            api = Mock(return_value={'file_path': str(source)})
            http = Mock()
            transport.download(api, http, 'secret', 'http://127.0.0.1:8081', 'id', target, 30 * 1024 * 1024, 'voice')
            self.assertEqual(target.read_bytes(), source.read_bytes())
            http.get.assert_not_called()

    def test_api_token_not_redirected_to_external_config(self):
        with tempfile.TemporaryDirectory() as directory:
            file = Path(directory) / 'telegram-api-config.json'
            file.write_text(json.dumps({'local_api_url': 'https://evil.example'}))
            with self.assertRaises(ValueError): transport.api_root(directory)


class AudioTests(unittest.TestCase):
    def test_long_audio_windows_cover_the_end_without_gaps(self):
        windows = list(long_audio.windows(1258.4))
        self.assertAlmostEqual(sum(windows[-1]), 1258.4)
        self.assertEqual(len(windows), 6)
        self.assertTrue(all(start + length >= windows[i+1][0] for i, (start, length) in enumerate(windows[:-1])))

    def test_transcription_keeps_last_chunk_and_deduplicates_overlap(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'voice.ogg').write_bytes(b'test audio')
            def run(args, **kwargs):
                if args[0] == 'ffprobe': return SimpleNamespace(stdout='241')
                with wave.open(args[-1], 'wb') as audio:
                    audio.setnchannels(1); audio.setsampwidth(2); audio.setframerate(16000)
                    audio.writeframes(b'\x00\x00' * 160)
                return SimpleNamespace()
            def segment(words):
                return SimpleNamespace(words=[SimpleNamespace(word=text, start=start, end=end) for text, start, end in words])
            model = Mock()
            model.transcribe.side_effect = [([segment([(' Начало', 0, 1), (' граница', 239, 239.8)])], None),
                                           ([segment([(' граница', 1, 1.8), (' конец', 2, 2.5)])], None)]
            with patch.object(long_audio.subprocess, 'run', side_effect=run):
                text = long_audio.transcribe(root / 'voice.ogg', root / 'report', model=model)
            self.assertEqual(text.count('граница'), 1)
            self.assertIn('конец', text)
            result = json.loads((root / 'report/transcript.json').read_text(encoding='utf-8'))
            self.assertTrue(result['complete'])
            self.assertEqual(result['processed_until'], 241)


if __name__ == '__main__': unittest.main()
