import copy
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import sqlite3
import unittest
from unittest.mock import Mock,patch
from fastapi.testclient import TestClient
from sqlalchemy import create_engine,select,text
from sqlalchemy.orm import sessionmaker
from app.models import Base,Job
from app import application_queue as queue
from app import main,queue_routes,resume_tasks,resume_history,resume_lock,workload_lock
from app.resume_source import parse_profile,render_resume
from app.pdf_generator import convert_markdown_to_pdf

ROOT=Path(__file__).resolve().parent.parent
PROFILE=(ROOT/'data/master_career_profile.md').read_text()
RULES={'minimum_match_score':75,'minimum_annual_salary':70000}
DESCRIPTION='Manage enterprise infrastructure and support operations. Develop and manage the annual IT budget. Coordinate vendors, projects and end-user support. '+('Maintain reliable business systems. '*8)

class ApplicationQueueTests(unittest.TestCase):
    def setUp(self):
        self.temp=TemporaryDirectory(dir=ROOT/'logs');self.root=Path(self.temp.name)
        self.engine=create_engine('sqlite:///'+str(self.root/'jobs.db'),connect_args={'check_same_thread':False})
        self.sessions=sessionmaker(bind=self.engine);Base.metadata.create_all(self.engine)
        with self.engine.begin() as db:
            db.exec_driver_sql('CREATE TABLE application_history(id INTEGER PRIMARY KEY AUTOINCREMENT,job_id INTEGER,company TEXT,application_url TEXT,status TEXT,resume_path TEXT,confirmation TEXT,error_message TEXT,created_at TEXT DEFAULT CURRENT_TIMESTAMP,submitted_at TEXT)')
            db.exec_driver_sql('CREATE TABLE resume_history(id INTEGER PRIMARY KEY AUTOINCREMENT,job_id INTEGER,markdown_path TEXT,pdf_path TEXT,status TEXT,error_message TEXT,created_at TEXT DEFAULT CURRENT_TIMESTAMP,completed_at TEXT)')
            db.exec_driver_sql('CREATE TABLE match_verifications(job_id INTEGER PRIMARY KEY,status TEXT,attempted_score INTEGER,review_reason TEXT,attempts INTEGER,last_checked_at TEXT)')
            db.exec_driver_sql('CREATE TABLE application_approvals(job_id INTEGER,decision TEXT)')
            db.exec_driver_sql('CREATE TABLE application_exception_approvals(job_id INTEGER,exception_type TEXT,decision TEXT)')
        with self.sessions() as db:
            db.add_all([Job(id=1,title='IT Manager',company='Example',location='Charleston, SC',salary_min=100000,salary_max=125000,match_score=92,url='https://employer.example/jobs/one',status='New',description=DESCRIPTION,application_notes='Preserve notes'),
                        Job(id=2,title='Systems Engineer',company='Other',location='Seattle, WA',salary_min=100000,match_score=95,url='https://employer.example/jobs/two',status='New',description=DESCRIPTION),
                        Job(id=3,title='IT Manager',company='Example',location='Charleston, SC',salary_min=100000,match_score=92,url='https://employer.example/jobs/one?utm_source=feed',status='New',description=DESCRIPTION),
                        Job(id=4,title='IT Manager',company='Example',location='Charleston, SC',salary_min=100000,match_score=92,url='https://employer.example/jobs/other-id',status='New',description=DESCRIPTION),
                        Job(id=9,title='Old Job',company='History',location='Boston, MA',url='https://history.example/job',status='Applied')])
            db.execute(text("INSERT INTO match_verifications VALUES(1,'needs_review',92,'unverified',1,'yesterday')"))
            db.execute(text("INSERT INTO match_verifications VALUES(2,'verified',95,'reviewed',1,'yesterday')"))
            db.execute(text("INSERT INTO application_history(id,job_id,company,status,confirmation) VALUES(4,9,'History','submitted','original confirmation')"))
            db.commit()
        self.profile=self.root/'profile.md';self.profile.write_text(PROFILE)
        self.patches=[patch.object(queue,'engine',self.engine),patch.object(queue,'SessionLocal',self.sessions),patch.object(queue,'RESUME_PATH',self.profile),patch.object(queue,'load_rules',return_value=RULES),patch.object(queue,'backup_database',return_value='test backup'),patch.object(workload_lock,'ROOT',self.root)]
        self.mocks=[p.start() for p in self.patches]
        queue.migrate()
        self.client_patches=[patch.object(main,'SessionLocal',self.sessions),patch.object(queue,'kick_preparation')]
        self.client_mocks=[p.start() for p in self.client_patches]
        self.client=TestClient(main.app)
        self.addCleanup(self.cleanup)
    def cleanup(self):
        self.client.close()
        with resume_tasks._lock:resume_tasks._tasks.pop(1,None)
        for p in reversed(self.client_patches+self.patches):p.stop()
        self.engine.dispose();self.temp.cleanup()
    def history(self):
        with self.engine.connect() as db:return [tuple(r) for r in db.execute(text('select * from application_history order by id'))]
    def state(self,id):return queue.details(id)['entry']['state']
    def old_resume(self):
        md=self.root/'old.md';md.write_text('Original legacy resume');pdf=self.root/'old.pdf';pdf.write_bytes(b'Original PDF')
        with self.engine.begin() as db:db.execute(text("INSERT INTO resume_history(id,job_id,markdown_path,pdf_path,status) VALUES(8,1,:md,:pdf,'completed')"),{'md':str(md),'pdf':str(pdf)})
        return md,pdf
    def fake_generate(self,job_id):
        source=parse_profile(PROFILE);ids=[k for k,v in source['facts'].items() if v['kind']=='experience'][:9]
        path=self.root/f'new_{job_id}.md';path.write_text(render_resume(source,{'selected_ids':ids}));pdf=convert_markdown_to_pdf(path)
        with self.engine.begin() as db:db.execute(text("INSERT INTO resume_history(job_id,markdown_path,pdf_path,status) VALUES(:id,:md,:pdf,'completed')"),{'id':job_id,'md':str(path),'pdf':str(pdf)})
    def ready(self):
        id=queue.enqueue(1);queue.change(id,'approve_preparation',True)
        with patch.object(resume_tasks,'_generate',side_effect=self.fake_generate):result=queue.prepare_authorized(1)
        self.assertEqual(result['processed'],1);self.assertEqual(result['failed'],0);self.assertEqual(self.state(id),'ready_for_review')
        return id
    def test_migration_is_idempotent_and_preserves_existing_history(self):
        before=self.history();self.assertFalse(queue.migrate());self.assertEqual(self.history(),before)
        with self.engine.connect() as db:self.assertEqual(db.execute(text('select count(*) from application_queue_migrations')).scalar(),1)
    def test_manual_add_does_not_approve_prepare_or_submit(self):
        before=self.history();id=queue.enqueue(1)
        self.assertEqual(self.state(id),'queued');self.assertIsNone(queue.details(id)['entry']['preparation_approved_at'])
        with patch.object(resume_tasks,'_generate') as generate:queue.prepare_authorized(1);generate.assert_not_called()
        self.assertEqual(self.history(),before)
        self.assertTrue(queue.details(id)['warnings'])
    def test_automatic_intake_requires_strong_verified_relevant_salary_match(self):
        self.assertEqual(queue.auto_enqueue(),1)
        self.assertEqual([item['job_id'] for item in queue.rows()],[2])
        self.assertEqual(queue.auto_enqueue(),0)
        self.assertFalse(queue.rows()[0]['authorized'])
    def test_low_score_salary_location_and_rejected_decisions_block_auto_intake(self):
        for field,value in (('match_score',50),('salary_min',50000),('salary_min',None),('location','Remote'),('title','Software Engineer')):
            with self.subTest(field=field,value=value):
                with self.sessions() as db:
                    job=db.get(Job,2);original=getattr(job,field);setattr(job,field,value);db.commit()
                self.assertEqual(queue.auto_enqueue(),0)
                with self.sessions() as db:setattr(db.get(Job,2),field,original);db.commit()
        with self.engine.begin() as db:db.execute(text("INSERT INTO application_approvals VALUES(2,'rejected')"))
        self.assertEqual(queue.auto_enqueue(),0)
    def test_duplicate_job_url_tracking_params_and_role_keys_are_blocked(self):
        id=queue.enqueue(1);self.assertEqual(queue.enqueue(1),id)
        for duplicate in (3,4):
            with self.assertRaisesRegex(ValueError,'already'):queue.enqueue(duplicate)
        self.assertEqual(len(queue.rows()),1)
    def test_existing_submitted_and_in_progress_history_prevents_duplicate(self):
        with self.engine.begin() as db:db.execute(text("INSERT INTO application_history(job_id,status) VALUES(1,'uncertain')"))
        with self.assertRaises(ValueError):queue.enqueue(1)
        with self.assertRaises(ValueError):queue.enqueue(3)
    def test_approval_cannot_skip_states_or_confirmation(self):
        id=queue.enqueue(1);before=self.history()
        for action in ('approve_preparation','approve','mark_submitted','skip'):
            with self.assertRaises(ValueError):queue.change(id,action,False)
        for action in ('approve','mark_submitted'):
            with self.assertRaises(ValueError):queue.change(id,action,True)
        self.assertEqual(self.history(),before);self.assertEqual(self.state(id),'queued')
    def test_full_lifecycle_associates_new_resume_without_changing_old_history(self):
        old_md,old_pdf=self.old_resume();before=self.history();id=self.ready();detail=queue.details(id)
        self.assertGreater(detail['resume']['id'],8);self.assertEqual(detail['resume']['job_id'],1)
        self.assertEqual(old_md.read_text(),'Original legacy resume');self.assertEqual(old_pdf.read_bytes(),b'Original PDF')
        self.assertEqual(self.history(),before)
        self.assertTrue(detail['packet']['manual_questions']);self.assertTrue(all(isinstance(q,str) and q.endswith('?') for q in detail['packet']['manual_questions']))
        queue.change(id,'approve',True);self.assertEqual(self.state(id),'approved');self.assertEqual(self.history(),before)
        queue.change(id,'mark_submitted',True);queue.change(id,'mark_submitted',True)
        self.assertEqual(self.state(id),'externally_submitted');self.assertEqual(len(self.history()),len(before)+1);self.assertEqual(self.history()[0],before[0])
        with self.sessions() as db:
            job=db.get(Job,1);self.assertEqual(job.status,'Applied');self.assertTrue(job.applied_date);self.assertEqual(job.match_score,92);self.assertEqual(job.application_notes,'Preserve notes')
        for action in ('skip','requeue','approve_preparation'):
            with self.assertRaises(ValueError):queue.change(id,action,True)
    def test_open_application_is_a_direct_link_and_never_changes_state(self):
        id=self.ready();queue.change(id,'approve',True);before=self.history()
        with patch('requests.get') as get,patch('requests.post') as post:
            response=self.client.get(f'/application-queue/{id}');self.assertEqual(response.status_code,200);self.assertEqual(response.text.count('class="dashboard-banner"'),1)
            self.assertIn('https://employer.example/jobs/one',response.text);self.assertIn('Open Application',response.text);get.assert_not_called();post.assert_not_called()
        self.assertEqual(self.state(id),'approved');self.assertEqual(self.history(),before)
    def test_profile_job_or_resume_changes_invalidate_packet_approval(self):
        id=self.ready();self.profile.write_text(PROFILE+'\nChanged source')
        with self.assertRaisesRegex(ValueError,'stale'):queue.change(id,'approve',True)
        self.profile.write_text(PROFILE)
        with self.sessions() as db:db.get(Job,1).description+=' Changed requirements';db.commit()
        with self.assertRaises(ValueError):queue.change(id,'approve',True)
        with self.sessions() as db:db.get(Job,1).description=DESCRIPTION;db.commit()
        Path(queue.details(id)['resume']['pdf_path']).write_bytes(b'Changed PDF')
        with self.assertRaises(ValueError):queue.change(id,'approve',True)
    def test_approved_packet_becomes_invalid_before_submission_if_source_changes(self):
        id=self.ready();queue.change(id,'approve',True);before=self.history();self.profile.write_text(PROFILE+'\nRevision')
        with self.assertRaises(ValueError):queue.change(id,'mark_submitted',True)
        self.assertEqual(self.history(),before)
    def test_skip_clears_approval_requeue_requires_new_preparation_authorization(self):
        id=self.ready();queue.change(id,'approve',True);queue.change(id,'skip',True);self.assertEqual(self.state(id),'skipped')
        queue.change(id,'requeue',True);self.assertEqual(self.state(id),'queued');self.assertIsNone(queue.details(id)['entry']['preparation_approved_at'])
    def test_worker_failure_preserves_application_history_and_old_resumes(self):
        old_md,old_pdf=self.old_resume();before=self.history();id=queue.enqueue(1);queue.change(id,'approve_preparation',True)
        with patch.object(resume_tasks,'_generate',side_effect=RuntimeError('PRIVATE VALUE SHOULD NOT LEAK')):result=queue.prepare_authorized(1)
        self.assertEqual(result['failed'],1);self.assertEqual(self.state(id),'failed');self.assertNotIn('PRIVATE',queue.details(id)['entry']['error']);self.assertEqual(self.history(),before)
        self.assertEqual(old_md.read_text(),'Original legacy resume')
    def test_concurrent_model_lock_leaves_authorized_work_queued(self):
        id=queue.enqueue(1);queue.change(id,'approve_preparation',True)
        with workload_lock.exclusive_lock('ollama_workload.lock') as held,patch.object(resume_tasks,'_generate') as generate:
            self.assertTrue(held);self.assertTrue(queue.prepare_authorized(1)['skipped']);generate.assert_not_called()
        self.assertEqual(self.state(id),'queued')
    def test_actual_resume_task_uses_grounded_generator_and_private_diagnostic(self):
        self.old_resume();id=queue.enqueue(1);queue.change(id,'approve_preparation',True)
        source=parse_profile(PROFILE);ids=[k for k,v in source['facts'].items() if v['kind']=='experience'][:9]
        plan={'requirements':[{'requirement_id':f'J{i+1:03d}','evidence_ids':ids[i::3]} for i in range(3)],'selected_ids':ids}
        response=Mock();response.json.return_value={'message':{'content':json.dumps(plan)}}
        with patch.object(resume_tasks,'SessionLocal',self.sessions),patch.object(resume_history,'engine',self.engine),patch.object(resume_tasks,'RESUME_PATH',self.profile),patch.object(resume_tasks,'OUTPUT_DIR',self.root/'resumes'),patch.object(resume_lock,'LOCK_DIR',self.root/'resume_locks'),patch('app.resume_tailor.BASE_DIR',self.root),patch('app.resume_tailor.requests.post',return_value=response):
            result=queue.prepare_authorized(1)
        self.assertEqual(result['failed'],0);self.assertEqual(self.state(id),'ready_for_review')
        diagnostics=list((self.root/'data/resume_diagnostics').glob('*.json'));self.assertEqual(len(diagnostics),1)
        self.assertEqual(diagnostics[0].stat().st_mode&0o777,0o600);self.assertFalse((self.root/'logs/resume_generation').exists())
    def test_forms_confirmations_csrf_escaping_and_downloads(self):
        response=self.client.post('/application-queue/add',data={'job_id':1},follow_redirects=False);self.assertEqual(response.status_code,303);id=queue.rows()[0]['id']
        response=self.client.post(f'/application-queue/{id}/approve_preparation',data={'confirmed':'yes'},headers={'Origin':'https://untrusted.example'});self.assertEqual(response.status_code,403)
        self.assertIsNone(queue.details(id)['entry']['preparation_approved_at'])
        self.assertEqual(self.client.post(f'/application-queue/{id}/approve_preparation',data={}).status_code,400)
        with self.sessions() as db:db.get(Job,1).company='<script>private</script>';db.commit()
        page=self.client.get(f'/application-queue/{id}');self.assertNotIn('<script>private</script>',page.text);self.assertIn('&lt;script&gt;',page.text)
        queue.change(id,'approve_preparation',True)
        with patch.object(resume_tasks,'_generate',side_effect=self.fake_generate):queue.prepare_authorized(1)
        detail=queue.details(id)
        with patch('app.database.engine',self.engine):
            for fmt,path in (('pdf',detail['resume']['pdf_path']),('md',detail['resume']['markdown_path'])):
                response=self.client.get(f'/jobs/1/resume/history/{detail["resume"]["id"]}/download/{fmt}');self.assertEqual(response.status_code,200);self.assertEqual(response.content,Path(path).read_bytes())
        self.assertEqual(self.client.get('/application-queue').status_code,200)
    def test_prepare_approval_does_not_touch_legacy_approval_or_tracking_tables(self):
        before=self.history();id=queue.enqueue(1)
        response=self.client.post(f'/application-queue/{id}/approve_preparation',data={'confirmed':'yes'},follow_redirects=False)
        self.assertEqual(response.status_code,303);self.client_mocks[1].assert_called_once();self.assertEqual(self.history(),before)
        with self.engine.connect() as db:self.assertEqual(db.execute(text('SELECT COUNT(*) FROM application_approvals')).scalar(),0)

    def test_orphaned_history_url_still_blocks_duplicates(self):
        with self.engine.begin() as db:db.execute(text("INSERT INTO application_history(job_id,application_url,status) VALUES(999,'https://employer.example/jobs/one?utm_campaign=old','submitted')"))
        with self.assertRaises(ValueError):queue.enqueue(1)
    def test_wrong_job_resume_association_cannot_be_approved(self):
        id=self.ready();detail=queue.details(id)
        with self.engine.begin() as db:db.execute(text('UPDATE resume_history SET job_id=2 WHERE id=:id'),{'id':detail['resume']['id']})
        with self.assertRaises(ValueError):queue.change(id,'approve',True)
        self.assertEqual(self.state(id),'ready_for_review')
    def test_concurrent_add_is_idempotent(self):
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=2) as pool:ids=list(pool.map(queue.enqueue,[1,1]))
        self.assertEqual(ids[0],ids[1])
        with self.engine.connect() as db:
            self.assertEqual(db.execute(text('SELECT COUNT(*) FROM application_queue')).scalar(),1)
            self.assertEqual(db.execute(text('SELECT COUNT(*) FROM application_queue_events')).scalar(),1)
    def test_interrupted_work_is_failed_without_fabricating_readiness(self):
        id=queue.enqueue(1)
        with self.sessions() as db:
            entry=db.get(queue.QueueEntry,id);entry.state='preparing';entry.lease_until='2000-01-01T00:00:00+00:00';db.commit()
        before=self.history();queue.prepare_authorized(1)
        self.assertEqual(self.state(id),'failed');self.assertEqual(self.history(),before)
    def test_dashboard_contains_queue_without_changing_job_tracking(self):
        id=queue.enqueue(1);before=self.history()
        with patch.object(main,'get_preliminary_matches',return_value=[]),patch.object(main,'inspect_eligible_jobs',return_value=[]):
            response=self.client.get('/');self.assertEqual(response.status_code,200)
            self.assertIn('Application Queue',response.text);self.assertIn(f'/application-queue/{id}',response.text)
        self.assertEqual(self.history(),before);self.assertEqual(self.state(id),'queued')


