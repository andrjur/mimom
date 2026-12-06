import re
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parent
_models = {}

def synthesize(text, destination, speaker='denis'):
    from piper import PiperVoice
    if speaker not in ('denis', 'ruslan'):
        raise ValueError('Неизвестный голос')
    if speaker not in _models:
        _models[speaker] = PiperVoice.load(ROOT / 'piper-voices' / ('ru_RU-' + speaker + '-medium.onnx'))
    text = re.sub(r'\[([^\]]+)\]\([^)]+\)', r'\1', text)
    text = re.sub(r'https?://\S+', '', text)
    text = re.sub(r'[*_`#]', '', text).strip()
    if not text: raise ValueError('Нет текста для озвучивания')
    with wave.open(str(destination), 'wb') as wav:
        _models[speaker].synthesize_wav(text, wav)
