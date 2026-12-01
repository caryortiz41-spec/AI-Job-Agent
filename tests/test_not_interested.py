import json
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import Mock,patch
from types import SimpleNamespace
from tempfile import TemporaryDirectory
from concurrent.futures import ThreadPoolExecutor
from bs4 import BeautifulSoup
from sqlalchemy import create_engine,event,inspect,select,text
from app import job_dismissal,main,ai_matcher,auto_resume,resume_tasks,resume_history,resume_lock,verification_tracking
from app import application_queue as queue
from app.models import Job
from app.resume_source import parse_profile,render_resume
import test_application_queue as queue_fixture
PROFILE=queue_fixture.PROFILE
DESCRIPTION=queue_fixture.DESCRIPTION

ROOT=Path(__file__).resolve().parent.parent

class NotInterestedTests(unittest.TestCase):
    cleanup=queue_fixture.ApplicationQueueTests.cleanup
    history=queue_fixture.ApplicationQueueTests.history
    state=queue_fixture.ApplicationQueueTests.state
    ready=queue_fixture.ApplicationQueueTests.ready
    fake_generate=queue_fixture.ApplicationQueueTests.fake_generate
    old_resume=queue_fixture.ApplicationQueueTests.old_resume
    def setUp(self):
        self.real_preliminary=main.get_preliminary_matches
        queue_fixture.ApplicationQueueTests.setUp(self)
        for target,name,value in ((job_dismissal,'SessionLocal',self.sessions),(job_dismissal,'engine',self.engine),(job_dismissal,'backup_database',Mock(return_value='test backup')),(main,'get_preliminary_matches',Mock(return_value=[])),(main,'inspect_eligible_jobs',Mock(return_value=[])),(main,'get_exception_approvals',Mock(return_value={})),(verification_tracking,'SessionLocal',self.sessions)):
            p=patch.object(target,name,value);p.start();self.addCleanup(p.stop)
        job_dismissal.migrate()
    def job(self,id=1):
        with self.sessions() as db:
            result=db.get(Job,id);db.expunge(result);return result
    def test_dismiss_and_restore_are_persistent_idempotent_and_preserve_status(self):
        before=self.job();history=self.history()
        response=self.client.post('/jobs/1/not-interested',follow_redirects=False);self.assertEqual(response.status_code,303)
        dismissed=self.job();self.assertTrue(dismissed.dismissed_at);self.assertEqual(dismissed.status,before.status);self.assertEqual(dismissed.match_score,before.match_score)
        self.assertEqual(dismissed.dismissal_revision,1)
        job_dismissal.change(1,True);self.assertEqual(self.job().dismissal_revision,1)
        # A fresh Python process reads physical SQLite state; no dashboard cache is involved.
        code="import sqlite3,sys,json; c=sqlite3.connect(sys.argv[1]); print(json.dumps(c.execute('select dismissed_at,dismissal_revision from jobs where id=1').fetchone()))"
        result=subprocess.run([sys.executable,'-B','-c',code,str(self.root/'jobs.db')],capture_output=True,text=True,check=True)
        saved=json.loads(result.stdout);self.assertEqual(saved,[dismissed.dismissed_at,1])
        self.client.post('/jobs/1/restore',follow_redirects=False);restored=self.job();self.assertIsNone(restored.dismissed_at);self.assertEqual(restored.dismissal_revision,2)
        self.assertEqual(restored.url,before.url);self.assertEqual(restored.application_notes,before.application_notes);self.assertEqual(self.history(),history)
        job_dismissal.change(1,False);self.assertEqual(self.job().dismissal_revision,2)
    def test_dashboard_counts_collapsed_gray_section_and_search_sorting(self):
        with self.sessions() as db:db.get(Job,2).salary_max=140000;db.commit()
        job_dismissal.change(1,True)
        page=self.client.get('/?sort=salary');self.assertEqual(page.status_code,200)
        soup=BeautifulSoup(page.text,'html.parser');section=soup.select_one('details#not-interested');self.assertIsNotNone(section);self.assertFalse(section.has_attr('open'));self.assertIn('dismissed-jobs',section['class'])
        self.assertIn('Not Interested (2)',section.get_text());self.assertIn('Restore Job',section.get_text());self.assertIn('5 total saved jobs',soup.get_text())
        self.assertFalse(soup.select('form[action="/jobs/1/not-interested"]'));self.assertTrue(soup.select('form[action="/jobs/2/not-interested"]'))
        job_dismissal.change(1,False)
        response=main.dashboard(self.request(query=b'q=Manager&sort=salary'),q='Manager',sort='salary')
        self.assertEqual([job.id for job in response.context['jobs']],[1,4]);self.assertEqual({job.id for job in response.context['dismissed_jobs']},{3})
        self.assertEqual(response.context['total'],5);self.assertEqual(response.context['active_total'],3);self.assertEqual(response.context['dismissed_count'],1)
        response=main.dashboard(self.request(),sort='salary',min_salary=120000)
        self.assertEqual([job.id for job in response.context['jobs']],[2,1])
    def request(self,query=b''):
        from starlette.requests import Request
        return Request({'type':'http','method':'GET','path':'/','headers':[], 'query_string':query,'server':('testserver',80)})
    def test_redirect_preserves_filters_and_rejects_cross_origin_or_external_return(self):
        response=self.client.post('/jobs/1/not-interested',data={'return_to':'/?q=IT&sort=match'},follow_redirects=False)
        self.assertEqual(response.headers['location'],'/?q=IT&sort=match')
        response=self.client.post('/jobs/1/restore',data={'return_to':'https://untrusted.example'},follow_redirects=False);self.assertEqual(response.headers['location'],'/')
        response=self.client.post('/jobs/1/not-interested',headers={'Origin':'https://untrusted.example'});self.assertEqual(response.status_code,403);self.assertIsNone(self.job().dismissed_at)
        self.assertEqual(self.client.get('/jobs/1/not-interested').status_code,405)
    def test_matching_and_resume_candidate_selection_exclude_dismissed_jobs(self):
        with self.sessions() as db:
            db.get(Job,1).match_score=None;db.execute(text('DELETE FROM match_verifications WHERE job_id=1'));db.commit()
        with patch.object(ai_matcher,'SessionLocal',self.sessions):self.assertEqual([j['id'] for j in ai_matcher.get_jobs(10)],[1])
        job_dismissal.change(1,True)
        with patch.object(ai_matcher,'SessionLocal',self.sessions):self.assertEqual(ai_matcher.get_jobs(10),[])
        with patch.object(auto_resume,'SessionLocal',self.sessions),patch.object(auto_resume,'load_rules',return_value={'minimum_match_score':75}),patch.object(auto_resume,'latest_completed_resume',return_value=None),patch.object(auto_resume,'get_approval',return_value=None),patch.object(auto_resume,'get_exception_approvals',return_value={}),patch.object(auto_resume,'evaluate_job',return_value=('needs_approval','Review')):
            self.assertEqual([item['job_id'] for item in auto_resume.select_resume_candidates()],[2,4])
        job_dismissal.change(1,False)
        with patch.object(ai_matcher,'SessionLocal',self.sessions):self.assertEqual([j['id'] for j in ai_matcher.get_jobs(10)],[1])
    def test_dismissed_preliminary_matches_and_direct_endpoints_are_blocked(self):
        job_dismissal.change(1,True)
        self.assertEqual(self.real_preliminary(),[])
        self.assertEqual(self.client.post('/jobs/1/rescore').status_code,409)
        with patch.object(main,'start_resume_generation') as start:
            self.assertEqual(self.client.post('/jobs/1/resume/generate').status_code,409);start.assert_not_called()
    def test_stale_model_result_cannot_write_after_dismiss_or_quick_restore(self):
        before=None
        with self.engine.connect() as db:before=tuple(db.execute(text('SELECT * FROM match_verifications WHERE job_id=1')).one())
        job_dismissal.change(1,True)
        self.assertFalse(verification_tracking.record_verification(1,'needs_review',88,'New result',expected_dismissal_revision=0))
        job_dismissal.change(1,False)
        self.assertFalse(verification_tracking.record_verification(1,'needs_review',88,'Old result',expected_dismissal_revision=0))
        with self.engine.connect() as db:self.assertEqual(tuple(db.execute(text('SELECT * FROM match_verifications WHERE job_id=1')).one()),before)
        self.assertTrue(verification_tracking.record_verification(1,'needs_review',88,'Fresh review',expected_dismissal_revision=2))
        self.assertEqual(self.job().match_score,92)
    def test_dismissal_skips_queue_and_restore_requires_fresh_preparation_approval(self):
        id=self.ready();queue.change(id,'approve',True);before=self.history();resume=queue.details(id)['resume']
        job_dismissal.change(1,True);detail=queue.details(id)
        self.assertEqual(detail['entry']['state'],'skipped');self.assertIsNone(detail['entry']['approved_at']);self.assertIsNone(detail['entry']['preparation_approved_at']);self.assertEqual(queue.rows(),[])
        with self.assertRaises(ValueError):queue.change(id,'mark_submitted',True)
        with self.assertRaises(ValueError):queue.enqueue(1)
        self.assertEqual(self.history(),before);self.assertTrue(Path(resume['pdf_path']).is_file())
        job_dismissal.change(1,False);detail=queue.details(id)
        self.assertEqual(detail['entry']['state'],'queued');self.assertIsNone(detail['entry']['preparation_approved_at'])
        with patch.object(resume_tasks,'_generate') as generate:self.assertEqual(queue.prepare_authorized(1)['processed'],0);generate.assert_not_called()
    def test_manual_queue_skip_is_not_undone_by_restore(self):
        id=queue.enqueue(1);queue.change(id,'skip',True);job_dismissal.change(1,True);job_dismissal.change(1,False);self.assertEqual(self.state(id),'skipped')
    def test_submitted_history_survives_dismiss_and_restore_unchanged(self):
        id=self.ready();queue.change(id,'approve',True);queue.change(id,'mark_submitted',True);before=self.history();original=queue.details(id)['entry']['application_history_id']
        job_dismissal.change(1,True);self.assertEqual(self.state(id),'externally_submitted');self.assertEqual(self.job().status,'Applied')
        job_dismissal.change(1,False);self.assertEqual(self.state(id),'externally_submitted');self.assertEqual(self.history(),before);self.assertEqual(queue.details(id)['entry']['application_history_id'],original)
    def test_queue_dismiss_restore_while_preparing_never_activates_stale_packet(self):
        id=queue.enqueue(1);queue.change(id,'approve_preparation',True)
        def generate(job_id):
            job_dismissal.change(job_id,True);job_dismissal.change(job_id,False);self.fake_generate(job_id)
        with patch.object(resume_tasks,'_generate',side_effect=generate):queue.prepare_authorized(1)
        self.assertEqual(self.state(id),'queued');self.assertIsNone(queue.details(id)['entry']['approved_at']);self.assertIsNone(queue.details(id)['entry']['preparation_approved_at'])
    def test_resume_in_flight_dismiss_restore_does_not_publish_new_version(self):
        old_md,old_pdf=self.old_resume();source=parse_profile(PROFILE);content=render_resume(source,{'selected_ids':list(source['facts'])[:9]})
        def generate(*args):
            job_dismissal.change(1,True);job_dismissal.change(1,False);return content
        with patch.object(resume_tasks,'SessionLocal',self.sessions),patch.object(resume_history,'engine',self.engine),patch.object(resume_tasks,'RESUME_PATH',self.profile),patch.object(resume_tasks,'OUTPUT_DIR',self.root/'resumes'),patch.object(resume_lock,'LOCK_DIR',self.root/'resume_locks'),patch.object(resume_tasks,'generate_resume',side_effect=generate):resume_tasks._generate(1)
        with self.engine.connect() as db:
            rows=db.execute(text('SELECT id,status FROM resume_history ORDER BY id')).all();self.assertEqual(rows[0],(8,'completed'));self.assertEqual(rows[1][1],'failed')
        self.assertEqual(old_md.read_text(),'Original legacy resume');self.assertEqual(old_pdf.read_bytes(),b'Original PDF');self.assertFalse(list((self.root/'resumes').glob('*.pdf')));self.assertFalse(list((self.root/'resumes').glob('*.generating.*')))
    def test_new_import_tracking_alias_stays_dismissed_and_restored_url_is_not_duplicated(self):
        from app import job_search
        job_dismissal.change(1,True);response=Mock();response.json.return_value={'jobs':[{'title':'IT Manager','company_name':'Example','candidate_required_location':'USA','url':'https://employer.example/jobs/one?utm_campaign=new','description':DESCRIPTION,'salary':'$100,000 - $125,000'}]}
        with patch.object(job_search,'SessionLocal',self.sessions),patch.object(job_search.requests,'get',return_value=response),patch.object(job_search,'load_rules',return_value={'minimum_annual_salary':70000}):
            self.assertEqual(job_search.import_jobs(),(1,0));job_dismissal.change(1,False);self.assertEqual(job_search.import_jobs(),(1,0))
        self.assertIsNone(self.job().dismissed_at)
        with self.engine.connect() as db:self.assertEqual(db.execute(text('SELECT COUNT(*) FROM jobs')).scalar(),5)
    def test_dismissal_between_import_read_and_insert_inherits_fresh_state(self):
        candidate=Job(title='IT Manager',company='Example',location='Charleston, SC',url='https://syndicated.example/new-one',status='New')
        with self.sessions() as db:
            cached=db.get(Job,1)
            self.assertIsNone(job_dismissal.matching_imported_job(db,candidate))
            job_dismissal.change(1,True)
            self.assertIsNone(cached.dismissed_at)
            db.add(candidate);db.commit();self.assertTrue(candidate.dismissed_at)
    def test_import_committed_before_dismissal_is_hidden_with_its_duplicate(self):
        with self.sessions() as db:
            alias=Job(title='IT Manager',company='Example',location='Charleston, SC',url='https://syndicated.example/earlier',status='New');db.add(alias);db.commit();id=alias.id
        job_dismissal.change(1,True);self.assertTrue(self.job(id).dismissed_at)
    def test_dismissed_automatic_candidate_is_not_queued(self):
        job_dismissal.change(2,True);self.assertEqual(queue.auto_enqueue(),0)
    def test_distinct_requisition_on_same_provider_is_not_dismissed(self):
        job_dismissal.change(1,True)
        self.assertTrue(self.job(3).dismissed_at)
        self.assertIsNone(self.job(4).dismissed_at)
        with self.sessions() as db:
            candidate=SimpleNamespace(title='IT Manager',company='Example',location='Charleston, SC',url='https://employer.example/jobs/new-requisition')
            self.assertIsNone(job_dismissal.matching_dismissed(db,candidate))
    def test_missing_job_and_restore_are_read_only_errors(self):
        before=self.history();self.assertEqual(self.client.post('/jobs/999999/not-interested').status_code,404);self.assertEqual(self.client.post('/jobs/999999/restore').status_code,404);self.assertEqual(self.history(),before)


    def test_cached_matching_selection_is_checked_again_before_model_call(self):
        cached={'id':1,'title':'IT Manager','dismissal_revision':0}
        def candidates(limit):job_dismissal.change(1,True);return [cached]
        with patch('sys.argv',['ai_matcher','--limit','1','--run']),patch.object(ai_matcher,'SessionLocal',self.sessions),patch.object(ai_matcher,'get_jobs',side_effect=candidates),patch.object(ai_matcher,'backup_database'),patch.object(ai_matcher,'evaluate') as model:
            ai_matcher.main();model.assert_not_called()
    def test_dismissed_resume_task_never_calls_model_or_changes_existing_history(self):
        old_md,old_pdf=self.old_resume();job_dismissal.change(1,True)
        with patch.object(resume_tasks,'SessionLocal',self.sessions),patch.object(resume_history,'engine',self.engine),patch.object(resume_lock,'LOCK_DIR',self.root/'resume_locks'),patch.object(resume_tasks,'generate_resume') as model:
            resume_tasks._generate(1);model.assert_not_called()
        with self.engine.connect() as db:self.assertEqual(db.execute(text('SELECT id,status FROM resume_history')).all(),[(8,'completed')])
        self.assertEqual(old_pdf.read_bytes(),b'Original PDF')


