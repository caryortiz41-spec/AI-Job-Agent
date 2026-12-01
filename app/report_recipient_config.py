"""Owner-only local report recipient configuration; never commit recipient data.

A fresh checkout with no private config has no report recipients and cannot send.
The local file is config/report_recipients.json, ignored by Git and mode 0600.
"""
from __future__ import annotations
import json
import os
import re
import stat
from pathlib import Path

CONFIG = Path(__file__).resolve().parents[1] / 'config' / 'report_recipients.json'
EMAIL = re.compile(r'[^\s<>@]+@[^\s<>@]+\.[^\s<>@]+\Z')


def recipient(kind: str) -> str:
    if kind not in ('daily', 'attorney'):
        raise ValueError('Unsupported report recipient type')
    try:
        if CONFIG.is_symlink():
            return ''
        info = CONFIG.stat()
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) & 0o077:
            return ''
        data = json.loads(CONFIG.read_text(encoding='utf-8'))
        value = data.get(kind, '') if isinstance(data, dict) else ''
        return value if isinstance(value, str) and EMAIL.fullmatch(value) else ''
    except (OSError, ValueError, TypeError):
        return ''