class WorkloadLockTests(unittest.TestCase):
    def test_model_calls_do_not_overlap(self):
        from app.ai_matcher import evaluate
        with workload_lock.exclusive_lock('ollama_workload.lock') as held,patch('app.ai_matcher.requests.post') as post:
            self.assertTrue(held)
            with self.assertRaises(workload_lock.ModelWorkloadBusy):evaluate('Profile',{'id':1})
            post.assert_not_called()

class SchedulerIntegrationTests(unittest.TestCase):
    def test_existing_resume_schedule_processes_approved_queue_first(self):
        from app import auto_resume_runner
        with patch.object(queue,'migrate'),patch.object(queue,'auto_enqueue',return_value=0),patch.object(queue,'prepare_authorized',return_value={'processed':1,'failed':0,'skipped':False}),patch.object(auto_resume_runner,'select_resume_candidates') as legacy:
            self.assertTrue(auto_resume_runner.prepare_resumes(1));legacy.assert_not_called()
    def test_busy_queue_worker_does_not_start_a_second_resume_path(self):
        from app import auto_resume_runner
        with patch.object(queue,'migrate'),patch.object(queue,'auto_enqueue',return_value=0),patch.object(queue,'prepare_authorized',return_value={'processed':0,'failed':0,'skipped':True}),patch.object(auto_resume_runner,'select_resume_candidates') as legacy:
            self.assertTrue(auto_resume_runner.prepare_resumes(1));legacy.assert_not_called()
    def test_existing_resume_workflow_remains_when_no_queue_authorization_exists(self):
        from app import auto_resume_runner
        with patch.object(queue,'migrate'),patch.object(queue,'auto_enqueue',return_value=0),patch.object(queue,'prepare_authorized',return_value={'processed':0,'failed':0,'skipped':False}),patch.object(auto_resume_runner,'select_resume_candidates',return_value=[]) as legacy:
            self.assertTrue(auto_resume_runner.prepare_resumes(1));legacy.assert_called_once()
    def test_busy_model_does_not_turn_an_unattempted_match_into_a_failure_record(self):
        from app import ai_matcher
        with patch('sys.argv',['ai_matcher','--limit','1','--run']),patch.object(ai_matcher,'get_jobs',return_value=[{'id':1,'title':'IT Manager'}]),patch.object(ai_matcher,'backup_database'),patch.object(ai_matcher,'record_verification') as record,workload_lock.exclusive_lock('ollama_workload.lock'):
            ai_matcher.main();record.assert_not_called()
