"""Read-only queue, rendering and rediscovery regression tests; no HTTP or employer calls."""
import json,unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch,Mock
from urllib.parse import urlsplit,parse_qs
from bs4 import BeautifulSoup
from sqlalchemy import create_engine,text,select
from sqlalchemy.orm import sessionmaker
from starlette.requests import Request
from app.models import Base,Job
from app import main,job_queues,job_dismissal,job_search,controlled_submission

class JobQueueTests(unittest.TestCase):
    def setUp(self):
        self.tmp=TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.engine=create_engine('sqlite:///'+self.tmp.name+'/queues.db');self.addCleanup(self.engine.dispose)
        self.sessions=sessionmaker(bind=self.engine);Job.__table__.create(self.engine)
        with self.engine.begin() as db:
            db.exec_driver_sql('CREATE TABLE application_history(id INTEGER PRIMARY KEY,job_id INTEGER,application_url TEXT,status TEXT)')
            db.exec_driver_sql('CREATE TABLE browser_applications(id INTEGER PRIMARY KEY,job_id INTEGER,state TEXT)')
            db.exec_driver_sql('CREATE TABLE application_queue(id INTEGER PRIMARY KEY,job_id INTEGER,state TEXT)')
            db.exec_driver_sql('CREATE TABLE pilot_packages(id INTEGER PRIMARY KEY,job_id INTEGER,posting_key TEXT)')
            db.exec_driver_sql('CREATE TABLE pilot_events(id INTEGER PRIMARY KEY,package_id INTEGER,state TEXT)')
            db.exec_driver_sql("INSERT INTO browser_applications VALUES(1,3,'Awaiting Final Approval'),(2,4,'Awaiting Final Approval'),(3,5,'Awaiting Final Approval'),(4,6,'Awaiting User Information')")
            db.exec_driver_sql("INSERT INTO pilot_packages VALUES(1,4,'https://example.invalid/job/4'),(2,5,'https://example.invalid/job/5'),(3,7,'https://example.invalid/job/7')")
            db.exec_driver_sql("INSERT INTO pilot_events VALUES(1,1,'SUBMITTED_VERIFIED'),(2,2,'UNKNOWN_OUTCOME'),(3,3,'READY_FOR_REVIEW')")
        with self.sessions() as db:
            for id in range(1,10):
                db.add(Job(id=id,title=f'Queue Manager {id}',company='Fixture Employer',location='Remote USA',status='Applied' if id==2 else 'New',dismissed_at='2026-01-01' if id==8 else None,url=f'https://example.invalid/job/{id}',match_score=90,salary_max=100000))
            db.commit()
        for target,name,value in [(main,'SessionLocal',self.sessions),(main,'dashboard_overview',lambda db:dict(jobs_found=9,prepared=0,covers=0,attention_count=0,attention=[],recent=[])),(main.supervised_queue,'rows',lambda *a,**k:[]),(main.activity_reports,'report_history',lambda *a:[]),(main.application_automation,'rows',lambda *a:[]),(main.daily_email_reports,'history',lambda *a:[]),(main.daily_email_delivery,'dashboard_status',lambda *a:{}),(main.activity_reports,'master_workbook_path',lambda:None),(main,'get_preliminary_matches',lambda *a:[]),(main,'inspect_eligible_jobs',lambda:[])]:
            p=patch.object(target,name,value);p.start();self.addCleanup(p.stop)
    def context(self,**kwargs):
        request=Request({'type':'http','method':'GET','scheme':'http','path':'/jobs','query_string':b'','headers':[(b'host',b'localhost')],'server':('localhost',80)})
        return main.dashboard(request,**kwargs)
    def ids(self,**kwargs):return {j.id for j in self.context(**kwargs).context['jobs']}
    def snapshot(self):
        with self.engine.connect() as db:
            return {name:db.exec_driver_sql('SELECT * FROM "'+name+'"').fetchall() for (name,) in db.exec_driver_sql("SELECT name FROM sqlite_master WHERE type='table'")}
    def test_default_active_excludes_applied_dismissed_verified_and_uncertain(self):
        self.assertEqual(self.ids(),{1,3,6,7,9})
        with self.sessions() as db:db.get(Job,1).status='Applied';db.commit()
        self.assertNotIn(1,self.ids());self.assertIn(1,self.ids(queue='applied'))
    def test_applied_dismissed_and_all_views_preserve_details(self):
        self.assertEqual(self.ids(queue='applied'),{2,4});self.assertEqual(self.ids(queue='dismissed'),{8});self.assertEqual(self.ids(queue='all'),set(range(1,10)))
        self.assertEqual(self.ids(scope='all'),set(range(1,10)))
        for view in job_queues.QUEUES:
            response=self.context(queue=view);soup=BeautifulSoup(response.body,'html.parser')
            self.assertEqual(len(soup.select('.dashboard-banner')),1);self.assertIsNotNone(soup.select_one('#settings-toggle'))
            self.assertEqual(len(soup.select('nav[aria-label="Job queues"] a')),5)
            for row in response.context['jobs']:self.assertIsNotNone(soup.select_one(f'a[href="/jobs/{row.id}"]'))
    def test_ready_means_local_preparation_not_submission(self):
        self.assertEqual(self.ids(queue='ready'),{3,7})
        context=self.context(queue='ready').context
        self.assertIn('Prepared locally; not submission evidence',context['evidence_labels'][3]);self.assertNotIn(3,self.ids(queue='applied'))
        labels=self.context(queue='all').context['evidence_labels']
        self.assertIn('Manually reported application',labels[2]);self.assertIn('Employer-verified submission (SUBMITTED_VERIFIED)',labels[4]);self.assertFalse(any('Employer-verified' in v for v in labels[3]))
    def test_newer_form_blocker_removes_ready_without_rewriting_evidence(self):
        with self.engine.begin() as db:db.exec_driver_sql("INSERT INTO browser_applications VALUES(5,3,'Awaiting User Information')")
        self.assertEqual(self.ids(queue='ready'),{7})
    def test_counts_pagination_and_filtered_links(self):
        response=self.context(queue='active',page_size=2,sort='match');c=response.context
        self.assertEqual(c['active_total'],5);self.assertEqual(c['filtered'],5);self.assertEqual(c['queue_counts']['applied'],2);self.assertEqual(c['dismissed_count'],1)
        self.assertEqual(len(c['jobs']),2);self.assertEqual(c['total_pages'],3)
        all_ids=set()
        for page in range(1,4):all_ids.update(self.ids(queue='active',page_size=2,page=page))
        self.assertEqual(all_ids,self.ids())
        next_link=parse_qs(urlsplit(c['next_page_url']).query);self.assertEqual(next_link['queue'],['active']);self.assertEqual(next_link['page'],['2']);self.assertEqual(next_link['sort'],['match'])
        c=self.context(queue='all',q='Manager 2',page=99,page_size=1).context
        self.assertEqual(c['filtered'],1);self.assertEqual(c['page'],1);self.assertEqual(c['range_start'],1);self.assertEqual(c['range_end'],1)
        self.assertEqual({j.id for j in c['jobs']},{2})
    def test_queue_gets_preserve_every_record_and_submission_classification(self):
        before=self.snapshot()
        for view in job_queues.QUEUES:self.context(queue=view)
        self.assertEqual(before,self.snapshot())
        from app.cumulative_attorney_report import collect_source_evidence
        # Minimal source schema sufficient for the real reporting collector.
        with self.engine.begin() as db:
            db.exec_driver_sql('ALTER TABLE pilot_packages ADD COLUMN package_json TEXT')
            db.exec_driver_sql('ALTER TABLE pilot_packages ADD COLUMN version TEXT')
            db.exec_driver_sql('ALTER TABLE pilot_events ADD COLUMN occurred_at TEXT')
            db.exec_driver_sql('ALTER TABLE pilot_events ADD COLUMN evidence_json TEXT')
            db.exec_driver_sql("UPDATE pilot_packages SET package_json='{}',version='fixture'")
            db.exec_driver_sql("UPDATE pilot_events SET evidence_json='{}',occurred_at='2026-01-01'")
            # Other source tables have deliberately minimal columns; collector reads dict keys.
        with self.engine.connect() as db:events=collect_source_evidence(db)
        pilot=[e for e in events if e['source_table']=='pilot_events']
        self.assertEqual(sum(e['event_type']=='application_submitted' for e in pilot),1)
        self.assertFalse(any(e['event_type']=='application_submitted' and e['source_record_id']=='3' for e in pilot))
    def test_live_lock_still_rejects_submission(self):
        self.assertIsNone(controlled_submission.LIVE_RELEASE_AUTHORIZATION)
        with self.assertRaisesRegex(ValueError,'locked'):controlled_submission.execute(999,'fixture','fixture',self.engine)
    def test_history_and_tracking_url_aliases_cannot_reappear_active(self):
        with self.engine.begin() as db:
            db.exec_driver_sql("INSERT INTO application_history VALUES(1,1,'https://example.invalid/job/1','submitted')")
        with self.sessions() as db:db.add(Job(id=10,title='Alias',status='New',url='https://example.invalid/job/1?utm_source=feed'));db.commit()
        self.assertNotIn(1,self.ids());self.assertNotIn(10,self.ids());self.assertEqual(self.ids(queue='applied'),{1,2,4,10})
    def test_rediscovery_does_not_reactivate_or_duplicate_tracked_jobs(self):
        before=self.snapshot()
        listings=[{'title':f'IT Manager {id}','company_name':'Fixture Employer','candidate_required_location':'USA','url':f'https://example.invalid/job/{id}?utm_source=new','salary':'$100,000 - $110,000','description':'Fixture'} for id in (2,8)]
        response=Mock();response.json.return_value={'jobs':listings}
        with patch.object(job_search,'SessionLocal',self.sessions),patch.object(job_search.requests,'get',return_value=response),patch.object(job_search,'load_rules',return_value={'minimum_annual_salary':65000}):
            self.assertEqual(job_search.import_jobs(),(2,0))
        self.assertEqual(before,self.snapshot())
    def test_cross_provider_rediscovery_keeps_applied_job_and_distinct_requisitions(self):
        from types import SimpleNamespace
        with self.sessions() as db:
            candidate=SimpleNamespace(title='Queue Manager 2',company='Fixture Employer',location='Remote USA',url='https://another.invalid/job/2')
            self.assertEqual(job_dismissal.matching_imported_job(db,candidate).id,2)
            candidate.url='https://example.invalid/job/new-requisition'
            self.assertIsNone(job_dismissal.matching_imported_job(db,candidate))
