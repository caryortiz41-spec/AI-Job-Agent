"""Weekly reports never infer submissions from discovery, preparation or status dates."""
from datetime import date,datetime,timedelta,timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import json,unittest,zipfile
from xml.etree import ElementTree as ET
from sqlalchemy import create_engine,text,inspect
from fastapi.testclient import TestClient
from pypdf import PdfReader
from app import weekly_reports as r,main,cumulative_attorney_report as cumulative
from app.report_exports import write_xlsx,write_pdf,HEADERS

STAMP=datetime(2026,10,28,22,tzinfo=timezone.utc)
def job(**changes):
    return dict(id=1,company='Example Employer',title='IT Manager',location='Charleston',url='https://example.test/jobs/123',source='Employer board',status='New',created_at='2026-10-20 09:00:00',applied_date=None,follow_up_date=None,application_notes=None,**changes) if not changes else dict(job(),**changes)
def revision(**changes):
    return dict(dict(id=1,activity_id=1,revision=1,activity_type='application',event_date='2026-10-20',entered_at='2026-10-28T22:00:00+00:00',job_id=1,company='Example Employer',position='IT Manager',location='Charleston',posting_url='',method='Employer portal',source='Personal submission confirmation',detail='',notes='',application_reference='',is_planned=0,voided=0,correction_reason=''),**changes)
def report(**snapshot):return r.build_report(snapshot,'2026-10-19','2026-10-25',STAMP)

