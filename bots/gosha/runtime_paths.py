"""Resolve the desktop CLI even when launched by Windows Startup."""
import os
import shutil
from pathlib import Path


def codex_executable():
    candidates = [os.environ.get('CODEX_CLI_PATH'), shutil.which('codex')]
    root = Path(os.environ.get('LOCALAPPDATA', str(Path.home() / 'AppData/Local')))
    installed = root / 'OpenAI/Codex/bin'
    if installed.is_dir():
        candidates.extend(sorted(installed.glob('*/codex.exe'),
                                 key=lambda p: p.stat().st_mtime, reverse=True))
    for candidate in candidates:
        if candidate and Path(candidate).is_file():
            return str(Path(candidate).resolve())
    raise FileNotFoundError('Codex CLI executable is not installed or cannot be located')
