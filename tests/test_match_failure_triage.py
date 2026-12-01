"""Read-only classification tests; no model calls and no production writes."""
import unittest
from sqlalchemy import create_engine,text
from app.match_failure_triage import classify,snapshot,diagnostic_provenance
from tempfile import TemporaryDirectory
from pathlib import Path
import hashlib,json

class TriageTests(unittest.TestCase):
    def test_error_classes_are_conservative(self):
        cases={
            'Preliminary evaluation failed (ValueError): Gaps must be explicitly unverified':'legacy_format',
            'Preliminary evaluation failed (ConnectionError): Connection failure':'transport',
            'Preliminary evaluation failed (HTTPError): HTTP failure':'transport',
            'Potential contradiction: microsoft 365 is documented':'contradiction',
            'Unknown model problem':'other',
        }
        for reason,category in cases.items():
            with self.subTest(reason=reason):self.assertEqual(classify(reason),category)

    def test_provenance_refuses_archived_score_when_profile_changes(self):
        with TemporaryDirectory() as temp:
            folder=Path(temp);profile=folder/'career.md';profile.write_text('Current facts',encoding='utf-8')
            diagnostic=folder/'job_17_20261101.json'
            diagnostic.write_text(json.dumps({'_career_evidence':{
                'profile_sha256':hashlib.sha256(b'Old facts').hexdigest()}}))
            self.assertEqual(diagnostic_provenance(17,folder=folder,profile_path=profile),
                             'previous_profile_version')
            diagnostic.write_text(json.dumps({'_career_evidence':{
                'profile_sha256':hashlib.sha256(profile.read_bytes()).hexdigest()}}))
            self.assertEqual(diagnostic_provenance(17,folder=folder,profile_path=profile),
                             'current_profile')
            self.assertEqual(diagnostic_provenance(18,folder=folder,profile_path=profile),
                             'no_saved_diagnostic')

    def test_empty_database_returns_empty_report(self):
        engine=create_engine('sqlite:///:memory:')
        try:
            with engine.begin() as db:
                db.exec_driver_sql('CREATE TABLE jobs(id INTEGER PRIMARY KEY,title TEXT,company TEXT,status TEXT)')
                db.exec_driver_sql('CREATE TABLE match_verifications(job_id INTEGER,status TEXT, attempted_score INTEGER,attempts INTEGER,review_reason TEXT,last_checked_at TEXT)')
            report=snapshot(engine)
            self.assertEqual(report['count'],0)
            self.assertTrue(report['read_only'])
        finally:engine.dispose()

    def test_review_does_not_create_scores_or_update_records(self):
        engine=create_engine('sqlite:///:memory:')
        try:
            with engine.begin() as db:
                db.exec_driver_sql('CREATE TABLE jobs(id INTEGER PRIMARY KEY,title TEXT,company TEXT,status TEXT)')
                db.exec_driver_sql('CREATE TABLE match_verifications(job_id INTEGER,status TEXT, attempted_score INTEGER,attempts INTEGER,review_reason TEXT,last_checked_at TEXT)')
                db.execute(text("INSERT INTO jobs VALUES(1,'IT Role','Example','New')"))
                db.execute(text("INSERT INTO match_verifications VALUES(1,'needs_review',NULL,1,'Preliminary evaluation failed (ConnectionError)','2026-11-30')"))
            report=snapshot(engine)
            self.assertEqual(report['counts']['transport'],1)
            with engine.connect() as db:
                self.assertIsNone(db.execute(text('SELECT attempted_score FROM match_verifications')).scalar())
        finally:engine.dispose()

if __name__=='__main__': unittest.main()
