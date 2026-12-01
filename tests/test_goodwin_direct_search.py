"""Goodwin official first-page technology postings, tested without network or applications."""
import unittest
from unittest.mock import Mock
from sqlalchemy import create_engine,select
from sqlalchemy.orm import sessionmaker
from app.models import Base,Job
from app import goodwin_direct_search as search


def card(title='IT Infrastructure Manager',category='Information Technology',location='Charleston, South Carolina',key='a0wr70000012345678'):
    return f'<div class="homepage_jobs_main"><h3 class="pp-content-grid-post-title"><a href="https://www.goodwinrecruiting.com/job/{key}-it-infrastructure-manager-charleston">{title}</a></h3><div class="homepage_jobs_location_information">{location}</div><div class="homepage_jobs_industry_information">{category}</div></div>'

class GoodwinSearchTests(unittest.TestCase):
    def setUp(self):
        self.engine=create_engine('sqlite://');Base.metadata.create_all(self.engine)
        self.addCleanup(self.engine.dispose)
        self.factory=sessionmaker(bind=self.engine)
        self.detail='<h1>IT Infrastructure Manager</h1><div class="job_detail_post_content">'+('Maintain servers and enterprise IT infrastructure. '*15)+'</div>'

    def get(self,url,**kwargs):
        r=Mock();r.url=url;r.raise_for_status.return_value=None
        r.text=self.detail if '/job/' in url else card()+card('Business Development Manager - IT Staffing','Sales',key='a0wr70000012345679')+card('Restaurant General Manager','Hospitality Operations',key='a0wr70000012345670')
        return r

    def test_only_technical_categorized_jobs_not_it_staffing_sales(self):
        cards=search.extract_cards(card()+card('Business Development Manager - IT Staffing','Sales',key='a0wr70000012345679')+card('Restaurant General Manager','Hospitality Operations',key='a0wr70000012345670')+card())
        self.assertEqual(len(cards),1)
        self.assertEqual(cards[0]['company'],'Goodwin Recruiting (client undisclosed)')
        self.assertEqual(cards[0]['category'],'Information Technology')

    def test_first_page_can_have_zero_relevant_jobs(self):
        self.assertEqual(search.extract_cards(card('Restaurant General Manager','Hospitality Operations')),[])

    def test_idempotent_import_and_no_fabricated_salary(self):
        self.assertEqual(search.import_jobs(get=self.get,session_factory=self.factory,max_pages=1),(1,1))
        self.assertEqual(search.import_jobs(get=self.get,session_factory=self.factory,max_pages=1),(1,0))
        with self.factory() as db:
            jobs=list(db.scalars(select(Job)).all())
            self.assertEqual(len(jobs),1)
            self.assertIsNone(jobs[0].salary_min)
            self.assertIsNone(jobs[0].match_score)

    def test_manufacturing_systems_administrator_is_eligible(self):
        self.assertTrue(search.eligible('Systems Administrator','Manufacturing'))
        self.assertFalse(search.eligible('Business Development Manager - IT Staffing','Sales'))
        self.assertFalse(search.eligible('Restaurant General Manager','Hospitality Operations'))

    def test_pagination_uses_verified_page_numbers_and_deduplicates(self):
        page_one=card('IT Infrastructure Manager','Information Technology',key='a0wr70000012345678')
        page_two=card('Systems Administrator','Manufacturing',key='a0wr70000012345679')
        def get(url,**kwargs):
            r=Mock();r.url=url;r.raise_for_status.return_value=None
            if '/job/' in url:
                r.text=self.detail.replace('IT Infrastructure Manager','Systems Administrator') if '45679' in url else self.detail
            elif '_paged=2' in url:
                r.text='<div class="pp-content-post-grid" data-paged="2">'+page_one+page_two+'</div>'
            else:
                r.text='<div class="pp-content-post-grid" data-paged="1">'+page_one+'</div>'
            return r
        self.assertEqual(search.import_jobs(get=get,session_factory=self.factory,max_pages=2),(2,2))
        self.assertEqual(search.import_jobs(get=get,session_factory=self.factory,max_pages=2),(2,0))
        with self.factory() as db:self.assertEqual(len(list(db.scalars(select(Job)).all())),2)

    def test_rejects_fake_second_page_without_pagination_confirmation(self):
        def get(url,**kwargs):
            r=self.get(url,**kwargs)
            r.text='<div class="pp-content-post-grid" data-paged="1">'+card()+'</div>'
            return r
        with self.assertRaises(ValueError):search.fetch_cards(get,page=2)

    def test_page_limit_expanded_but_remains_bounded(self):
        self.assertEqual(search.MAX_PAGES,40)
        with self.assertRaises(ValueError):search.fetch_cards(get=self.get,page=41)
        with self.assertRaises(ValueError):search.import_jobs(get=self.get,session_factory=self.factory,max_pages=41)

    def test_redirected_job_detail_rejected(self):
        def bad(url,**kwargs):
            r=self.get(url,**kwargs)
            if '/job/' in url:r.url='https://www.goodwinrecruiting.com/job/some-other-job'
            return r
        self.assertEqual(search.import_jobs(get=bad,session_factory=self.factory,max_pages=1),(1,0))
        with self.factory() as db:self.assertEqual(len(list(db.scalars(select(Job)).all())),0)

if __name__=='__main__':unittest.main()
