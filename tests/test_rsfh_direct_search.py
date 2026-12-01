"""Roper St. Francis official Phenom listings: verification and duplicate safety."""
import json
import unittest
from unittest.mock import Mock
from sqlalchemy import create_engine,select
from sqlalchemy.orm import sessionmaker
from app.models import Base,Job
from app import rsfh_direct_search as src


def page(key,job):
    return 'header phApp.ddo = '+json.dumps({key:{'status':200,'data':{'jobs':[job]} if key=='eagerLoadRefineSearch' else {'job':job}}})+'; footer'

CARD={'jobId':'R288601','title':'Information Technology (IT) Project Manager III',
      'location':'Work at Home, Any city in South Carolina, SC 29401, United States of America',
      'category':'Digital & IT','country':'United States of America',
      'description':'<p>'+('Deliver technology programs and enterprise projects. '*12)+'</p>'}

class RSFHDirectTests(unittest.TestCase):
    def setUp(self):
        self.db=create_engine('sqlite://');Base.metadata.create_all(self.db)
        self.addCleanup(self.db.dispose);self.factory=sessionmaker(bind=self.db)

    def get(self,url,**kwargs):
        r=Mock();r.url=url;r.raise_for_status.return_value=None
        r.text=page('jobDetail',CARD) if '/job/' in url else page('eagerLoadRefineSearch',CARD)
        return r

    def test_official_category_only_and_job_identity(self):
        self.assertEqual(len(src.get_cards(page('eagerLoadRefineSearch',CARD))),1)
        self.assertEqual(src.get_cards(page('eagerLoadRefineSearch',{**CARD,'category':'Nursing'})),[])
        self.assertEqual(src.get_cards(page('eagerLoadRefineSearch',{**CARD,'country':'Canada'})),[])
        self.assertEqual(src.get_cards(page('eagerLoadRefineSearch',{**CARD,'title':'Registered Nurse'})),[])

    def test_import_idempotent_and_no_salary_invention(self):
        self.assertEqual(src.import_jobs(get=self.get,session_factory=self.factory),(1,1))
        self.assertEqual(src.import_jobs(get=self.get,session_factory=self.factory),(1,0))
        with self.factory() as db:
            rows=list(db.scalars(select(Job)).all());self.assertEqual(len(rows),1)
            self.assertIsNone(rows[0].salary_min);self.assertIsNone(rows[0].match_score)
            self.assertEqual(rows[0].source,'RSFH official careers')

    def test_mismatched_detail_never_imported(self):
        def changed(url,**kwargs):
            r=self.get(url,**kwargs)
            if '/job/' in url:r.text=page('jobDetail',{**CARD,'jobId':'R000001'})
            return r
        self.assertEqual(src.import_jobs(get=changed,session_factory=self.factory),(1,0))

    def test_offsite_detail_redirect_rejected(self):
        def changed(url,**kwargs):
            r=self.get(url,**kwargs)
            if '/job/' in url:r.url='https://careers.rsfh.com.evil.example/us/en/job/R288601/foo'
            return r
        self.assertEqual(src.import_jobs(get=changed,session_factory=self.factory),(1,0))

if __name__=='__main__':unittest.main()
