import unittest
import voice_preferences as voice


class VoicePreferencesTests(unittest.TestCase):
    def test_persistent_off_and_incoming_speech_is_not_involved(self):
        account={};voice.observe(account,'Конспект карусели напиши. Без голоса. И вообще выключи голос')
        self.assertFalse(voice.allowed(account,'ответь голосом'))
        self.assertIsNotNone(voice.command(account,'/voice on'))
        self.assertTrue(voice.allowed(account,'привет'))

    def test_one_request_without_voice_does_not_disable_others(self):
        account={}
        self.assertFalse(voice.allowed(account,'Без голоса, пожалуйста'))
        self.assertTrue(voice.allowed(account,'привет'))

    def test_other_users_not_affected(self):
        account={};voice.command(account,'/voice off')
        self.assertFalse(voice.allowed(account,''));self.assertTrue(voice.allowed({},''))
