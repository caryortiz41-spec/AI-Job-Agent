"""Privacy and grounded evidence checks for attended review documents."""
import unittest
import json
import stat
from tempfile import TemporaryDirectory
from pathlib import Path
from sqlalchemy import create_engine,text
from app.pilot_evidence_brief import build,save_private,run
from tests.test_standing_match_screen import JOB,PROFILE,RULES

class EvidenceBriefTests(unittest.TestCase):
    def test_only_exact_profile_quotes_can_be_attached(self):
        job=dict(JOB,id=99,url='https://example.invalid/role',dismissed_at=None)
        result=build(job,{'attempted_score':81},PROFILE,RULES)
        self.assertEqual(result['preliminary_score_unverified'],81)
        for topic in result['overlap_topics_with_exact_profile_excerpts']:
            for source in topic['source_excerpts']:
                self.assertIn(source['exact_career_profile_excerpt'],PROFILE)
        self.assertFalse(result['qualifications_verified'])
        self.assertFalse(result['application_authorized'])
        self.assertFalse(result['employer_contacted'])

    def test_missing_profile_or_dismissed_job_refused(self):
        job=dict(JOB,id=99,dismissed_at=None)
        with self.assertRaises(ValueError):build(job,{'attempted_score':81},'',RULES)
        with self.assertRaises(ValueError):build(dict(job,dismissed_at='2026-12-01'),{'attempted_score':81},PROFILE,RULES)

    def test_private_file_is_owner_only_and_symlink_refused(self):
        with TemporaryDirectory() as folder:
            path=Path(folder)/'private.json'
            save_private({'private':'test'},path)
            self.assertEqual(stat.S_IMODE(path.stat().st_mode),0o600)
            self.assertEqual(json.loads(path.read_text())['private'],'test')
            bad=Path(folder)/'alias.json'
            bad.symlink_to(path)
            with self.assertRaises(ValueError):save_private({'private':'new'},bad)
            self.assertEqual(json.loads(path.read_text())['private'],'test')

    def test_db_score_untouched_by_private_review(self):
        with TemporaryDirectory() as folder:
            db=create_engine('sqlite:///:memory:')
            try:
                with db.begin() as c:
                    c.exec_driver_sql('''CREATE TABLE jobs(id INTEGER PRIMARY KEY,title TEXT,company TEXT,
                        description TEXT,url TEXT,match_score REAL,salary_min INTEGER,salary_max INTEGER,
                        category TEXT,status TEXT,dismissed_at TEXT)''')
                    c.exec_driver_sql('''CREATE TABLE match_verifications(job_id INTEGER,attempted_score REAL,review_reason TEXT,status TEXT)''')
                    c.execute(text('''INSERT INTO jobs VALUES(99,'IT Manager','Example',:desc,
                        'https://example.invalid',NULL,90000,120000,'IT Management','New',NULL)'''),{'desc':JOB['description']})
                    c.execute(text('''INSERT INTO match_verifications VALUES(99,81,:reason,'needs_review')'''),{'reason':'PRELIMINARY — unverified AI assessment. Exact profile quotations checked'})
                report,path=run(99,db_engine=db,profile=PROFILE,rules=RULES,output=Path(folder)/'brief.json')
                self.assertTrue(path.exists())
                self.assertFalse(report['application_authorized'])
                with db.connect() as c:self.assertIsNone(c.execute(text('SELECT match_score FROM jobs WHERE id=99')).scalar())
            finally:db.dispose()

if __name__=='__main__':unittest.main()
