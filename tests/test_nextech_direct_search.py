"""NexTech staffing job board importer safety and deduplication tests."""
import unittest
from unittest.mock import Mock
from sqlalchemy import create_engine,select
from sqlalchemy.orm import sessionmaker
from app.models import Base,Job
from app import nextech_direct_search as search


def listing(title='IT Knowledge Management Analyst',loc='Memphis, TN',job='2078-it-knowledge-management-analyst-memphis-tn'):
    return f'<a href="https://www.nextech-solutions.com/job/{job}/"><h4 class="jobtitlemeta">{title}<br/>Posted:November 13, 2026</h4><h4 class="joblocationmeta">{loc}</h4><h4 class="joblocationmeta">Contract</h4></a>'

class NexTechTests(unittest.TestCase):
    def setUp(self):
        self.engine=create_engine('sqlite://');Base.metadata.create_all(self.engine)
        self.addCleanup(self.engine.dispose)
        self.factory=sessionmaker(bind=self.engine)
        self.detail='<article class="job_listing"><h1>IT Knowledge Management Analyst</h1><div class="fl-post-content">'+('Create technical documentation, AI knowledge management and IT standards. '*16)+'</div></article>'

    def get(self,url,**kwargs):
        r=Mock();r.url=url;r.raise_for_status.return_value=None
        r.text=self.detail if '/job/' in url else listing()+listing('Marketing Specialist',job='3333-marketing-specialist-memphis')+listing('Technical Support Specialist','London, United Kingdom',job='3334-technical-support-specialist-london')
        return r

    def test_only_eligible_us_roles_with_valid_requisition(self):
        cards=search.extract_cards(listing()+listing('Marketing Specialist',job='3333-marketing-specialist-memphis')+listing('Technical Support Specialist','London, United Kingdom',job='3334-technical-support-specialist-london')+listing())
        self.assertEqual(len(cards),1)
        self.assertEqual(cards[0]['location'],'Memphis, TN')

    def test_import_once_unknown_salary_and_match(self):
        self.assertEqual(search.import_jobs(get=self.get,session_factory=self.factory),(1,1))
        self.assertEqual(search.import_jobs(get=self.get,session_factory=self.factory),(1,0))
        with self.factory() as db:
            jobs=list(db.scalars(select(Job)).all())
            self.assertEqual(len(jobs),1)
            self.assertEqual(jobs[0].source,'NexTech Solutions official careers')
            self.assertIsNone(jobs[0].salary_min)
            self.assertIsNone(jobs[0].match_score)

    def test_redirect_to_wrong_requisition_refused(self):
        def bad(url,**kwargs):
            r=self.get(url,**kwargs)
            if '/job/' in url:r.url='https://www.nextech-solutions.com/job/9999-wrong-role/'
            return r
        self.assertEqual(search.import_jobs(get=bad,session_factory=self.factory),(1,0))
        with self.factory() as db:self.assertEqual(len(list(db.scalars(select(Job)).all())),0)

    def test_off_domain_lookalike_refused(self):
        card=search.extract_cards(listing())[0]
        card['url']='https://www.nextech-solutions.com.evil.example/job/2078-it-knowledge-management-analyst-memphis-tn/'
        with self.assertRaises(ValueError):search.fetch_detail(card,get=self.get)

if __name__=='__main__':unittest.main()