class DismissalMigrationTests(unittest.TestCase):
    def make_engine(self):
        engine=create_engine('sqlite://')
        with engine.begin() as db:
            db.exec_driver_sql('CREATE TABLE jobs(id INTEGER PRIMARY KEY,title TEXT,url TEXT UNIQUE,match_score REAL,status TEXT)')
            db.exec_driver_sql("INSERT INTO jobs VALUES(1,'Keep','https://example.com/job',92,'Applied')")
        return engine
    def test_safe_additive_migration_preserves_rows_indexes_and_is_idempotent(self):
        engine=self.make_engine()
        with engine.connect() as db:before=db.execute(text('SELECT * FROM jobs')).all();indexes=db.exec_driver_sql('PRAGMA index_list(jobs)').all()
        with patch.object(job_dismissal,'backup_database') as backup:
            self.assertTrue(job_dismissal.migrate(engine));self.assertFalse(job_dismissal.migrate(engine));backup.assert_called_once()
        with engine.connect() as db:
            self.assertEqual(db.execute(text('SELECT id,title,url,match_score,status FROM jobs')).all(),before);self.assertEqual(db.exec_driver_sql('PRAGMA index_list(jobs)').all(),indexes)
            self.assertEqual(db.execute(text('SELECT dismissed_at,dismissal_revision FROM jobs')).one(),(None,0));self.assertEqual(db.exec_driver_sql('PRAGMA integrity_check').scalar(),'ok')
        engine.dispose()
    def test_failed_migration_rolls_back_partial_schema_changes(self):
        engine=self.make_engine()
        def fail(connection,cursor,statement,parameters,context,executemany):
            if 'ADD COLUMN dismissal_revision' in statement:raise RuntimeError('Injected migration failure')
        event.listen(engine,'before_cursor_execute',fail)
        with patch.object(job_dismissal,'backup_database'),self.assertRaises(RuntimeError):job_dismissal.migrate(engine)
        event.remove(engine,'before_cursor_execute',fail)
        self.assertNotIn('dismissed_at',{column['name'] for column in inspect(engine).get_columns('jobs')})
        with engine.connect() as db:self.assertEqual(db.execute(text('SELECT COUNT(*) FROM jobs')).scalar(),1)
        engine.dispose()
