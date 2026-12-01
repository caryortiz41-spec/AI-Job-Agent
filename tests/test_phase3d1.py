"""Phase 3D.1 uses temporary databases/documents and never calls employers."""
import json,unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from urllib.parse import parse_qs,urlsplit
from sqlalchemy import text,event
from bs4 import BeautifulSoup
from app import manual_applications as manual,application_lifecycle as lifecycle,job_pagination as paging
from app import controlled_submission,main
from app.models import Job
from tests import test_job_queues_phase3c as queue_tests

class Fixture(unittest.TestCase):
    setUp=queue_tests.JobQueueTests.setUp
    context=queue_tests.JobQueueTests.context
    ids=queue_tests.JobQueueTests.ids
    snapshot=queue_tests.JobQueueTests.snapshot

class PaginationTests(Fixture):
    # Reuse real isolated dashboard fixture, including applied, prepared and uncertain records.
    def test_options_default_and_filter_preservation(self):
        self.assertEqual(self.context().context['page_size'],100)
        for option in paging.OPTIONS:
            response=self.context(queue='all',page_size=str(option),sort='match')
            c=response.context
            self.assertEqual(c['page_size_choice'],str(option))
            self.assertEqual(c['filtered'],9)
            self.assertEqual(len(c['jobs']),9)
            soup=BeautifulSoup(response.body,'html.parser')
            self.assertEqual(len(soup.select('#jobs-page-size option')),9)
            for tab in c['queue_tabs']:
                self.assertEqual(parse_qs(urlsplit(tab['url']).query)['page_size'],[str(option)])
        c=self.context(queue='all',q='Manager 1',page_size='25',sort='salary',page=99).context
        self.assertEqual(c['page'],1);self.assertEqual(c['range_end'],1)

    def test_saved_preference_survives_threshold_changes(self):
        path=Path(self.tmp.name)/'settings.json'
        for revision,option in enumerate(paging.OPTIONS):
            value=lifecycle.save_settings(21,revision,path,jobs_per_page=option)
            self.assertEqual(lifecycle.settings(path)['jobs_per_page'],option)
        value=lifecycle.save_settings(30,value['revision'],path)
        self.assertEqual(value['jobs_per_page'],'all')
        with patch.object(lifecycle,'SETTINGS',path):
            self.assertEqual(self.context(queue='all').context['page_size_choice'],'all')
        url=paging.return_url('/jobs?queue=applied&q=Engineer&page=8&sort=match&page_size=10','all')
        params=parse_qs(urlsplit(url).query)
        self.assertEqual(params['page'],['1']);self.assertEqual(params['q'],['Engineer'])
        self.assertTrue(paging.return_url('https://evil.invalid/path',100).startswith('/jobs?'))
        with self.assertRaises(ValueError):lifecycle.save_settings(21,0,path,jobs_per_page=10)
        for option in ('0','501','abc','11'):
            with self.assertRaises(ValueError):paging.choice(option,preference=True)

    def test_all_large_result_bounded_sql_and_read_only(self):
        with self.sessions() as db:
            db.add_all([Job(id=id,title='Large Fixture',status='New',url=f'https://example.invalid/{id}',description='x'*10000) for id in range(10,1015)]);db.commit()
        for option in paging.OPTIONS[:-1]:
            c=self.context(queue='all',page_size=str(option),page=2,sort='match').context
            self.assertEqual(len(c['jobs']),option);self.assertEqual(c['range_start'],option+1)
            self.assertEqual(c['range_end'],option*2)
        before=self.snapshot();queries=[]
        def capture(conn,cursor,statement,parameters,context,many):queries.append(statement)
        event.listen(self.engine,'before_cursor_execute',capture)
        try:
            c=self.context(queue='all',page_size='all').context
            self.assertTrue(c['page_size_capped']);self.assertEqual(len(c['jobs']),1000)
            self.assertEqual(c['filtered'],1014);self.assertEqual(c['total_pages'],2)
            self.assertEqual(len(self.context(queue='all',page_size='all',page=2).context['jobs']),14)
            self.assertTrue(any('LIMIT' in sql and 'OFFSET' in sql and 'json_each' in sql for sql in queries))
        finally:event.remove(self.engine,'before_cursor_execute',capture)
        self.assertEqual(before,self.snapshot())

