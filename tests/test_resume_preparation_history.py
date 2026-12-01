"""Tests for read-only resume attempt history and virtual deferral records."""
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from sqlalchemy import create_engine, text
from sqlalchemy.pool import StaticPool
from fastapi.testclient import TestClient
from app.main import app
from app.resume_preparation_history import history


class ResumePreparationHistoryTests(unittest.TestCase):
    def setUp(self):
        self.engine=create_engine('sqlite://',connect_args={'check_same_thread':False},poolclass=StaticPool)
        with self.engine.begin() as db:
            db.execute(text('CREATE TABLE jobs(id INTEGER PRIMARY KEY,company TEXT,title TEXT)'))
            db.execute(text('CREATE TABLE resume_history(id INTEGER PRIMARY KEY,job_id INTEGER,status TEXT,created_at TEXT,completed_at TEXT,error_message TEXT,pdf_path TEXT,markdown_path TEXT)'))
            db.execute(text("INSERT INTO jobs VALUES(1,'Example','IT Manager')"))

    def test_completed_and_failed_records_and_filters(self):
        with TemporaryDirectory() as folder:
            pdf=Path(folder)/'resume.pdf';pdf.write_bytes(b'%PDF-fixture')
            with self.engine.begin() as db:
                db.execute(text('INSERT INTO resume_history VALUES (1,1,:status,:start,:end,NULL,:pdf,NULL)'),
                           dict(status='completed',start='2026-11-15',end='2026-11-15',pdf=str(pdf)))
                db.execute(text('INSERT INTO resume_history VALUES (2,1,:status,:start,:end,:error,NULL,NULL)'),
                           dict(status='failed',start='2026-11-16',end='2026-11-16',error='Validation rejected'))
            with self.engine.connect() as db:
                all_rows=history('all',connection=db,candidates=[],cooldowns={})
                passed=history('completed',connection=db,candidates=[],cooldowns={})
                failed=history('failed',connection=db,candidates=[],cooldowns={})
            self.assertEqual([row['status'] for row in all_rows],['failed','completed'])
            self.assertEqual([row['id'] for row in passed],[1])
            self.assertTrue(passed[0]['pdf_available'])
            self.assertFalse(passed[0]['md_available'])
            self.assertEqual([row['id'] for row in failed],[2])
            self.assertFalse(failed[0]['pdf_available'])
            pdf.unlink()
            with self.engine.connect() as db:
                self.assertFalse(history('completed',connection=db,candidates=[],cooldowns={})[0]['pdf_available'])

    def test_deferred_records_are_current_virtual_entries_not_new_attempts(self):
        candidates=[dict(job_id=1,company='Example',title='IT Manager')]
        cooldowns={1:{'reason':'Repeated resume-plan validation rejection',
                      'last_failure_at':'2026-11-15T08:30:00',
                      'eligible_after':'2026-11-22T08:30:00'}}
        with self.engine.connect() as db:
            deferred=history('deferred',connection=db,candidates=candidates,cooldowns=cooldowns)
            all_rows=history('all',connection=db,candidates=candidates,cooldowns=cooldowns)
            stored=db.execute(text('SELECT COUNT(*) FROM resume_history')).scalar_one()
        self.assertEqual(len(deferred),1)
        self.assertEqual(deferred[0]['status'],'deferred')
        self.assertTrue(deferred[0]['virtual'])
        self.assertIsNone(deferred[0]['id'])
        self.assertEqual(deferred[0]['eligible_after'],'2026-11-22T08:30:00')
        self.assertEqual(len(all_rows),1)
        self.assertEqual(stored,0)

    def test_history_route_filters_and_existing_completed_download(self):
        with TestClient(app) as client:
            for query in ('','?status=completed','?status=failed','?status=deferred'):
                response=client.get('/resume-preparation/history'+query)
                self.assertEqual(response.status_code,200)
                self.assertIn('Resume Preparation History',response.text)
                self.assertNotIn('method="post"',response.text)
            self.assertEqual(client.get('/resume-preparation/history?status=unknown').status_code,400)
            health=client.get('/system-health')
            self.assertIn('/resume-preparation/history',health.text)
            completed=client.get('/resume-preparation/history?status=completed')
            self.assertIn('/resume/history/',completed.text)
            self.assertIn('/download/pdf',completed.text)

    def test_template_escapes_failed_reason_and_employer(self):
        fake=[{'id':1,'job_id':1,'company':'<script>alert(1)</script>',
               'title':'IT Manager','status':'failed','virtual':False,
               'created_at':'2026-11-15','completed_at':'2026-11-15',
               'error':'<img src=x onerror=alert(1)>','pdf_available':False,'md_available':False}]
        with patch('app.resume_preparation_history.history',return_value=fake):
            with TestClient(app) as client: response=client.get('/resume-preparation/history')
        self.assertEqual(response.status_code,200)
        self.assertNotIn('<script>alert(1)</script>',response.text)
        self.assertNotIn('<img src=x onerror=alert(1)>',response.text)
        self.assertIn('&lt;script&gt;',response.text)

if __name__=='__main__':unittest.main()
