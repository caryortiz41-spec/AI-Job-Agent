"""Atomic, SQLite-native nightly snapshots of this project's live database."""
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote
from zoneinfo import ZoneInfo
import fcntl
import hashlib
import json
import os
import sqlite3
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
SOURCE_DB = ROOT / 'data' / 'jobs.db'
BACKUP_DIR = ROOT / 'backups' / 'nightly_sqlite'
MANIFEST = BACKUP_DIR / 'manifest.json'
RETENTION_COUNT = 30
MINIMUM_SNAPSHOTS = 7
EASTERN = ZoneInfo('America/New_York')


class BackupBusy(RuntimeError):
    pass


def _timestamp(value=None):
    value = value or datetime.now(EASTERN)
    if value.tzinfo is None:
        value = value.replace(tzinfo=EASTERN)
    else:
        value = value.astimezone(EASTERN)
    return value.isoformat(timespec='seconds')


def _instant(value):
    try:
        return datetime.fromisoformat(value).timestamp()
    except (TypeError, ValueError, OverflowError):
        return 0.0


def _eastern_day(row):
    try:
        return datetime.fromisoformat(row['completed_at']).astimezone(EASTERN).date().isoformat()
    except (KeyError, TypeError, ValueError, OverflowError):
        return ''


def _load_manifest(path):
    if not path.exists():
        return {'schema_version': 1, 'snapshots': [], 'events': []}
    try:
        value = json.loads(path.read_text(encoding='utf-8'))
        if value.get('schema_version') != 1 or not isinstance(value.get('snapshots'), list):
            raise ValueError
        value.setdefault('events', [])
        return value
    except (OSError, ValueError, TypeError):
        raise RuntimeError('BACKUP_MANIFEST_INVALID') from None


def _atomic_json(path, value):
    data = (json.dumps(value, indent=2, sort_keys=True) + '\n').encode('utf-8')
    fd, name = tempfile.mkstemp(prefix='.manifest-', suffix='.tmp', dir=path.parent)
    temp = Path(name)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, 'wb') as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, path)
        os.chmod(path, 0o600)
        directory_fd = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
    finally:
        temp.unlink(missing_ok=True)


def _source_uri(path):
    # URI read-only mode prevents accidental creation or mutation of the source.
    return 'file:' + quote(str(path.resolve()), safe='/') + '?mode=ro'


def _validate(path):
    uri = _source_uri(path)
    with sqlite3.connect(uri, uri=True, timeout=10) as db:
        db.execute('PRAGMA query_only=ON')
        result = db.execute('PRAGMA integrity_check').fetchone()
        table_count = db.execute("SELECT COUNT(*) FROM sqlite_master WHERE type='table'").fetchone()[0]
        db.execute('SELECT name FROM sqlite_master LIMIT 1').fetchone()
    if not result or result[0] != 'ok':
        raise RuntimeError('SNAPSHOT_INTEGRITY_CHECK_FAILED')
    return result[0], int(table_count)


def _sha256(path):
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


def _retain(manifest, backup_dir, retention_count):
    snapshots = manifest['snapshots']
    known_good = [row for row in snapshots if row.get('integrity_result') == 'ok'
                  and row.get('retained', True) and (backup_dir / row.get('file_name', '')).is_file()]
    known_good.sort(key=lambda row: (_instant(row.get('completed_at')), row.get('file_name', '')))
    keep_days = max(MINIMUM_SNAPSHOTS, int(retention_count))
    latest_for_day = {}
    for row in known_good:
        day = _eastern_day(row)
        if day:
            latest_for_day[day] = row
    selected_days = sorted(latest_for_day, key=lambda day: _instant(latest_for_day[day].get('completed_at')))[-keep_days:]
    keep_ids = {latest_for_day[day]['file_name'] for day in selected_days}
    # Keep the newest known-good snapshot unconditionally, even if retention is misconfigured.
    if known_good:
        keep_ids.add(known_good[-1]['file_name'])
    for row in snapshots:
        exists = (backup_dir / row.get('file_name', '')).is_file()
        if row.get('retained', True) and row.get('file_name') not in keep_ids and exists:
            (backup_dir / row['file_name']).unlink()
            row['retained'] = False
        elif not exists:
            row['retained'] = False


