"""Per-job delivery checkpoints. Telegram has no exactly-once send key."""
import hashlib
import json
from pathlib import Path
import threading

local = threading.local()


class RetryTask(Exception):
    pass


def atomic_json(path, value):
    path = Path(path)
    temporary = path.with_suffix(path.suffix + '.tmp')
    temporary.write_text(json.dumps(value, ensure_ascii=False), encoding='utf-8')
    temporary.replace(path)


class Delivery:
    def __init__(self, path):
        self.path = Path(path)
        self.entries = json.loads(self.path.read_text(encoding='utf-8')) if self.path.exists() else {}
        self.counts = {}

    def call(self, method, data, files, invoke):
        # Identity contains content hashes, never the bot token or file bytes.
        media = {}
        for key, item in (files or {}).items():
            stream = item[1]
            position = stream.tell()
            digest = hashlib.sha256()
            for chunk in iter(lambda: stream.read(1024 * 1024), b''):
                digest.update(chunk)
            stream.seek(position)
            media[key] = [item[0], digest.hexdigest()]
        signature = hashlib.sha256(json.dumps([method, data, media], sort_keys=True).encode()).hexdigest()
        index = self.counts.get(signature, 0)
        self.counts[signature] = index + 1
        key = signature + ':' + str(index)
        previous = self.entries.get(key, {})
        if previous.get('status') == 'sent':
            return previous.get('result')
        self.entries[key] = {'status': 'sending', 'method': method}
        atomic_json(self.path, self.entries)
        result = invoke()
        self.entries[key] = {'status': 'sent', 'method': method, 'result': result}
        atomic_json(self.path, self.entries)
        return result