class ConfirmationTests(Fixture):
    def setUp(self):
        super().setUp()
        with self.engine.begin() as db:
            db.exec_driver_sql('ALTER TABLE pilot_packages ADD COLUMN package_json TEXT')
            db.exec_driver_sql('ALTER TABLE pilot_packages ADD COLUMN version TEXT')
            db.exec_driver_sql('ALTER TABLE pilot_events ADD COLUMN occurred_at TEXT')
            db.exec_driver_sql('ALTER TABLE pilot_events ADD COLUMN evidence_json TEXT')
            db.exec_driver_sql("UPDATE pilot_packages SET package_json='{}',version='fixture'")
            db.exec_driver_sql("UPDATE pilot_events SET evidence_json='{}',occurred_at='2026-01-01'")
    def review(self,id=1):
        with self.sessions() as db:return manual.detail(db,id)
    def confirm(self,id=1,day='2026-10-01',**kwargs):
        r=self.review(id)
        return manual.confirm(id,day,kwargs.get('confirmation','completed'),kwargs.get('review_digest',r['review_digest']),r['attempt_id'],self.engine)
    def test_started_is_not_applied_or_submission_evidence(self):
        before=self.snapshot()['jobs']
        with patch('requests.get') as get,patch('requests.post') as post:
            manual.start(1,self.engine);get.assert_not_called();post.assert_not_called()
        self.assertEqual(before,self.snapshot()['jobs'])
        self.assertIn(1,self.ids());self.assertNotIn(1,self.ids(queue='applied'))
        self.assertTrue(self.review()['started'])
        with self.engine.connect() as db:
            from app.cumulative_attorney_report import collect_source_evidence
            events=collect_source_evidence(db)
        mine=[e for e in events if e['source_table']==manual.EVENTS]
        self.assertEqual([e['event_type'] for e in mine],['application_started'])
    def test_confirmation_date_timestamp_queues_duplicates_and_audit(self):
        before=self.snapshot()['jobs'];result=self.confirm()
        self.assertEqual(result['submitted_on'],'2026-10-01');self.assertNotEqual(result['recorded_at'][:10],'2026-10-01')
        self.assertTrue(self.confirm()['duplicate'])
        self.assertIn(1,self.ids(queue='applied'));self.assertNotIn(1,self.ids());self.assertNotIn(1,self.ids(queue='ready'))
        with self.engine.connect() as db:
            self.assertEqual(db.exec_driver_sql('SELECT count(*) FROM manual_application_events').scalar(),1)
            event_row=db.exec_driver_sql('SELECT evidence_json FROM manual_application_events').scalar()
            self.assertEqual(json.loads(event_row)['verification'],'manually_confirmed_not_employer_verified')
            from app.cumulative_attorney_report import collect_source_evidence
            events=collect_source_evidence(db)
            submitted=[e for e in events if e['event_type']=='application_submitted' and e.get('job_id')==1]
            self.assertEqual(len({e['evidence_key'] for e in submitted}),1)
            self.assertEqual(lifecycle.for_jobs(db)[1]['state'],'inactive')
        after=self.snapshot()['jobs'];self.assertEqual(before[1:],after[1:])
        with self.engine.begin() as db:
            with self.assertRaises(Exception):db.exec_driver_sql('DELETE FROM manual_application_events')
    def test_deliberate_confirmation_invalid_dates_stale_review_and_pilot_blockers(self):
        before=self.snapshot()
        for kwargs in ({'confirmation':''},{'day':'2999-01-01'},{'day':'2026-02-30'},{'review_digest':'changed'}):
            with self.assertRaises(ValueError):self.confirm(**kwargs)
        self.assertEqual(before['jobs'],self.snapshot()['jobs'])
        with self.assertRaises(ValueError):self.confirm(id=5)
        with self.assertRaises(ValueError):self.confirm(id=4)
        with self.engine.begin() as db:db.exec_driver_sql("INSERT INTO browser_applications VALUES(20,1,'Submission Uncertain')")
        with self.assertRaisesRegex(ValueError,'reconciliation'):self.confirm()
        self.assertIsNone(controlled_submission.LIVE_RELEASE_AUTHORIZATION)
        with self.assertRaises(Exception):main.mark_job_applied(1)
    def test_alias_cannot_duplicate_and_missing_dates_not_invented(self):
        self.confirm()
        with self.sessions() as db:db.add(Job(id=10,title='Alias',status='New',url='https://example.invalid/job/1?utm_source=new'));db.commit()
        self.assertTrue(self.confirm(id=10)['duplicate']);self.assertNotIn(10,self.ids())
        with self.sessions() as db:db.get(Job,2).applied_date=None;db.commit()
        with patch.object(main,'backup_database',return_value='fixture'):
            main.update_job(2,'Applied','notes','','')
        with self.sessions() as db:self.assertIsNone(db.get(Job,2).applied_date)
    def test_archived_resume_cover_versions_survive_source_changes(self):
        root=Path(self.tmp.name);docs=root/'resumes';docs.mkdir()
        letters=root/'data/cover_letters';letters.mkdir(parents=True)
        resume=docs/'resume.pdf';cover=letters/'letter.pdf';resume.write_bytes(b'resume version one');cover.write_bytes(b'letter version one')
        with self.engine.begin() as db:
            db.exec_driver_sql('CREATE TABLE resume_history(id INTEGER PRIMARY KEY,job_id INTEGER,status TEXT,pdf_path TEXT)')
            db.exec_driver_sql('CREATE TABLE cover_letter_records(id INTEGER PRIMARY KEY,job_id INTEGER,status TEXT,pdf_path TEXT,resume_record_id INTEGER)')
            db.execute(text("INSERT INTO resume_history VALUES(1,1,'completed',:p)"),{'p':str(resume)})
            db.execute(text("INSERT INTO cover_letter_records VALUES(1,1,'ready',:p,1)"),{'p':str(cover)})
        with patch.object(manual,'ROOT',root):
            manual.start(1,self.engine);review=self.review()
            resume.write_bytes(b'later version');cover.unlink()
            self.confirm()
            package=self.review()['package'];self.assertEqual(len(package['documents']),2)
            self.assertEqual(Path(package['documents'][0]['archive_path']).read_bytes(),b'resume version one')
            self.assertEqual(Path(package['documents'][1]['archive_path']).read_bytes(),b'letter version one')
    def test_weekly_reporting_deduplicates_and_labels_manual_confirmation(self):
        from app.weekly_reports import build_report
        from datetime import datetime,timezone
        self.confirm()
        with self.engine.connect() as db:snapshot=lifecycle.read_snapshot(db)
        snapshot.update(preparation=[],resumes=[])
        report=build_report(snapshot,'2026-09-28','2026-10-04',datetime(2026,10,29,tzinfo=timezone.utc))
        rows=[r for r in report['applications'] if r['job_id']==1]
        self.assertEqual(len(rows),1);self.assertEqual(rows[0]['date'],'2026-10-01')
        self.assertIn('not employer-verified',rows[0]['method'])
        self.assertTrue(any(e['entry_timestamp'] for e in rows[0]['evidence'] if e['source_id'].startswith('manual-confirmation:')))
    def test_database_failure_rolls_back_job_and_confirmation_together(self):
        manual.migrate(self.engine)
        with self.engine.begin() as db:
            db.exec_driver_sql("CREATE TRIGGER fixture_reject_job_update BEFORE UPDATE ON jobs WHEN NEW.id=1 BEGIN SELECT RAISE(ABORT,'fixture write failure'); END")
        before=self.snapshot()
        with self.assertRaises(Exception):self.confirm()
        self.assertEqual(before,self.snapshot())
    def test_page_size_setting_route_preserves_filters_and_resets_page(self):
        from app.ui_routes import save_jobs_per_page
        with patch.object(lifecycle,'SETTINGS',Path(self.tmp.name)/'settings.json'):
            response=save_jobs_per_page('200',0,'/jobs?queue=ready&q=Manager&sort=match&page=5')
            params=parse_qs(urlsplit(response.headers['location']).query)
            self.assertEqual(params['page'],['1']);self.assertEqual(params['page_size'],['200'])
            self.assertEqual(params['queue'],['ready']);self.assertEqual(params['sort'],['match'])
            self.assertEqual(self.context().context['page_size'],200)

    def test_cumulative_workbook_start_confirm_and_idempotent_ledger(self):
        from app import cumulative_attorney_report as attorney
        import zipfile
        attorney.migrate_v2(self.engine,lambda:None)
        manual.start(1,self.engine)
        attorney.sync_ledger(self.engine)
        prior=attorney.ledger_rows(self.engine)
        self.confirm()
        attorney.sync_ledger(self.engine)
        rows=attorney.ledger_rows(self.engine)
        self.assertEqual(prior,rows[:len(prior)])
        self.assertEqual(attorney.sync_ledger(self.engine),0)
        sheets=dict(attorney.workbook_sheets(rows))
        mine=[row for row in sheets['Applications Submitted'][1:] if row[0]=='job:1']
        self.assertEqual(len(mine),1);self.assertIn('manually_confirmed_not_employer_verified',str(mine))
        path=Path(self.tmp.name)/'master.xlsx'
        attorney.write_workbook(list(sheets.items()),path)
        with zipfile.ZipFile(path) as workbook:
            self.assertIsNone(workbook.testzip())
            self.assertIn('Applications Submitted',workbook.read('xl/workbook.xml').decode())

    def test_post_controls_csrf_and_local_redirect_only(self):
        from app.manual_application_routes import start_application,confirm_application
        from starlette.requests import Request
        request=Request({'type':'http','method':'POST','path':'/jobs/1/start-application','headers':[(b'cookie',b'manual_application_csrf=fixture')],'query_string':b''})
        with patch('app.manual_application_routes.target_engine',return_value=self.engine):
            response=start_application(request,1,'fixture')
            self.assertEqual(response.status_code,303);self.assertEqual(response.headers['location'],'https://example.invalid/job/1')
            r=self.review()
            response=confirm_application(request,1,'2026-10-01','completed',r['review_digest'],r['attempt_id'],'fixture')
            self.assertEqual(response.headers['location'],'/jobs/1?tracking_saved=1#application-tracking')
            with self.assertRaises(Exception):start_application(request,1,'bad')