class WeeklyRules(unittest.TestCase):
    def test_completed_and_current_week(self):
        self.assertEqual(r.date_range(today=date(2026,10,28)),(date(2026,10,19),date(2026,10,25)))
        self.assertEqual(r.date_range(current=True,today=date(2026,10,26)),(date(2026,10,26),date(2026,11,1)))
        self.assertEqual(r.date_range(today=date(2024,1,1)),(date(2023,12,25),date(2023,12,31)))
        self.assertEqual(r.date_range('2024-02-26','2024-03-03')[1],date(2024,3,3))
    def test_invalid_ranges(self):
        for start,end in [('x','y'),('2026-10-20','2026-10-19'),('2026-10-19','2026-10-26'),(None,'2026-10-25')]:
            with self.subTest(start=start),self.assertRaises(ValueError):r.date_range(start,end)
    def test_date_interpretation(self):
        self.assertEqual(r.recorded_day('2026-10-20T01:00:00Z')[0],'2026-10-19')
        self.assertIn('Timezone not recorded',r.recorded_day('2026-10-20 01:00:00')[1])
        self.assertIsNone(r.recorded_day('invalid')[0])
    def test_discovery_and_queue_not_applications(self):
        for state in ['queued','preparing','ready_for_review','approved','failed','skipped']:
            result=report(jobs=[job()],queue=[dict(id=1,job_id=1,state=state)])
            self.assertEqual(result['summary']['applications_submitted'],0)
            self.assertEqual(result['summary']['jobs_saved_or_discovered'],1)
    def test_submission_evidence_deduplicated(self):
        result=report(jobs=[job(status='Applied',applied_date='2026-10-20')],history=[dict(id=4,job_id=1,status='submitted',submitted_at='2026-10-21T18:00:00Z')],queue=[dict(id=2,job_id=1,state='externally_submitted',submitted_at='2026-10-21T18:00:00Z',application_history_id=4)],revisions=[revision()])
        self.assertEqual(result['summary']['applications_submitted'],1)
        self.assertEqual(len(result['applications'][0]['source_ids']),4)
        self.assertEqual(result['applications'][0]['date'],'2026-10-20')
        self.assertIn('timestamps differ',result['applications'][0]['notes'])
    def test_confirmation_date_labeled(self):
        result=report(jobs=[job()],history=[dict(id=1,job_id=1,status='submitted',submitted_at='2026-10-20T18:00:00Z')])
        self.assertEqual(result['summary']['applications_submitted'],1)
        self.assertIn('actual external submission date was not separately recorded',result['applications'][0]['notes'])
    def test_unknown_date_never_uses_created_at(self):
        result=report(jobs=[job(status='Applied')])
        self.assertEqual(result['summary']['applications_submitted'],0)
        self.assertIn('missing',result['uncertain'][0]['issue'])
    def test_conflicting_dates_not_assigned(self):
        result=report(jobs=[job(status='Applied',applied_date='2026-10-21')],revisions=[revision()])
        self.assertFalse(result['applications']);self.assertTrue(result['uncertain'])
    def test_stale_date_and_status_events_not_inferred(self):
        for status in ['New','Interested','Rejected']:
            self.assertFalse(report(jobs=[job(status=status,applied_date='2026-10-20')])['applications'])
        result=report(jobs=[job(status='Interviewing',applied_date='2026-10-20',follow_up_date='2026-10-22')])
        self.assertEqual(result['summary']['applications_submitted'],1)
        for key in ['interviews_recorded','employer_responses_recorded','follow_ups_recorded']:self.assertEqual(result['summary'][key],0)
        self.assertEqual(len(result['planned']),1)
    def test_manual_dates_not_entry_timestamp(self):
        result=report(revisions=[revision(job_id=None)])
        self.assertEqual(result['applications'][0]['date'],'2026-10-20')
        self.assertEqual(result['sources']['revisions'][0]['entered_at'],'2026-10-28T22:00:00+00:00')
    def test_only_latest_revision_counts(self):
        result=report(revisions=[revision(),revision(id=2,revision=2,event_date='2026-10-27',correction_reason='Correct date')])
        self.assertFalse(result['applications']);self.assertEqual(len(result['manual_audit']),2)
        self.assertFalse(report(revisions=[revision(voided=1)])['applications'])
    def test_plans_and_future_excluded(self):
        self.assertFalse(report(revisions=[revision(is_planned=1)])['applications'])
        result=report(revisions=[revision(event_date='2026-11-01')])
        self.assertFalse(result['applications']);self.assertTrue(result['uncertain'])
        self.assertTrue(report(revisions=[revision(is_planned=1,event_date=None)])['uncertain'])
    def test_dated_events_and_duplicate_handling(self):
        items=[revision(activity_type=kind,id=i,activity_id=i) for i,kind in enumerate(['interview','employer_response','follow_up'],1)]
        items.append(revision(activity_type='interview',activity_id=4,id=4))
        result=report(jobs=[job()],revisions=items)
        self.assertFalse(result['applications'])
        for key in ['interviews_recorded','employer_responses_recorded','follow_ups_recorded']:self.assertEqual(result['summary'][key],1)
    def test_distinct_requisitions_and_manual_linking(self):
        jobs=[job(status='Applied',applied_date='2026-10-20'),job(id=2,url='https://example.test/jobs/456',status='Applied',applied_date='2026-10-20')]
        result=report(jobs=jobs,revisions=[revision(job_id=None,posting_url='',location='')])
        self.assertEqual(len(result['applications']),2);self.assertTrue(result['uncertain'])
        result=report(jobs=jobs,revisions=[revision(application_reference='job:2')])
        self.assertEqual(len(result['applications']),2)
    def test_explicit_distinct_reapplication(self):
        result=report(jobs=[job(status='Applied',applied_date='2026-10-20')],revisions=[revision(application_reference='separate:second-application',event_date='2026-10-22')])
        self.assertEqual(len(result['applications']),2)
    def test_exports_selectable_and_formula_safe(self):
        result=report(revisions=[revision(company='=HYPERLINK("bad")',notes='Documented note ' * 500)])
        with TemporaryDirectory(dir=Path(__file__).resolve().parents[1]/'logs') as temp:
            xlsx=Path(temp)/'test.xlsx';pdf=Path(temp)/'test.pdf';write_xlsx(result,xlsx);write_pdf(result,pdf)
            with zipfile.ZipFile(xlsx) as archive:
                for name in archive.namelist():
                    if name.endswith('.xml'):ET.fromstring(archive.read(name))
                xml=archive.read('xl/worksheets/sheet2.xml').decode()
                for heading in HEADERS:self.assertIn(heading,xml)
                self.assertIn('inlineStr',xml);self.assertNotIn('<ns0:f',xml)
            content=' '.join(page.extract_text() for page in PdfReader(pdf).pages)
            self.assertIn('Weekly Job Search Activity',content)
            self.assertIn('not independently verified employer records',content)
            self.assertIn('2026-10-20',content)

