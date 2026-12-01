"""Isolated tests: Lifepoint official job discovery, no application actions."""
import unittest
from unittest.mock import Mock
from sqlalchemy import create_engine,select
from sqlalchemy.orm import sessionmaker
from app.models import Base,Job
from app import lifepoint_direct_search as src


def listing(title='Architect-Network Engineer',location='Health Support Center, Brentwood, TN',href='/job/architect-network-engineer/brentwood-tn/359800/'):
    return f'''<li class="Results__list__item"><a href="{href}"><h3 class="title">{title}</h3><p class="location">{location}</p><p class="career-area">Information Technology | Full Time | Day</p></a></li>'''


class LifepointDirectSearchTests(unittest.TestCase):
    def setUp(self):
        self.engine=create_engine('sqlite://')
        Base.metadata.create_all(self.engine)
        self.addCleanup(self.engine.dispose)
        self.factory=sessionmaker(bind=self.engine)
        self.detail='<html><main><section class="Desc"><h1>Architect-Network Engineer</h1><p>'+('Manage enterprise networks and healthcare systems. '*18)+'</p></section></main></html>'

    def fake_get(self,url,**kwargs):
        response=Mock();response.url=url;response.status_code=200;response.raise_for_status.return_value=None
        response.text=self.detail if '/job/' in url else '<ul>'+listing()+listing('Package Handler','Brentwood, TN','/job/package-handler/brentwood-tn/123/')+'</ul>'
        return response

    def test_extract_only_verified_it_cards_and_dedupe(self):
        html=listing()+listing()+listing('Package Handler','Brentwood, TN','/job/package-handler/brentwood-tn/123/')+listing(href='https://malicious.example/job/xx/yy/1/')
        cards=src.extract_cards(html)
        self.assertEqual(len(cards),1)
        self.assertEqual(cards[0]['title'],'Architect-Network Engineer')
        self.assertIn('lifepointhealth.net',cards[0]['url'])

    def test_two_runs_import_one_verified_job_without_salary_invention(self):
        self.assertEqual(src.import_jobs(get=self.fake_get,session_factory=self.factory),(1,1))
        self.assertEqual(src.import_jobs(get=self.fake_get,session_factory=self.factory),(1,0))
        with self.factory() as db:
            jobs=list(db.scalars(select(Job)).all())
            self.assertEqual(len(jobs),1)
            self.assertIsNone(jobs[0].salary_min)
            self.assertIsNone(jobs[0].match_score)
            self.assertEqual(jobs[0].source,'Lifepoint official careers')
            self.assertGreater(len(jobs[0].description),250)

    def test_skips_unverified_detail_without_saving_partial_job(self):
        def get(url,**kwargs):
            response=self.fake_get(url,**kwargs)
            if '/job/' in url:response.url='https://phishing.example/job'
            return response
        self.assertEqual(src.import_jobs(get=get,session_factory=self.factory),(1,0))
        with self.factory() as db:self.assertEqual(len(list(db.scalars(select(Job)).all())),0)

    def test_official_healthcare_it_titles_are_eligible(self):
        for title in ('Manager, Technology Finance Reporting',
                      'Clinical Adoption Ambulatory Access Management Analyst - Remote',
                      'Senior Analyst, Business Systems- Cerner Charge Services'):
            with self.subTest(title=title):
                self.assertTrue(src.eligible_title(title))
        self.assertFalse(src.eligible_title('Package Handler'))

    def test_recognized_category_with_unrelated_titles_is_valid_empty(self):
        def get(url,**kwargs):
            response=Mock();response.raise_for_status.return_value=None
            response.text='<ul>'+listing('Package Handler','Brentwood, TN','/job/package-handler/brentwood-tn/123/')+'</ul>'
            return response
        self.assertEqual(src.fetch_cards(get),[])
        self.assertEqual(src.import_jobs(get=get,session_factory=self.factory),(0,0))

    def test_malformed_category_fails_closed(self):
        def get(url,**kwargs):
            response=Mock();response.raise_for_status.return_value=None
            response.text='<html><body>Login required</body></html>'
            return response
        with self.assertRaisesRegex(ValueError,'no verifiable job cards'):
            src.fetch_cards(get)

    def test_no_other_employer_links_allowed(self):
        for url in ('https://malicious.example/job/engineer/1/', 'https://jobs.lifepointhealth.net.evil.example/job/engineer/1/'):
            with self.assertRaises(ValueError):src.fetch_description(url,get=self.fake_get)

if __name__=='__main__':unittest.main()
