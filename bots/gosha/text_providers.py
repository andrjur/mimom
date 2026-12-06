"""Explicit text-only providers. Secrets never appear in diagnostics or URLs."""
import json
import os
from pathlib import Path
import re
import time
import rusgpt_accounts

PROVIDERS = {
    'gonka': ('Knyazev AI', 'https://knyazevai.work/v1', 'deepseek-v4-flash'),
    'rusgpt': ('RusGPT', 'https://rus-gpt.com/api/v1', 'qwen/qwen3.8-flash'),
}


def env_key(root):
    """Read only the supported setting, without executing shell substitutions."""
    path = Path(root) / '.env'
    if not path.is_file():
        return ''
    value = ''
    for line in path.read_text(encoding='utf-8-sig').splitlines():
        name, sep, candidate = line.strip().partition('=')
        if sep and name.strip() == 'RUSGPT_API_KEY':
            candidate = candidate.strip()
            if len(candidate) >= 2 and candidate[0] == candidate[-1] and candidate[0] in ('"', "'"):
                candidate = candidate[1:-1]
            value = candidate
    return value


def model_options(root):
    path = Path(root) / 'rusgpt-models.json'
    return json.loads(path.read_text(encoding='utf-8')) if path.is_file() else [PROVIDERS['rusgpt'][2]]


def model_for(account, root):
    path = Path(root) / 'rusgpt-config.json'
    config = json.loads(path.read_text(encoding='utf-8-sig')) if path.exists() else {}
    return account.get('rusgpt_model') or config.get('model', PROVIDERS['rusgpt'][2])


def requires_personal(model, root):
    path = Path(root)/'rusgpt-prices.json'
    if not path.is_file():
        path = Path(__file__).resolve().parent/'rusgpt-prices.json'
    try:
        saved = json.loads(path.read_text(encoding='utf-8'))
        if not 0 <= time.time()-saved['observed_at'] <= 3600:
            return True
        price = saved['prices'][model]
        if price['currency'] != 'RUB' or price['units'] != {'input':'mtok', 'output':'mtok'}:
            return True
        values = [float(price[k]) for k in ('input', 'output')]
        return any(not 0 <= value <= 600 for value in values)
    except (OSError, ValueError, KeyError, TypeError):
        return True


def refresh_prices(root, key, session):
    path = Path(root)/'rusgpt-prices.json'
    try:
        if path.exists() and time.time()-json.loads(path.read_text())['observed_at'] < 300:
            return
        response = session.get('https://rus-gpt.com/api/v1/models',
            headers={'Authorization':'Bearer '+key}, timeout=(10,25), allow_redirects=False)
        if response.status_code != 200:
            return
        prices = {item['id']:item['pricing'] for item in response.json()['data']
                  if item.get('model_class') == 'chat' and item.get('pricing')}
        if not prices:
            return
        temp = path.with_suffix('.tmp')
        temp.write_text(json.dumps({'observed_at':time.time(), 'prices':prices}), encoding='utf-8')
        temp.replace(path)
    except Exception:
        pass


def settings(root, provider='gonka', model_override=None, user=None, session=None):
    if provider not in PROVIDERS:
        raise ValueError('Unknown text provider')
    root = Path(root)
    label, base, default_model = PROVIDERS[provider]
    prefix = 'knyazev' if provider == 'gonka' else 'rusgpt'
    config_path = root / (prefix + '-config.json')
    config = json.loads(config_path.read_text(encoding='utf-8-sig')) if config_path.exists() else {}
    key_path = root / ('knyazev-api-key.txt' if provider == 'gonka' else 'private/rusgpt-api-key.txt')
    key = key_path.read_text(encoding='utf-8-sig').strip() if key_path.exists() else ''
    if provider == 'rusgpt' and not key:
        key = os.environ.get('RUSGPT_API_KEY', '').strip() or env_key(root)
    personal = None
    if provider == 'rusgpt' and user is not None:
        personal = rusgpt_accounts.personal_key(root, user)
        if personal:
            key = personal
    if not key or any(c.isspace() for c in key):
        raise ValueError(label + ': API key is not configured')
    model = model_override or config.get('model', default_model)
    if not isinstance(model, str) or not re.fullmatch(r'[A-Za-z0-9_./:-]{1,150}', model):
        raise ValueError(label + ': invalid model')
    if provider == 'rusgpt' and user is not None:
        # A decryption error must never silently fall back to the owner's key.
        if personal:
            key = personal
        else:
            if session is not None:
                refresh_prices(root, key, session)
            if requires_personal(model, root):
                raise ValueError('Эта модель дороже 600 ₽ за 1M токенов или её цена не подтверждена. Подключите свой ключ: /rusgpt connect. Общий ключ не использован.')
    return dict(provider=provider, label=label, base=base, key=key, model=model,
                max_tokens=min(4000, max(128, int(config.get('max_tokens', 1800)))))