class WeeklyStorage(unittest.TestCase):
    def setUp(self):
        self.tmp=TemporaryDirectory(dir=Path(__file__).resolve().parents[1]/'logs');self.addCleanup(self.tmp.cleanup)
        self.engine=create_engine('sqlite:///'+str(Path(self.tmp.name)/'test.db'),connect_args={'check_same_thread':False})
        self.addCleanup(self.engine.dispose)
        for name,value in [('engine',self.engine),('REPORT_DIR',Path(self.tmp.name)/'reports'),('MASTER_REPORT_DIR',Path(self.tmp.name)/'attorney'),('backup_database',lambda:None),('now',lambda:STAMP)]:
            patcher=patch.object(r,name,value);patcher.start();self.addCleanup(patcher.stop)
        patcher=patch.object(cumulative,'REPORT_SNAPSHOT_ROOT',Path(self.tmp.name)/'reports');patcher.start();self.addCleanup(patcher.stop)
        with self.engine.begin() as db:
            db.exec_driver_sql('CREATE TABLE jobs (id INTEGER PRIMARY KEY, company TEXT,title TEXT,location TEXT,url TEXT,source TEXT,status TEXT,created_at TEXT,applied_date TEXT,follow_up_date TEXT,application_notes TEXT)')
            db.exec_driver_sql("INSERT INTO jobs VALUES (1,'Example Employer','IT Manager','Charleston','https://example.test/jobs/123','Employer board','New','2026-10-20',NULL,NULL,NULL)")
        r.migrate()
    def data(self,**changes):return dict(dict(activity_type='application',event_date='2026-10-20',job_id='1',source='My saved confirmation',notes='Recorded fact'),**changes)
    def test_additive_migration_and_idempotence(self):
        self.assertFalse(r.migrate())
        with self.engine.connect() as db:self.assertEqual(db.execute(text('SELECT status FROM jobs')).scalar(),'New')
        self.assertIn('weekly_report_exports',inspect(self.engine).get_table_names())
        self.assertIn(cumulative.LEDGER,inspect(self.engine).get_table_names())
        with self.engine.connect() as db:self.assertEqual(db.execute(text('SELECT version FROM job_search_report_migrations ORDER BY version')).scalars().all(),[1,2])
    def test_entries_corrections_and_audit(self):
        id=r.save_activity(self.data());original=r.activity_history(id)[0]
        r.save_activity(self.data(event_date='2026-10-21',correction_reason='Corrected using confirmation'),id,1)
        rows=r.activity_history(id);self.assertEqual(rows[0],original);self.assertEqual(rows[1]['revision'],2)
        self.assertEqual(rows[1]['entered_at'],STAMP.isoformat());self.assertEqual(rows[1]['event_date'],'2026-10-21')
        with self.assertRaises(ValueError):r.save_activity(self.data(correction_reason='stale'),id,1)
        with self.assertRaises(ValueError):r.save_activity(self.data(),id,2)
        r.save_activity(self.data(voided=True,correction_reason='Duplicate entry'),id,2)
        self.assertFalse(report(**r.read_snapshot())['applications'])
    def test_append_only_triggers(self):
        id=r.save_activity(self.data())
        for sql in ['DELETE FROM job_search_activity_revisions','UPDATE job_search_activity_revisions SET notes=\'altered\'','DELETE FROM job_search_activities']:
            with self.assertRaises(Exception):
                with self.engine.begin() as db:db.exec_driver_sql(sql)
        self.assertEqual(len(r.activity_history(id)),1)
    def test_required_date_source_and_future_validation(self):
        for changes in [dict(source=''),dict(event_date=''),dict(event_date='bad'),dict(event_date='2026-11-01'),dict(application_reference='job:999'),dict(application_reference='separate:')]:
            with self.subTest(changes=changes),self.assertRaises(ValueError):r.save_activity(self.data(**changes))
        id=r.save_activity(self.data(event_date='',date_unknown=True));self.assertIsNone(r.activity_history(id)[0]['event_date'])
        r.save_activity(self.data(event_date='2026-11-01',is_planned=True))
    def test_versioned_generation_and_snapshot_integrity(self):
        id=r.save_activity(self.data());first=r.generate('2026-10-19','2026-10-25');original=r.download_path(first,'snapshot').read_bytes()
        r.save_activity(self.data(event_date='2026-10-22',correction_reason='Correct date'),id,1)
        second=r.generate('2026-10-19','2026-10-25')
        self.assertNotEqual(first,second);self.assertEqual(r.download_path(first,'snapshot').read_bytes(),original)
        self.assertEqual(len(r.report_history()),2)
        self.assertEqual(r.generate('2026-10-19','2026-10-25',scheduled=True),second)
        with self.engine.connect() as db:self.assertEqual(db.execute(text('SELECT status FROM jobs')).scalar(),'New')
        path=r.download_path(first,'pdf');path.write_bytes(b'changed')
        with self.assertRaises(ValueError):r.download_path(first,'pdf')

    def test_scheduled_workflow_requests_weekly_delivery_but_manual_generation_does_not(self):
        with patch.object(r,'_deliver_scheduled_attorney_report') as deliver:
            id=r.generate('2026-10-19','2026-10-25',scheduled=True)
            deliver.assert_called_once_with(id,True)
        with patch.object(r,'_deliver_scheduled_attorney_report') as deliver:
            id=r.generate('2026-10-19','2026-10-25')
            deliver.assert_called_once_with(id,False)
    def test_preserves_all_existing_tracking_tables(self):
        with self.engine.begin() as db:
            db.exec_driver_sql('CREATE TABLE application_history(id INTEGER PRIMARY KEY,job_id INTEGER,company TEXT,status TEXT,submitted_at TEXT,application_url TEXT)')
            db.exec_driver_sql("INSERT INTO application_history VALUES(1,1,'Example Employer','submitted','2026-10-20T18:00:00Z','https://example.test/jobs/123')")
            db.exec_driver_sql('CREATE TABLE application_queue(id INTEGER PRIMARY KEY,job_id INTEGER,state TEXT,submitted_at TEXT,application_history_id INTEGER,created_at TEXT)')
            db.exec_driver_sql("INSERT INTO application_queue VALUES(1,1,'externally_submitted','2026-10-20T18:00:00Z',1,'2026-10-20')")
        def originals():
            with self.engine.connect() as db:return {table:list(db.execute(text('SELECT * FROM '+table))) for table in ('jobs','application_history','application_queue')}
        before=originals();r.save_activity(self.data());r.generate('2026-10-19','2026-10-25')
        self.assertEqual(originals(),before)
    def test_failed_migration_rolls_back_and_preserves_originals(self):
        other=create_engine('sqlite:///'+str(Path(self.tmp.name)/'collision.db'))
        try:
            with other.begin() as db:
                db.exec_driver_sql('CREATE TABLE jobs(id INTEGER PRIMARY KEY)')
                db.exec_driver_sql('INSERT INTO jobs VALUES(42)')
                db.exec_driver_sql('CREATE TABLE job_search_activity_revisions(existing_fact TEXT)')
            with self.assertRaises(Exception):r.migrate(other)
            self.assertNotIn('job_search_report_migrations',inspect(other).get_table_names())
            with other.connect() as db:self.assertEqual(db.execute(text('SELECT id FROM jobs')).scalar(),42)
        finally:other.dispose()
    def test_manual_record_survives_connection_restart(self):
        id=r.save_activity(self.data());self.engine.dispose()
        self.assertEqual(r.activity_history(id)[0]['notes'],'Recorded fact')
    def test_template_escapes_untrusted_notes(self):
        r.save_activity(self.data(notes='<script>alert(1)</script>'))
        with TestClient(main.app) as client:
            page=client.get('/weekly-reports/activity/1')
            self.assertEqual(page.text.count('class="dashboard-banner"'),1)
            self.assertNotIn('<script>alert(1)</script>',page.text)
            self.assertIn('&lt;script&gt;',page.text)
    def test_timer_is_separate_and_eastern(self):
        root=Path(__file__).resolve().parents[1]
        timer=(root/'systemd/ai-job-agent-weekly-report.timer').read_text()
        service=(root/'systemd/ai-job-agent-weekly-report.service').read_text()
        self.assertIn('Mon *-*-* 11:30:00 America/New_York',timer);self.assertIn('Persistent=true',timer)
        self.assertIn('After=ai-job-agent.service ai-job-agent-resumes.service',service)
        self.assertIn('RestrictAddressFamilies=AF_UNIX',service)
    def test_routes_downloads_and_manual_audit(self):
        with TestClient(main.app) as client:
            page=client.get('/weekly-reports');self.assertEqual(page.status_code,200);self.assertIn('Weekly Job Search Report',page.text);self.assertEqual(page.text.count('class="dashboard-banner"'),1)
            self.assertEqual(client.get('/weekly-reports?period=current').status_code,200)
            self.assertEqual(client.get('/weekly-reports?start=bad').status_code,400)
            response=client.post('/weekly-reports/activity',data=self.data(),follow_redirects=True)
            self.assertEqual(response.status_code,200);self.assertIn('My saved confirmation',response.text)
            self.assertEqual(client.post('/weekly-reports/activity',data=self.data(),headers={'Origin':'https://evil.test'}).status_code,403)
            response=client.post('/weekly-reports/generate',data={'start':'2026-10-19','end':'2026-10-25'},follow_redirects=False)
            self.assertEqual(response.status_code,303)
            for format,magic in [('pdf',b'%PDF'),('xlsx',b'PK'),('snapshot',b'{')]:
                download=client.get('/weekly-reports/download/1/'+format);self.assertEqual(download.status_code,200);self.assertTrue(download.content.startswith(magic))
            self.assertEqual(client.get('/weekly-reports/download/999/pdf').status_code,404)

    def test_evidence_ledger_is_additive_append_only_and_idempotent(self):
        self.assertEqual(cumulative.sync_ledger(self.engine,STAMP.isoformat()),2)
        with self.engine.connect() as db:initial=db.execute(text(f'SELECT count(*) FROM {cumulative.LEDGER}')).scalar()
        self.assertEqual(cumulative.sync_ledger(self.engine,(STAMP+timedelta(days=7)).isoformat()),0)
        with self.engine.begin() as db:db.exec_driver_sql("INSERT INTO jobs VALUES (2,'Another','Network Engineer','Remote','https://example.test/jobs/456','Employer board','New','2026-10-27',NULL,NULL,NULL)")
        self.assertEqual(cumulative.sync_ledger(self.engine,(STAMP+timedelta(days=7)).isoformat()),2)
        with self.engine.connect() as db:self.assertEqual(db.execute(text(f'SELECT count(*) FROM {cumulative.LEDGER}')).scalar(),initial+2)
        for sql in [f'DELETE FROM {cumulative.LEDGER}',f"UPDATE {cumulative.LEDGER} SET event_type='changed'"]:
            with self.assertRaises(Exception):
                with self.engine.begin() as db:db.exec_driver_sql(sql)

    def test_historical_weekly_snapshots_are_indexed_once_and_status_evidence_preserved(self):
        directory=Path(self.tmp.name)/'reports';directory.mkdir(exist_ok=True)
        snapshot={'generated_at':'2026-10-20T12:00:00+00:00','sources':{'jobs':[job(status='Interested',match_score=87)]}}
        path=directory/'historic.json';raw=json.dumps(snapshot).encode();path.write_bytes(raw)
        with self.engine.begin() as db:
            db.execute(text('INSERT INTO weekly_report_exports(start_date,end_date,generated_at,xlsx_path,pdf_path,snapshot_path,xlsx_sha256,pdf_sha256,snapshot_sha256,summary_json) VALUES(:start,:end,:generated,:xlsx,:pdf,:snapshot,:xh,:ph,:sh,:summary)'),dict(start='2026-10-19',end='2026-10-25',generated='2026-10-20T12:00:00+00:00',xlsx='old.xlsx',pdf='old.pdf',snapshot=str(path),xh='x',ph='p',sh=__import__('hashlib').sha256(raw).hexdigest(),summary='{}'))
        cumulative.sync_ledger(self.engine,STAMP.isoformat())
        with self.engine.connect() as db:
            old=db.execute(text(f"SELECT count(*) FROM {cumulative.LEDGER} WHERE source_table='weekly_report_snapshot_jobs' AND event_type='job_status_observed'")).scalar()
        self.assertEqual(old,1)
        row=next(x for x in cumulative.ledger_rows(self.engine) if x['source_table']=='weekly_report_snapshot_jobs')
        self.assertEqual(json.loads(row['payload_json'])['status'],'Interested')
        self.assertEqual(cumulative.sync_ledger(self.engine,STAMP.isoformat()),0)

    def test_master_workbook_has_six_required_sheets_and_no_preparation_as_submission(self):
        now=STAMP.isoformat()
        records=[
          cumulative._record('job_discovered','jobs',1,'discovered','2026-10-20',{'company':'Example','title':'IT Manager'},1,'job:1'),
          cumulative._record('application_locally_prepared','application_queue_events',4,'ready','2026-10-21',{'state':'ready_for_review','company':'Example'},1,'local_application:job:1'),
          cumulative._record('resume_prepared','resume_history',3,'resume','2026-10-21',{'status':'completed','company':'Example'},1,'resume:3'),
        ]
        for index,row in enumerate(records,1):row.update(id=index,recorded_at=now)
        sheets=cumulative.workbook_sheets(records,as_of=date(2026,10,28))
        self.assertEqual([x[0] for x in sheets],['Job Search History','Applications Submitted','Resumes and Cover Letters','Interviews and Responses','Weekly Summary','Audit History'])
        self.assertEqual(len(sheets[1][1]),1)
        weekly=sheets[4][1]
        self.assertEqual(weekly[-1][0],'CUMULATIVE TOTALS');self.assertEqual(weekly[-1][6],1);self.assertEqual(weekly[-1][7],0)
        with TemporaryDirectory(dir=Path(__file__).resolve().parents[1]/'logs') as temp:
            path=Path(temp)/'master.xlsx';cumulative.write_workbook(sheets,path)
            with zipfile.ZipFile(path) as archive:
                self.assertIsNone(archive.testzip())
                xml=ET.fromstring(archive.read('xl/workbook.xml'))
                found=[node.attrib['name'] for node in xml.iter() if node.tag.endswith('sheet')]
                self.assertEqual(found,[x[0] for x in sheets])
                for name in archive.namelist():
                    if name.endswith('.xml'):ET.fromstring(archive.read(name))

    def test_submitted_sources_deduplicate_and_missed_weeks_reconstruct_from_ledger(self):
        rows=[]
        evidence=[
          ('application_submitted','application_history',7,'explicit_submitted_status','2026-10-06T14:00:00Z',{'company':'Example','position':'IT Manager','evidence':'explicit submitted status'},1,'job:1'),
          ('application_submitted','application_queue_events',12,'external_submission_confirmation','2026-10-06T14:00:00Z',{'company':'Example','position':'IT Manager','evidence':'manually confirmed'},1,'job:1'),
          ('job_discovered','jobs',2,'discovered','2026-10-20',{'company':'Second','title':'Engineer'},2,'job:2'),
        ]
        for i,args in enumerate(evidence,1):
            row=cumulative._record(*args);row.update(id=i,recorded_at=STAMP.isoformat());rows.append(row)
        sheets=cumulative.workbook_sheets(rows,as_of=date(2026,10,28));summary=sheets[4][1]
        self.assertEqual(len(sheets[1][1]),2) # Header plus one deduplicated application.
        self.assertEqual(len(summary),6) # Oct 5, 12, 19, 26 weeks plus header and cumulative.
        self.assertEqual(summary[1][7],1) # Submission evidence in Oct 5 week.
        self.assertEqual(summary[2][7],0) # Missed week retained as a zero row.

    def test_manual_corrections_remain_in_ledger_but_voided_application_is_not_counted(self):
        with self.engine.begin() as db:
            db.exec_driver_sql("INSERT INTO job_search_activities VALUES (1,'2026-10-20T12:00:00+00:00')")
            db.exec_driver_sql("INSERT INTO job_search_activity_revisions VALUES (1,1,1,'application','2026-10-20','2026-10-20T12:00:00+00:00',1,'Example Employer','IT Manager','Charleston','https://example.test/jobs/123','Employer portal','Manual confirmation','Submitted application','', 'job:1',0,0,'')")
            db.exec_driver_sql("INSERT INTO job_search_activity_revisions VALUES (2,1,2,'application','2026-10-20','2026-10-21T12:00:00+00:00',1,'Example Employer','IT Manager','Charleston','https://example.test/jobs/123','Employer portal','Correction','Duplicate entry','', 'job:1',0,1,'Duplicate corrected')")
        cumulative.sync_ledger(self.engine,STAMP.isoformat());sheets=cumulative.workbook_sheets(cumulative.ledger_rows(self.engine),as_of=date(2026,10,28))
        self.assertEqual(len(sheets[1][1]),1)
        self.assertEqual(len([row for row in sheets[5][1][1:] if row[3]=='job_search_activity_revisions']),2)

    def test_weekly_generation_refreshes_one_master_and_preserves_old_pdf(self):
        first=r.generate('2026-10-19','2026-10-25');oldpdf=r.download_path(first,'pdf').read_bytes()
        master=r.master_workbook_path();self.assertEqual(master.name,'MUSC_Job_Search_Master.xlsx')
        with zipfile.ZipFile(master) as archive:self.assertIsNone(archive.testzip())
        self.assertEqual(r.generate('2026-10-19','2026-10-25',scheduled=True),first)
        self.assertEqual(r.download_path(first,'pdf').read_bytes(),oldpdf)
        with self.engine.connect() as db:ledger_count=db.execute(text(f'SELECT count(*) FROM {cumulative.LEDGER}')).scalar()
        self.assertEqual(cumulative.sync_ledger(self.engine,STAMP.isoformat()),0)
        with self.engine.connect() as db:self.assertEqual(db.execute(text(f'SELECT count(*) FROM {cumulative.LEDGER}')).scalar(),ledger_count)
        self.assertEqual(len(list((Path(self.tmp.name)/'attorney').glob('MUSC_Job_Search_Master.xlsx'))),1)
        with TestClient(main.app) as client:
            response=client.get('/weekly-reports/master.xlsx');self.assertEqual(response.status_code,200);self.assertEqual(response.content,master.read_bytes())
            page=client.get('/weekly-reports');self.assertIn('Download Master Spreadsheet',page.text)

    def test_atomic_failure_keeps_published_master_and_backed_up_version(self):
        cumulative.sync_ledger(self.engine,STAMP.isoformat())
        directory=Path(self.tmp.name)/'attorney';directory.mkdir()
        target=cumulative.refresh_master(self.engine,directory,STAMP.isoformat());old=target.read_bytes()
        with self.engine.begin() as db:db.exec_driver_sql("INSERT INTO jobs VALUES (2,'New','Systems Engineer','Remote','https://example.test/jobs/789','Employer board','New','2026-10-27',NULL,NULL,NULL)")
        cumulative.sync_ledger(self.engine,(STAMP+timedelta(days=1)).isoformat())
        with patch.object(cumulative.os,'replace',side_effect=OSError('simulated atomic rename failure')):
            with self.assertRaises(OSError):cumulative.refresh_master(self.engine,directory,(STAMP+timedelta(days=1)).isoformat())
        self.assertEqual(target.read_bytes(),old)
        self.assertEqual(len(list((directory/'backups').glob('*.xlsx'))),1)

if __name__=='__main__':unittest.main()
