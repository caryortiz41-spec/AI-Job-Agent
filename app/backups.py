"""Consistent local snapshots before workflow database writes."""
from datetime import datetime, timezone
from pathlib import Path
import sqlite3

ROOT = Path(__file__).resolve().parent.parent


def backup_database():
    destination = ROOT / 'backups' / ('jobs_' + datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S_%f') + '.db')
    destination.parent.mkdir(exist_ok=True)
    with sqlite3.connect(ROOT / 'data/jobs.db') as source, sqlite3.connect(destination) as target:
        source.backup(target)
    return destination
