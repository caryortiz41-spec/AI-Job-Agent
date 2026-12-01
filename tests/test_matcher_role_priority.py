"""Never let freshly imported sales/product roles crowd out core IT roles."""
import unittest
from unittest.mock import patch
from sqlalchemy import create_engine,text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from app.models import Base,Job
from app.ai_matcher import get_jobs

class MatchingPriorityTests(unittest.TestCase):
    def setUp(self):
        self.db=create_engine('sqlite://',poolclass=StaticPool,connect_args={'check_same_thread':False})
        self.addCleanup(self.db.dispose)
        Base.metadata.create_all(self.db)
        self.sessions=sessionmaker(bind=self.db)
        with self.db.begin() as connection:
            connection.execute(text('CREATE TABLE match_verifications(job_id INTEGER,status TEXT,attempts INTEGER)'))
        positions=[
          (1,'Senior Software Engineer, Infrastructure','San Francisco, CA','New'),
          (2,'Sales Engineer','Charleston, SC','New'),
          (3,'IT Manager','Denver, CO','New'),
          (4,'Systems Engineer','Charleston, SC','New'),
          (5,'Technical Program Manager','Remote, USA','New'),
          (6,'Director of IT Operations','Austin, TX','Expired'),
          (7,'IT Director','Chicago, IL','Applied'),
          (8,'IT Support Manager','Remote, USA','New'),
          (9,'Customer Success Manager','Remote, USA','New'),
          (10,'IT Manager','Charleston, SC','New'),
        ]
        with self.sessions() as db:
            for job_id,title,location,status in positions:
                db.add(Job(id=job_id,title=title,company='Test',location=location,
                           status=status,category='Needs Review',description='An IT role with responsibilities. '*15))
            db.commit()
    def test_operational_roles_first_even_when_old(self):
        with patch('app.ai_matcher.SessionLocal',self.sessions):
            jobs=get_jobs(10)
        ids=[job['id'] for job in jobs]
        self.assertEqual(ids[:3],[10,8,3])
        self.assertLess(ids.index(4),ids.index(5))
        self.assertLess(ids.index(5),ids.index(2))
        self.assertLess(ids.index(5),ids.index(1))
        self.assertNotIn(6,ids)
        self.assertNotIn(7,ids)
    def test_batch_limit_does_not_take_sales_over_it(self):
        with patch('app.ai_matcher.SessionLocal',self.sessions):
            ids=[job['id'] for job in get_jobs(3)]
        self.assertEqual(ids,[10,8,3])

if __name__=='__main__':unittest.main()