def _failed_manifest(manifest_path, code, when):
    try:
        manifest = _load_manifest(manifest_path)
        manifest['events'].append({'status': 'failed', 'error_code': code, 'completed_at': when})
        _atomic_json(manifest_path, manifest)
    except Exception:
        # Preserve the primary backup error. Failure is also returned to systemd's journal.
        pass


def create_snapshot(db_path=SOURCE_DB, backup_dir=BACKUP_DIR, *, completed_at=None,
                    retention_count=RETENTION_COUNT, busy_timeout=30):
    source = Path(db_path).resolve()
    folder = Path(backup_dir).resolve()
    manifest_path = folder / 'manifest.json'
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(folder, 0o700)
    lock_path = folder / '.backup.lock'
    lock = lock_path.open('a+b')
    os.chmod(lock_path, 0o600)
    try:
        try:
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise BackupBusy('BACKUP_ALREADY_RUNNING') from None
        when = _timestamp(completed_at)
        if not source.is_file():
            _failed_manifest(manifest_path, 'SOURCE_DATABASE_MISSING', when)
            raise RuntimeError('SOURCE_DATABASE_MISSING')
        fd, temp_name = tempfile.mkstemp(prefix='.sqlite-snapshot-', suffix='.tmp', dir=folder)
        os.close(fd)
        temp_path = Path(temp_name)
        try:
            source_uri = _source_uri(source)
            with sqlite3.connect(source_uri, uri=True, timeout=busy_timeout) as src:
                src.execute(f'PRAGMA busy_timeout={int(busy_timeout * 1000)}')
                journal_mode = src.execute('PRAGMA journal_mode').fetchone()[0]
                with sqlite3.connect(temp_path, timeout=busy_timeout) as dest:
                    src.backup(dest, pages=256, sleep=0.05)
                    dest.commit()
            integrity, table_count = _validate(temp_path)
            with temp_path.open('rb') as stream:
                os.fsync(stream.fileno())
            instant = completed_at or datetime.now(EASTERN)
            if instant.tzinfo is None:
                instant = instant.replace(tzinfo=EASTERN)
            else:
                instant = instant.astimezone(EASTERN)
            safe_stamp = instant.strftime('%Y%m%dT%H%M%S%z')
            prefix = ''.join(ch if ch.isalnum() or ch in '-_' else '_' for ch in ROOT.name)
            filename = f'{prefix}_jobs_{safe_stamp}.sqlite3'
            target = folder / filename
            if target.exists():
                filename = f'{prefix}_jobs_{safe_stamp}_{time.time_ns()}.sqlite3'
                target = folder / filename
            os.chmod(temp_path, 0o600)
            os.replace(temp_path, target)
            directory_fd = os.open(folder, os.O_RDONLY)
            try:
                os.fsync(directory_fd)
            finally:
                os.close(directory_fd)
            entry = {
                'file_name': filename,
                'source_database': str(source),
                'size_bytes': target.stat().st_size,
                'sha256': _sha256(target),
                'journal_mode': str(journal_mode).upper(),
                'integrity_result': integrity,
                'table_count': table_count,
                'completed_at': when,
                'retained': True,
            }
            manifest = _load_manifest(manifest_path)
            manifest['snapshots'].append(entry)
            _retain(manifest, folder, retention_count)
            _atomic_json(manifest_path, manifest)
            return entry
        except Exception as exc:
            temp_path.unlink(missing_ok=True)
            if not isinstance(exc, BackupBusy):
                _failed_manifest(manifest_path, exc.args[0] if exc.args and isinstance(exc.args[0], str) else type(exc).__name__, when)
            raise
    finally:
        lock.close()


def main():
    entry = create_snapshot()
    print(f"SQLite snapshot verified: {entry['file_name']} ({entry['size_bytes']} bytes; integrity={entry['integrity_result']})")


if __name__ == '__main__':
    main()
