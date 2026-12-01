"""PlayStation official posting source and safety regression tests."""
import unittest
from unittest.mock import Mock
from sqlalchemy import create_engine,select
from sqlalchemy.orm import sessionmaker
from app.models import Base,Job
from app import playstation_direct_search as src


def card(title='Data Center Strategy Specialist',loc='United States, Austin, TX',href='/data-center-strategy-specialist/job/6237981004'):
    return f'<li class="results-list__item"><h3><a class="results-list__item-title--link" href="{href}">{title}</a></h3><span class="results-list__item-street--label">{loc}</span></li>'


class PlayStationSearchTests(unittest.TestCase):
    def setUp(self):
        self.engine=create_engine('sqlite://');Base.metadata.create_all(self.engine)
        self.addCleanup(self.engine.dispose)
        self.factory=sessionmaker(bind=self.engine)
        self.html='<main><h1>Data Center Strategy Specialist</h1><div class="job-description">'+('Manage datacenter networks and infrastructure. '*18)+'</div></main>'

    def get(self,url,**kwargs):
        r=Mock();r.raise_for_status.return_value=None;r.url=url
        r.text=self.html if '/job/' in url else card()+card('Data Center Strategy Specialist','Japan, Tokyo','/data-center-strategy-specialist/job/12345')+card('Character Artist','USA-Remote Based','/character-artist/job/567890')
        return r

    def test_us_technical_only_and_untrusted_urls_rejected(self):
        html=card()+card('Data Center Strategy Specialist','Japan, Tokyo','/data-center-strategy-specialist/job/12345')+card('Character Artist','USA-Remote Based','/character-artist/job/567890')+card(href='https://careers.playstation.com.evil.example/xx/job/2222')
        items=src.extract_cards(html)
        self.assertEqual(len(items),1)
        self.assertEqual(items[0]['location'],'United States, Austin, TX')

    def test_verified_posting_imported_idempotently_unscored(self):
        self.assertEqual(src.import_jobs(get=self.get,session_factory=self.factory),(1,1))
        self.assertEqual(src.import_jobs(get=self.get,session_factory=self.factory),(1,0))
        with self.factory() as db:
            rows=list(db.scalars(select(Job)).all())
            self.assertEqual(len(rows),1)
            self.assertEqual(rows[0].source,'PlayStation official careers')
            self.assertIsNone(rows[0].salary_min)
            self.assertIsNone(rows[0].match_score)

    def test_redirect_to_wrong_requisition_rejected(self):
        def bad(url,**kwargs):
            r=self.get(url,**kwargs)
            if '/job/' in url:r.url='https://careers.playstation.com/not-that-role/job/99999'
            return r
        self.assertEqual(src.import_jobs(get=bad,session_factory=self.factory),(1,0))
        with self.factory() as db:self.assertEqual(len(list(db.scalars(select(Job)).all())),0)

    def test_foreign_job_location_is_not_us_eligible(self):
        for loc in ('Japan, Tokyo','London, United Kingdom','Canada, Toronto'):
            self.assertFalse(src.is_eligible_us_location(loc))
        self.assertTrue(src.is_eligible_us_location('USA-Remote Based'))

if __name__=='__main__':unittest.main()
