"""Test official Nintendo direct import without touching the production DB."""
import unittest
from unittest.mock import Mock
from sqlalchemy import create_engine,select
from sqlalchemy.orm import sessionmaker
from app.models import Base,Job
from app import nintendo_direct_search as source


def card(title='Lead Systems Administrator (NTD)',location='Redmond, WA',department='Software Development',requisition='4415221009'):
    return f'<a class="job-card_card__n3jeM" href="/jobs/{requisition}/"><h3 class="job-card_card__title__Kjhwq">{title}</h3><div class="job-card_card__detail__3CxhX"><span>{location}</span></div><div class="job-card_card__detail__3CxhX"><span>{department}</span></div></a>'

class NintendoDirectTests(unittest.TestCase):
    def setUp(self):
        self.engine=create_engine('sqlite://')
        Base.metadata.create_all(self.engine)
        self.addCleanup(self.engine.dispose)
        self.factory=sessionmaker(bind=self.engine)
        self.detail='<main><h1 class="star-heading_root__N3PWH">Lead Systems Administrator (NTD)</h1><section>'+('Lead enterprise systems and servers across technical teams. '*18)+'</section></main>'

    def get(self,url,**kwargs):
        response=Mock();response.url=url;response.raise_for_status.return_value=None
        response.text=self.detail if '/jobs/4415221009/' in url else card()+card('Intern - IT Project Manager',requisition='4417316009')+card('Character Artist',requisition='1111111111')
        return response

    def test_screens_only_us_and_technical_roles_not_internships(self):
        html=card()+card(location='Toronto, Canada',requisition='1111111111')+card('Intern - IT Project Manager',requisition='4417316009')+card('Character Artist',requisition='2222222222')+card()
        results=source.extract_cards(html)
        self.assertEqual(len(results),1)
        self.assertEqual(results[0]['url'],'https://careers.nintendo.com/jobs/4415221009/')

    def test_save_once_with_unknown_salary_and_match(self):
        self.assertEqual(source.import_jobs(get=self.get,session_factory=self.factory),(1,1))
        self.assertEqual(source.import_jobs(get=self.get,session_factory=self.factory),(1,0))
        with self.factory() as db:
            rows=list(db.scalars(select(Job)).all())
            self.assertEqual(len(rows),1)
            self.assertIsNone(rows[0].salary_min)
            self.assertIsNone(rows[0].match_score)
            self.assertEqual(rows[0].source,'Nintendo official careers')

    def test_redirect_to_other_requisition_rejected(self):
        def bad(url,**kwargs):
            r=self.get(url,**kwargs)
            if '/jobs/4415221009/' in url:r.url='https://careers.nintendo.com/jobs/99999999/'
            return r
        self.assertEqual(source.import_jobs(get=bad,session_factory=self.factory),(1,0))
        with self.factory() as db:self.assertEqual(len(list(db.scalars(select(Job)).all())),0)

    def test_reject_official_domain_lookalike(self):
        c=source.extract_cards(card())[0]
        c['url']='https://careers.nintendo.com.evil.example/jobs/4415221009/'
        with self.assertRaises(ValueError):source.fetch_description(c,get=self.get)

if __name__=='__main__':unittest.main()
