"""The daily first-evaluation queue prefers relevant SC jobs without excluding the US."""
import unittest
from unittest.mock import patch
from sqlalchemy import create_engine,text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from app.models import Base,Job
from app.ai_matcher import get_jobs

class LocalPriorityTests(unittest.TestCase):
    def setUp(self):
        self.db=create_engine('sqlite://',poolclass=StaticPool,connect_args={'check_same_thread':False})
        self.addCleanup(self.db.dispose)
        Base.metadata.create_all(self.db)
        self.sessions=sessionmaker(bind=self.db)
        with self.db.begin() as conn:
            conn.execute(text('CREATE TABLE match_verifications(job_id INTEGER,status TEXT,attempts INTEGER)'))
        with self.sessions() as session:
            jobs=[
                Job(id=1,title='Systems Administrator',company='National',location='Denver, Colorado',description='Maintain enterprise servers. '*15),
                Job(id=2,title='Systems Administrator',company='Local',location='Charleston, SC',description='Maintain enterprise servers. '*15),
                Job(id=3,title='Systems Administrator',company='Statewide',location='Any city in South Carolina',description='Maintain enterprise servers. '*15),
                Job(id=4,title='IT Manager',company='National Leader',location='Austin, TX',description='Lead IT operations. '*15),
                Job(id=5,title='Systems Administrator',company='Already Reviewed',location='Charleston, SC',description='Maintain enterprise servers. '*15),
                Job(id=6,title='Systems Administrator',company='Dismissed',location='Charleston, SC',description='Maintain enterprise servers. '*15,dismissed_at='2026-11-15')]
            session.add_all(jobs);session.commit()
            session.execute(text("INSERT INTO match_verifications VALUES (5,'needs_review',1)"));session.commit()

    def test_local_tiebreaker_and_nationwide_roles_retained(self):
        with patch('app.ai_matcher.SessionLocal',self.sessions):
            rows=get_jobs(10)
        self.assertEqual([r['id'] for r in rows],[4,3,2,1])
        self.assertIsNone(rows[0]['salary_min'])

    def test_limit_preserves_role_priority_and_unknown_salary(self):
        with patch('app.ai_matcher.SessionLocal',self.sessions):
            rows=get_jobs(2)
        self.assertEqual([r['id'] for r in rows],[4,3])

if __name__=='__main__':unittest.main()
