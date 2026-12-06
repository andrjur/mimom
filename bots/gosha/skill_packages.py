"""Install new skill packages explicitly requested by the bot owner."""
import hashlib
from pathlib import Path
import re
import shutil
import tempfile


def requested(text):
    return bool(re.search(r'\b(?:добавь|создай|установи)\s+(?:мне\s+)?навык\b', text, re.I))


def install(outbox, destination):
    folder = Path(outbox) / 'skills'
    if not folder.is_dir(): return []
    destination = Path(destination)
    completed = []
    for package in sorted(folder.iterdir()):
        if package.is_symlink() or not package.is_dir() or not re.fullmatch(r'[a-z][a-z0-9-]{1,63}', package.name):
            raise ValueError('Invalid skill package')
        entries = list(package.rglob('*'))
        if len(entries) > 128 or any(p.is_symlink() for p in entries):
            raise ValueError('Invalid skill package contents')
        if sum(p.stat().st_size for p in entries if p.is_file()) > 16 * 1024 * 1024:
            raise ValueError('Skill package too large')
        skill = package / 'SKILL.md'
        text = skill.read_text(encoding='utf-8')
        header = re.match(r'^---\s*\n(.*?)\n---(?:\s*\n|$)', text, re.S)
        if not header or not re.search(r'^name:\s*[\'\"]?' + re.escape(package.name) + r'[\'\"]?\s*$', header[1], re.M) or not re.search(r'^description:\s*\S', header[1], re.M):
            raise ValueError('Invalid SKILL.md metadata')
        target = destination / package.name
        if target.exists():
            files = {str(p.relative_to(package)): hashlib.sha256(p.read_bytes()).hexdigest() for p in entries if p.is_file()}
            existing = {str(p.relative_to(target)): hashlib.sha256(p.read_bytes()).hexdigest() for p in target.rglob('*') if p.is_file()}
            if files != existing: raise ValueError('Existing skill requires an explicit update: ' + package.name)
        else:
            destination.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(prefix='.skill-install-', dir=destination) as temp:
                staged = Path(temp) / package.name
                shutil.copytree(package, staged)
                staged.rename(target)
        completed.append(str(target))
    return completed
