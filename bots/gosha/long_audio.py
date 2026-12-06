"""Bounded-memory ASR for long recordings, with complete timestamped output."""
import json
import hashlib
from pathlib import Path
import subprocess
import tempfile
import wave


def windows(duration, length=240, overlap=2):
    if length <= overlap or duration <= 0: raise ValueError('Invalid audio duration or chunk size')
    start = 0.0
    while start < duration:
        stop = min(duration, start + length)
        yield start, stop - start
        if stop >= duration: break
        start = stop - overlap


def transcribe(path, report_dir=None, model=None, progress=None):
    path = Path(path)
    report_dir = Path(report_dir or path.parent)
    report_dir.mkdir(parents=True, exist_ok=True)
    flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
    result = subprocess.run(['ffprobe', '-v', 'error', '-show_entries', 'format=duration',
        '-of', 'default=noprint_wrappers=1:nokey=1', str(path)], capture_output=True,
        text=True, check=True, creationflags=flags)
    duration = float(result.stdout.strip())
    with path.open('rb') as source:
        source_hash = hashlib.file_digest(source, 'sha256').hexdigest()
    output, last_end, processed_until = [], -1.0, 0.0
    progress_file = report_dir / 'transcript.json'
    if progress_file.exists():
        previous = json.loads(progress_file.read_text(encoding='utf-8'))
        if previous.get('source_sha256') == source_hash:
            output = previous.get('segments', [])
            last_end = max((item['end'] for item in output), default=-1.0)
            processed_until = previous.get('processed_until', 0)
    if model is None:
        from faster_whisper import WhisperModel
        cache = next((parent / '.cache/huggingface/hub' for parent in Path(__file__).resolve().parents
                      if (parent / '.cache/huggingface/hub/models--Systran--faster-whisper-small').is_dir()), None)
        model = WhisperModel('small', device='cpu', compute_type='int8', cpu_threads=4,
                             local_files_only=True, download_root=str(cache) if cache else None)
    spans = list(windows(duration))
    with tempfile.TemporaryDirectory(prefix='asr-', dir=report_dir) as folder:
        wav = Path(folder) / 'chunk.wav'
        for index, (start, length) in enumerate(spans):
            if start + length <= processed_until:
                continue
            subprocess.run(['ffmpeg', '-v', 'error', '-y', '-ss', str(start), '-i', str(path),
                '-t', str(length), '-vn', '-ac', '1', '-ar', '16000', '-c:a', 'pcm_s16le', str(wav)],
                check=True, capture_output=True, creationflags=flags)
            # Decode the normalized WAV directly. This avoids incompatible PyAV
            # decode options between faster-whisper and newer PyAV versions.
            import numpy as np
            with wave.open(str(wav), 'rb') as audio:
                samples = np.frombuffer(audio.readframes(audio.getnframes()), dtype=np.int16).astype(np.float32) / 32768.0
            segments, _ = model.transcribe(samples, beam_size=1, vad_filter=True, word_timestamps=True)
            for segment in segments:
                words = getattr(segment, 'words', None)
                if words:
                    kept = [word for word in words if start + word.end > last_end + 0.04]
                    if not kept: continue
                    text = ''.join(word.word for word in kept).strip()
                    absolute_start, absolute_end = start + kept[0].start, start + kept[-1].end
                else:
                    absolute_start, absolute_end = start + segment.start, start + segment.end
                    if absolute_end <= last_end + 0.04: continue
                    text = segment.text.strip()
                if text:
                    output.append({'start': absolute_start, 'end': absolute_end, 'text': text})
                    last_end = max(last_end, absolute_end)
            # Save partial progress so a crash does not discard a long transcription.
            temporary = progress_file.with_suffix('.tmp')
            temporary.write_text(json.dumps({'duration': duration, 'source_sha256': source_hash,
                'processed_until': start + length, 'complete': index + 1 == len(spans),
                'segments': output}, ensure_ascii=False, indent=2), encoding='utf-8')
            temporary.replace(progress_file)
            if progress: progress(index + 1, len(spans))
    text = '\n'.join(item['text'] for item in output)
    (report_dir / 'transcript.txt').write_text(text, encoding='utf-8')
    if not text: raise ValueError('Речь в записи не распознана. Исходный файл сохранён.')
    return text
