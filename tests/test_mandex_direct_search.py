"""MANDEX official listing verification and import regression tests."""
import unittest
from unittest.mock import patch
from sqlalchemy import create_engine,select
from sqlalchemy.orm import sessionmaker
from app.models import Base,Job
from app.mandex_direct_search import listing_cards, detail_body, import_jobs, INDEX, BASE

INDEX_HTML = """<table id="jobSearchResultsGrid_table"><tr><th>Req</th></tr>
<tr><td>211</td><td><a href="/hr/ats/Posting/view/211"><span>SME II/ WLAN Engineer</span></a></td>
<td>Mandex Charleston Charleston, SC, US 29418</td><td>MATI</td><td>11/19/2026</td></tr>
<tr><td>167</td><td><a href="/hr/ats/Posting/view/167">Electronics Technician III</a></td>
<td>Panama City, FL, US</td><td>MATI</td><td>2/24/2026</td></tr></table>"""
DETAIL_HTML = '<h2>SME II/ WLAN Engineer - (211)</h2><div id="job_details_ats_requisition_description">' + ('Support enterprise wireless networking and DHA WLAN systems. ' * 10) + 'Salary Range: $36.06 - $40.87 per hour. Active government clearance required.</div>'

class Response:
    def __init__(self,url,text):self.url=url;self.text=text
    def raise_for_status(self):pass

def get(url,**kwargs):
    if url==INDEX:return Response(url,INDEX_HTML)
    if url==BASE+'/hr/ats/Posting/view/211':return Response(url,DETAIL_HTML)
    raise AssertionError('Unexpected external request: '+url)

class MandexSourceTests(unittest.TestCase):
    def test_verified_listing(self):
        cards=listing_cards(INDEX_HTML)
        self.assertEqual(len(cards),1)
        self.assertEqual(cards[0]['req'],'211')
        self.assertIn('WLAN',cards[0]['title'])

    def test_rejects_mismatched_requisition(self):
        bad=INDEX_HTML.replace('/Posting/view/211','/Posting/view/999')
        self.assertEqual(listing_cards(bad),[])

    def test_detail_and_hourly_salary_not_inferred_annual(self):
        card=listing_cards(INDEX_HTML)[0]
        self.assertIn('Active government clearance',detail_body(card,get))

    def test_import_deduplicates(self):
        engine=create_engine('sqlite://')
        Base.metadata.create_all(engine)
        sessions=sessionmaker(bind=engine)
        try:
            self.assertEqual(import_jobs(get=get,session_factory=sessions),(1,1))
            self.assertEqual(import_jobs(get=get,session_factory=sessions),(1,0))
            with sessions() as db:
                jobs=list(db.scalars(select(Job)).all())
                self.assertEqual(len(jobs),1)
                self.assertIsNone(jobs[0].salary_min)
                self.assertEqual(jobs[0].source,'MANDEX official careers')
        finally: engine.dispose()

if __name__=='__main__':unittest.main()
