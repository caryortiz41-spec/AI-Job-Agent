"""Disney-owned source, explicit U.S. eligibility, exact requisition safety."""
import unittest
from unittest.mock import patch
from sqlalchemy import create_engine,select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from app.models import Base,Job
from app.disney_direct_search import parse_index,fetch_cards,fetch_detail,import_jobs,us_location,INDEX

GOOD='/en/job/lake-buena-vista/senior-systems-engineer/391/102819845808'
FOREIGN='/en/job/bengaluru/technical-support-analyst-i/391/123456789'
OTHER='/en/job/orlando/manager-systems-reliability-engineering/391/77777777'
def listing(path,title,location,req):
    return f'<li><a href="{path}" data-job-id="{req}"><h2>{title}</h2><span class="job-location">{location}</span><span class="job-brand">Disney Experiences</span></a></li>'
def index(extra='',next_page=False):
    return '<ul id="search-results-jobs" data-results-count="3">'+listing(GOOD,'Senior Systems Engineer','Lake Buena Vista, Florida','102819845808')+listing(FOREIGN,'Technical Support Analyst I','Bengaluru, India','123456789')+extra+'</ul>'+('<a href="/en/category/technology-jobs/391/26715/1/2">Next</a>' if next_page else '')
class Response:
    def __init__(self,url,html,status=200):self.url=url;self.text=html;self.status_code=status
    def raise_for_status(self):
        if self.status_code>=400:raise ValueError('error')
class DisneySourceTests(unittest.TestCase):
    def setUp(self):
        self.db=create_engine('sqlite://',poolclass=StaticPool,connect_args={'check_same_thread':False})
        self.addCleanup(self.db.dispose)
        Base.metadata.create_all(self.db)
        self.sessions=sessionmaker(bind=self.db)
    def get(self,url,**kwargs):
        if url==INDEX:return Response(url,index())
        if url=='https://www.disneycareers.com'+GOOD:
            return Response(url,'<h1>Senior Systems Engineer</h1><section class="job-description"><div class="ats-description">'+'Lead enterprise Windows Server and application operations, warehouse systems, networking and operational support. '*5+' Annual base salary: $100,000 - $130,000 per year.</div></section>')
        raise AssertionError('Unexpected Disney request '+url)
    def test_us_but_not_foreign(self):
        self.assertTrue(us_location('Orlando, Florida'))
        self.assertTrue(us_location('New York, New York'))
        self.assertFalse(us_location('Bengaluru, India'))
        self.assertFalse(us_location('Toronto, Canada'))
        self.assertFalse(us_location('Remote'))
    def test_index_only_official_us_relevant_titles(self):
        total,cards=parse_index(index())
        self.assertEqual(total,3)
        self.assertEqual(len(cards),1)
        self.assertEqual(cards[0]['title'],'Senior Systems Engineer')
        self.assertEqual(cards[0]['req'],'102819845808')
    def test_bogus_detail_link_not_accepted(self):
        extra=listing('/en/job/orlando/it-manager/391/77777777','IT Manager','Orlando, Florida','123')
        self.assertEqual(len(parse_index(index(extra))[1]),1)
    def test_verified_details_and_dedup(self):
        self.assertEqual(len(fetch_detail(parse_index(index())[1][0],self.get)),len(fetch_detail(parse_index(index())[1][0],self.get)))
        self.assertEqual(import_jobs(get=self.get,session_factory=self.sessions),(1,1))
        self.assertEqual(import_jobs(get=self.get,session_factory=self.sessions),(1,0))
        with self.sessions() as db:
            job=db.scalars(select(Job)).one()
            self.assertEqual(job.company,'The Walt Disney Company')
            self.assertEqual((job.salary_min,job.salary_max),(100000,130000))
            self.assertIsNone(job.match_score)
    def test_offsite_redirect_rejected(self):
        def unsafe(url,**kwargs):return Response('https://external.test/jobs/1',index())
        with self.assertRaises(ValueError):fetch_cards(unsafe)
    def test_detail_title_mismatch_rejected(self):
        def mismatch(url,**kwargs):
            if url==INDEX:return Response(url,index())
            return Response(url,'<h1>Different job</h1><section class="job-description"><div class="ats-description">'+'Valid text '*35+'</div></section>')
        self.assertEqual(import_jobs(get=mismatch,session_factory=self.sessions),(1,0))
    def test_daily_task_is_registered(self):
        from daily_job_agent import TASKS
        self.assertIn('app.disney_direct_search',[m for _,m,_ in TASKS])
if __name__=='__main__':unittest.main()
