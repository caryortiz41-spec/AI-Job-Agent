"""Unattempted job triage; never asserts a match score or submits applications."""
import unittest
from sqlalchemy import create_engine,text
from sqlalchemy.pool import StaticPool
from app.daily_application_readiness import snapshot
from app.job_classifier import classify

class FirstEvaluationTriageTests(unittest.TestCase):
    def setUp(self):
        self.engine=create_engine('sqlite://',poolclass=StaticPool,connect_args={'check_same_thread':False})
        self.addCleanup(self.engine.dispose)
        with self.engine.begin() as db:
            db.execute(text('CREATE TABLE jobs (id INTEGER PRIMARY KEY,title TEXT,company TEXT,location TEXT,category TEXT,description TEXT,salary_min INTEGER,match_score FLOAT,dismissed_at TEXT,status TEXT)'))
            db.execute(text('CREATE TABLE match_verifications (job_id INTEGER,status TEXT,attempted_score INTEGER,attempts INTEGER)'))
            desc='Coordinate IT infrastructure service delivery and manage enterprise technical projects. '*5
            for id,title,company,location,category in (
                (1,'Information Technology (IT) Project Manager III','RSFH','Work at Home, South Carolina',None),
                (2,'Systems Administrator','Other','Denver, CO',None),
                (3,'IT Manager','Old Application','Charleston, SC',None),
                (4,'IT Manager','Dismissed Employer','Charleston, SC',None),
                (5,'Registered Nurse','Hospital','Charleston, SC',None)):
                db.execute(text('INSERT INTO jobs VALUES (:id,:title,:company,:location,:category,:description,NULL,NULL,:dismissed,\'New\')'),dict(id=id,title=title,company=company,location=location,category=category,description=desc,dismissed='2026-11-01' if id==4 else None))
            db.execute(text("INSERT INTO match_verifications VALUES (3,'needs_review',NULL,1)"))

    def test_rsfh_project_manager_classification_is_technical_not_healthcare_clinical(self):
        self.assertEqual(classify('Information Technology (IT) Project Manager III',''), 'Technical Program Management')
        self.assertEqual(classify('Registered Nurse',''), 'Needs Review')

    def test_never_attempted_shortlist_excludes_failures_dismissals_and_nursing(self):
        result=snapshot(db_engine=self.engine,contacts=[],config={})
        self.assertEqual(result['first_evaluation_count'],3)
        self.assertEqual([j['job_id'] for j in result['first_evaluation_shortlist']],[1,2])
        self.assertEqual(result['first_evaluation_shortlist'][0]['category'],'Technical Program Management')
        self.assertEqual(next(a for a in result['actions'] if a['type']=='first_match_evaluation')['count'],3)
        with self.engine.connect() as db:
            self.assertIsNone(db.execute(text('SELECT match_score FROM jobs WHERE id=1')).scalar())
            self.assertEqual(db.execute(text('SELECT attempts FROM match_verifications WHERE job_id=3')).scalar(),1)

if __name__=='__main__':unittest.main()
