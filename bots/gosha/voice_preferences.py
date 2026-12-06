"""Persistent reply voice preference; incoming speech recognition stays enabled."""
import re


def observe(account,text):
    if re.search(r'(?:выключи|отключи)\s+(?:вообще\s+)?(?:голос|озвучку|голосовые ответы)',text,re.I):
        account['voice_enabled']=False


def command(account,text):
    if text in ('/voice off','/voice on'):
        account['voice_enabled']=text.endswith('on')
        return 'Голосовые ответы '+('включены.' if account['voice_enabled'] else 'отключены. Буду отвечать текстом, входящие голосовые продолжу распознавать.')
    return None


def allowed(account,text):
    return account.get('voice_enabled',True) and not re.search(r'без\s+голоса|не\s+озвучивай|только\s+текст',text,re.I)
