import json
import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

from app import sqlite_nightly_backup as backup


class NightlySQLiteBackupTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.source = self.root / 'live.sqlite3'
        self.folder = self.root / 'snapshots'
        with sqlite3.connect(self.source) as db:
            db.execute('CREATE TABLE jobs(id INTEGER PRIMARY KEY, title TEXT NOT NULL)')
            db.executemany('INSERT INTO jobs(title) VALUES(?)', [('IT Manager',), ('Systems Engineer',)])

    def run_backup(self, when=None, retention=30, source=None):
        return backup.create_snapshot(source or self.source, self.folder,
                                      completed_at=when, retention_count=retention)

    def test_snapshot_is_valid_manifested_and_source_is_unchanged(self):
        before = self.source.read_bytes()
        entry = self.run_backup(datetime(2026, 10, 29, 2, 45))
        self.assertEqual(self.source.read_bytes(), before)
        snapshot = self.folder / entry['file_name']
        self.assertTrue(snapshot.is_file())
        self.assertEqual(entry['integrity_result'], 'ok')
        self.assertEqual(entry['table_count'], 1)
        self.assertGreater(entry['size_bytes'], 0)
        self.assertEqual(snapshot.stat().st_size, entry['size_bytes'])
        manifest = json.loads((self.folder / 'manifest.json').read_text())
        self.assertEqual(manifest['snapshots'], [entry])
        self.assertEqual(entry['journal_mode'], 'DELETE')
        with sqlite3.connect(f"file:{snapshot}?mode=ro", uri=True) as db:
            self.assertEqual(db.execute('PRAGMA integrity_check').fetchone()[0], 'ok')
            self.assertEqual(db.execute('SELECT COUNT(*) FROM jobs').fetchone()[0], 2)

    def test_snapshot_can_be_restored_with_sqlite_backup_api(self):
        entry = self.run_backup(datetime(2026, 10, 29, 2, 45))
        restored = self.root / 'restored.sqlite3'
        with sqlite3.connect(f"file:{self.folder / entry['file_name']}?mode=ro", uri=True) as source:
            with sqlite3.connect(restored) as target:
                source.backup(target)
        with sqlite3.connect(restored) as db:
            self.assertEqual(db.execute('PRAGMA integrity_check').fetchone()[0], 'ok')
            self.assertEqual(db.execute('SELECT title FROM jobs ORDER BY id').fetchall(),
                             [('IT Manager',), ('Systems Engineer',)])

    def test_repeated_invocation_is_unique_and_retention_keeps_seven(self):
        base = datetime(2026, 10, 1, 2, 45)
        entries = [self.run_backup(base + timedelta(days=i), retention=7) for i in range(9)]
        repeated = self.run_backup(base + timedelta(days=8), retention=7)
        self.assertNotEqual(entries[-1]['file_name'], repeated['file_name'])
        manifest = json.loads((self.folder / 'manifest.json').read_text())
        retained = [row for row in manifest['snapshots'] if row['retained']]
        self.assertEqual(len(retained), 7)
        self.assertEqual(retained[-1]['file_name'], repeated['file_name'])
        self.assertTrue(all((self.folder / row['file_name']).is_file() for row in retained))
        self.assertGreaterEqual(sum(row['integrity_result'] == 'ok' and row['retained'] for row in manifest['snapshots']), 7)

    def test_failure_is_recorded_without_removing_last_known_good(self):
        good = self.run_backup(datetime(2026, 10, 29, 2, 45))
        with self.assertRaisesRegex(RuntimeError, 'SOURCE_DATABASE_MISSING'):
            self.run_backup(source=self.root / 'missing.sqlite3')
        manifest = json.loads((self.folder / 'manifest.json').read_text())
        self.assertTrue((self.folder / good['file_name']).is_file())
        self.assertTrue(manifest['snapshots'][0]['retained'])
        self.assertEqual(manifest['events'][-1]['error_code'], 'SOURCE_DATABASE_MISSING')

    def test_daily_retention_keeps_latest_daily_copy_and_never_only_backup(self):
        entries = [self.run_backup(datetime(2026, 10, 29, 2, 45) + timedelta(seconds=i), retention=1)
                   for i in range(2)]
        self.assertTrue((self.folder / entries[-1]['file_name']).is_file())
        manifest = json.loads((self.folder / 'manifest.json').read_text())
        retained = [row for row in manifest['snapshots'] if row['retained']]
        self.assertEqual(len(retained), 1)
        self.assertEqual(retained[0]['file_name'], entries[-1]['file_name'])
        self.assertTrue((self.folder / entries[-1]['file_name']).is_file())


if __name__ == '__main__':
    unittest.main()
