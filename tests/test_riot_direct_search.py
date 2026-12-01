"""Riot's official-site importer stays source-bound, U.S.-only, and idempotent."""
import unittest
from unittest.mock import Mock
from sqlalchemy import create_engine,select
from sqlalchemy.orm import sessionmaker
from app.models import Base,Job
from app import riot_direct_search as src


def card(title='Manager, Application Engineering',location='Los Angeles, USA',id='8326548'):
    return f'<li class="job-row job-row--body"><a href="/en/j/{id}"><div class="job-row__col job-row__col--primary">{title}</div><div class="job-row__col job-row__col--secondary">Information Technology</div><div class="job-row__col job-row__col--secondary">Riot Operations &amp; Support</div><div class="job-row__col job-row__col--secondary">{location}</div></a></li>'


class RiotDirectTests(unittest.TestCase):
    def setUp(self):
        self.engine=create_engine('sqlite://')
        Base.metadata.create_all(self.engine)
        self.addCleanup(self.engine.dispose)
        self.factory=sessionmaker(bind=self.engine)
        self.detail='<main><h1>Manager, Application Engineering</h1><div class="job-description">'+('Direct enterprise applications and IT delivery. '*18)+'</div></main>'

    def get(self,url,**kwargs):
        response=Mock();response.raise_for_status.return_value=None
        response.url=('https://www.riotgames.com/en/work-with-us/job/8326548/manager-application-engineering-los-angeles-usa' if url.endswith('/en/j/8326548') else url)
        response.text=self.detail if url.endswith('/en/j/8326548') else card()+card('Cloud Infrastructure and Security Engineer','Shanghai, China','8055923')+card('Concept Artist','Los Angeles, USA','9999')
        return response

    def test_us_only_technical_roles_and_exact_source(self):
        records=src.extract_cards(card()+card('Cloud Infrastructure and Security Engineer','Shanghai, China','8055923')+card('Concept Artist','Los Angeles, USA','9999')+card())
        self.assertEqual(len(records),1)
        self.assertEqual(records[0]['url'],'https://www.riotgames.com/en/j/8326548')
        self.assertEqual(records[0]['company'],'Riot Games')

    def test_eligible_us_job_imported_only_once_and_unscored(self):
        self.assertEqual(src.import_jobs(get=self.get,session_factory=self.factory),(1,1))
        self.assertEqual(src.import_jobs(get=self.get,session_factory=self.factory),(1,0))
        with self.factory() as db:
            rows=list(db.scalars(select(Job)).all())
            self.assertEqual(len(rows),1)
            self.assertIsNone(rows[0].match_score)
            self.assertIsNone(rows[0].salary_min)
            self.assertEqual(rows[0].source,'Riot Games official careers')

    def test_mismatched_detail_blocked(self):
        def get(url,**kwargs):
            r=self.get(url,**kwargs)
            if '/en/j/' in url:r.url='https://www.riotgames.com/en/work-with-us/job/9999/other'
            return r
        self.assertEqual(src.import_jobs(get=get,session_factory=self.factory),(1,0))
        with self.factory() as db:self.assertEqual(len(list(db.scalars(select(Job)).all())),0)

    def test_off_domain_url_refused(self):
        c=src.extract_cards(card())[0]
        c['url']='https://www.riotgames.com.evil.example/en/j/8326548'
        with self.assertRaises(ValueError):src.fetch_detail(c,get=self.get)

if __name__=='__main__':unittest.main()