class HttpTests(Fixture):
    def setUp(self):
        super().setUp()
        from fastapi.testclient import TestClient
        self.client=TestClient(main.app)
        self.addCleanup(self.client.close)
        p=patch.object(lifecycle,'SETTINGS',Path(self.tmp.name)/'settings.json');p.start();self.addCleanup(p.stop)
    def test_preferences_gets_and_manual_confirmation_http(self):
        for queue in ('active','applied','ready','dismissed','all'):
            response=self.client.get('/jobs',params={'queue':queue,'page_size':'25'})
            self.assertEqual(response.status_code,200)
        response=self.client.post('/settings/jobs-per-page',data={'page_size':'50','revision':'0','return_to':'/jobs?queue=all&page=9'},follow_redirects=False)
        self.assertEqual(response.status_code,303)
        self.assertEqual(parse_qs(urlsplit(response.headers['location']).query)['page'],['1'])
        self.assertEqual(self.client.get('/jobs').context['page_size'],50)
        detail=self.client.get('/jobs/1');self.assertEqual(detail.status_code,200)
        soup=BeautifulSoup(detail.text,'html.parser')
        token=soup.select_one('input[name=csrf_token]')['value']
        response=self.client.post('/jobs/1/start-application',data={'csrf_token':token},follow_redirects=False)
        self.assertEqual(response.status_code,303)
        detail=self.client.get('/jobs/1');self.assertIn('Application Started',detail.text)
        soup=BeautifulSoup(detail.text,'html.parser')
        form=soup.select_one('form[action="/jobs/1/confirm-submission"]')
        data={i['name']:i.get('value','') for i in form.select('input[name]')}
        data.update(submission_date='2026-10-01',confirmation='completed')
        response=self.client.post('/jobs/1/confirm-submission',data=data,follow_redirects=False)
        self.assertEqual(response.status_code,303)
        self.assertNotIn(1,{j.id for j in self.client.get('/jobs').context['jobs']})
        self.assertIn(1,{j.id for j in self.client.get('/jobs?queue=applied').context['jobs']})

if __name__=='__main__':unittest.main()
