"""Phase 2B tests: isolated SQLite, local browser fixtures, mocked model calls; no employer/email traffic."""
import copy,json,sqlite3,threading,time,unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch,Mock
from zipfile import ZipFile
from xml.etree import ElementTree
from sqlalchemy import create_engine,text,inspect
from sqlalchemy.orm import sessionmaker
from fastapi.testclient import TestClient
from pypdf import PdfReader
from app import application_autonomy as au,cover_letters as cl,application_automation as a,application_compatibility as c,main
from app.application_browser import profile
from app.resume_source import parse_profile,render_resume
from app.models import Base,Job
import test_application_queue as qfixture
import test_application_automation as phase1_browser_tests

ROOT=Path(__file__).resolve().parents[1]
class Phase2BTests(unittest.TestCase):
    def setUp(self):
        self.tmp=TemporaryDirectory(dir=ROOT/'logs');self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name)
        self.engine=create_engine('sqlite:///'+str(self.root/'db.sqlite'),connect_args={'check_same_thread':False});self.addCleanup(self.engine.dispose)
        self.sessions=sessionmaker(bind=self.engine);Base.metadata.create_all(self.engine)
        self.profile=self.root/'profile.md';self.profile.write_text(qfixture.PROFILE)
        for mod,key,val in [(a,'engine',self.engine),(a,'ROOT',self.root),(a,'PROFILE',self.profile),(a,'ARTIFACTS',self.root/'artifacts'),(c,'engine',self.engine),(au,'engine',self.engine),(au,'SessionLocal',self.sessions),(cl,'engine',self.engine),(cl,'ROOT',self.root),(cl,'DIRECTORY',self.root/'covers')]:
            p=patch.object(mod,key,val);p.start();self.addCleanup(p.stop)
        for mod in [a,c]:
            p=patch.object(mod,'backup_database',return_value='fixture backup');p.start();self.addCleanup(p.stop)
        p=patch('app.backups.backup_database',return_value='fixture backup');p.start();self.addCleanup(p.stop)
        with self.engine.begin() as db:
            db.exec_driver_sql('CREATE TABLE application_approvals(job_id INTEGER,decision TEXT)')
            db.exec_driver_sql('CREATE TABLE application_exception_approvals(job_id INTEGER,exception_type TEXT,decision TEXT)')
            db.exec_driver_sql('CREATE TABLE application_history(id INTEGER PRIMARY KEY,job_id INTEGER,company TEXT,status TEXT,application_url TEXT,submitted_at TEXT,confirmation TEXT)')
            db.exec_driver_sql('CREATE TABLE resume_history(id INTEGER PRIMARY KEY,job_id INTEGER,status TEXT,pdf_path TEXT,markdown_path TEXT)')
            db.exec_driver_sql("INSERT INTO application_history VALUES(1,99,'Historical Employer','submitted','https://history.example/jobs/old','2026-10-01','Preserve original confirmation')")
        self.description=qfixture.DESCRIPTION+' Lead an eight-person team. Oversee procurement, vendor relationships and infrastructure projects. Automate systems administration with PowerShell.'
        with self.sessions() as db:
            for id in range(1,7):db.add(Job(id=id,company='Fixture Company '+str(id),title='IT Infrastructure Manager',category='IT Management',location='Charleston, SC',salary_min=100000,salary_max=150000,match_score=95-id,url=f'https://jobs.lever.co/fixture/{id}',description=self.description,status='New'))
            db.commit()
        self.resumes=self.root/'resumes';self.resumes.mkdir();self.md=self.resumes/'sample.md';self.pdf=self.resumes/'sample.pdf';self.pdf.write_bytes(b'%PDF-1.4 source fixture')
        source=parse_profile(qfixture.PROFILE);self.md.write_text(render_resume(source,{'selected_ids':list(source['facts'])}))
        with self.engine.begin() as db:
            for id in range(1,7):db.execute(text("INSERT INTO resume_history VALUES(:id,:id,'completed',:pdf,:md)"),dict(id=id,pdf=str(self.pdf),md=str(self.md)))
        a.migrate();c.migrate();au.migrate();cl.migrate();self.client=TestClient(main.app)
    def enabled(self,**kwargs):
        s=au.settings();s.update(kwargs);au.save_settings(s,s['revision']);return au.settings()
    def job(self,id=1):
        with self.engine.connect() as db:return dict(db.execute(text('SELECT * FROM jobs WHERE id=:id'),{'id':id}).mappings().one())
    def plan(self):
        ctx=cl.context(1);return ctx,cl.deterministic_plan(ctx)
    def publish(self):
        ctx,plan=self.plan();return cl.publish(ctx,cl.render(ctx,plan),plan)
    def test_secure_defaults_and_persistent_setting(self):
        s=au.settings();self.assertFalse(s['compatibility_enabled']);self.assertFalse(s['preparation_enabled']);self.assertTrue(s['cover_letters_enabled'])
        self.enabled(compatibility_enabled=True,preparation_enabled=True)
        with sqlite3.connect(self.root/'db.sqlite') as d:values=json.loads(d.execute('select settings_json from application_autonomy_settings').fetchone()[0])
        self.assertTrue(values['compatibility_enabled']);self.assertTrue(values['preparation_enabled'])
    def test_stale_settings_rejected_without_overwrite(self):
        original=au.settings();self.enabled(compatibility_enabled=True)
        with self.assertRaises(ValueError):au.save_settings(original,original['revision'])
        self.assertTrue(au.settings()['compatibility_enabled'])
    def test_invalid_limits_roll_back_all_settings(self):
        before=au.settings();changed=dict(before,compatibility_enabled=True,daily_inspection_budget=100)
        with self.assertRaises(ValueError):au.save_settings(changed,before['revision'])
        self.assertEqual(before,au.settings())
    def test_pause_cancels_active_batch_and_disables_setting(self):
        self.enabled(compatibility_enabled=True);batch=c.enqueue([1],True);au.pause_checks()
        self.assertFalse(au.settings()['compatibility_enabled']);self.assertTrue(c.is_cancelled(batch['batch_id']))
    def test_cross_origin_settings_and_pause_are_rejected(self):
        for path in ('/application-autonomy/settings','/application-autonomy/pause','/application-autonomy/run'):
            self.assertEqual(self.client.post(path,headers={'Origin':'https://evil.example'}).status_code,403)
    def test_same_origin_pause_needs_no_checkbox(self):
        self.enabled(compatibility_enabled=True)
        self.assertEqual(self.client.post('/application-autonomy/pause',follow_redirects=False).status_code,303)
        self.assertFalse(au.settings()['compatibility_enabled'])
    def test_daily_budget_and_duplicate_source_prevention(self):
        self.enabled(daily_cover_budget=1);self.assertIsNotNone(au.reserve('cover',self.job(1)))
        self.assertIsNone(au.reserve('cover',self.job(1)));self.assertIsNone(au.reserve('cover',self.job(2)))
    def test_disabled_setting_cannot_reserve_task(self):
        self.assertIsNone(au.reserve('inspection',self.job()));self.assertIsNone(au.reserve('preparation',self.job()))
    def test_changed_source_creates_new_version_but_preserves_old_task(self):
        task=au.reserve('cover',self.job());au.finish(task,'SOURCE_TEST')
        with self.engine.begin() as db:db.execute(text("UPDATE jobs SET description=description||' New network project.' WHERE id=1"))
        self.assertIsNotNone(au.reserve('cover',self.job()))
    def test_dismissed_expired_low_score_salary_and_rejection_excluded(self):
        statements=["UPDATE jobs SET dismissed_at='2026-10-29' WHERE id=2","UPDATE jobs SET status='Expired' WHERE id=3","UPDATE jobs SET match_score=20 WHERE id=4","UPDATE jobs SET salary_max=40000 WHERE id=5","INSERT INTO application_exception_approvals VALUES(6,'salary','rejected')"]
        with self.engine.begin() as db:
            for stmt in statements:db.exec_driver_sql(stmt)
        self.assertEqual([j['id'] for j in au.eligible()],[1])
    def test_unknown_salary_needs_existing_exception_not_new_auto_approval(self):
        with self.engine.begin() as db:db.exec_driver_sql('UPDATE jobs SET salary_min=NULL WHERE id=1')
        self.assertNotIn(1,[j['id'] for j in au.eligible()])
        with self.engine.begin() as db:db.exec_driver_sql("INSERT INTO application_exception_approvals VALUES(1,'salary','approved')")
        self.assertIn(1,[j['id'] for j in au.eligible()])
    def test_location_requires_existing_approval(self):
        with self.engine.begin() as db:db.exec_driver_sql("UPDATE jobs SET location='Worldwide' WHERE id=1")
        self.assertNotIn(1,[j['id'] for j in au.eligible()])
        with self.engine.begin() as db:db.exec_driver_sql("INSERT INTO application_exception_approvals VALUES(1,'location','approved')")
        self.assertIn(1,[j['id'] for j in au.eligible()])
    def test_submitted_application_evidence_blocks_automatic_preparation(self):
        with self.engine.begin() as db:db.exec_driver_sql("INSERT INTO application_history VALUES(2,1,'Fixture','submitted','https://jobs.lever.co/fixture/1','2026-10-28','original')")
        self.assertNotIn(1,[j['id'] for j in au.eligible()])
    def test_model_unknown_or_invented_fact_is_rejected(self):
        ctx,plan=self.plan();plan['fact_ids'][0]='I invented a degree'
        with self.assertRaises(ValueError):cl.validate_plan(plan,ctx)
    def test_invalid_job_requirement_link_is_rejected(self):
        ctx,plan=self.plan();plan['requirements'][0]['requirement_id']='not in job description'
        with self.assertRaises(ValueError):cl.validate_plan(plan,ctx)
    def test_plan_requires_professional_accomplishments_and_links(self):
        ctx,plan=self.plan();plan['requirements'][0]['evidence_ids']=[]
        with self.assertRaises(ValueError):cl.validate_plan(plan,ctx)
    def test_letters_are_job_specific_grounded_and_target_length(self):
        ctx,plan=self.plan();content=cl.render(ctx,plan)
        self.assertTrue(250<=len(content.split())<=350);self.assertIn('Fixture Company 1',content);self.assertIn('IT Infrastructure Manager',content)
        for id in plan['fact_ids']:self.assertIn(cl.fact_sentence(ctx['facts'][id]['text']),content)
        self.assertNotIn('lawsuit',content.lower());self.assertNotIn('termination',content.lower())
        for r in plan['requirements']:self.assertIn(' '.join(ctx['requirements'][r['requirement_id']]['text'].split()[:18]).rstrip('.;:'),content)
    def test_employer_attribution_and_dates_are_exact_source(self):
        ctx,plan=self.plan();content=cl.render(ctx,plan)
        for id in plan['fact_ids']:
            f=ctx['facts'][id]
            if f['kind']=='experience':
                role=next(r for r in ctx['source']['roles'] if r['id']==f['scope'])
                self.assertIn(role['employer']+' ('+role['dates']+')',content)
    def test_freeform_model_claim_cannot_publish_as_ready(self):
        ctx,plan=self.plan()
        with self.assertRaises(ValueError):cl.publish(ctx,cl.render(ctx,plan)+' I hold a doctorate.',plan)
        self.assertEqual(cl.history(),[])
    def test_pdf_selectable_single_page_and_docx_editable(self):
        row=cl.get(self.publish());pdf=PdfReader(row['pdf_path']);self.assertEqual(len(pdf.pages),1);self.assertIn('Dear Hiring Team',pdf.pages[0].extract_text())
        with ZipFile(row['docx_path']) as z:
            xml=z.read('word/document.xml');ElementTree.fromstring(xml);self.assertIn(b'Dear Hiring Team',xml);self.assertNotIn('vbaProject.bin',z.namelist())
        self.assertEqual(Path(row['pdf_path']).stat().st_mode&0o777,0o600)
    def test_no_overwrites_regeneration_is_append_only(self):
        first=self.publish();old=cl.get(first);data=Path(old['pdf_path']).read_bytes()
        second=self.publish();self.assertNotEqual(old['pdf_path'],cl.get(second)['pdf_path']);self.assertEqual(Path(old['pdf_path']).read_bytes(),data)
        with self.assertRaises(Exception):
            with self.engine.begin() as db:db.execute(text('DELETE FROM cover_letter_records WHERE id=:id'),{'id':first})
    def test_changed_job_requires_new_source_and_blocks_stale_publish(self):
        ctx,plan=self.plan()
        with self.engine.begin() as db:db.exec_driver_sql("UPDATE jobs SET description=description||' Additional routing and network duties.' WHERE id=1")
        with self.assertRaises(ValueError):cl.publish(ctx,cl.render(ctx,plan),plan)
    def test_changed_resume_invalidates_cached_letter(self):
        id=self.publish();before=cl.get(id)['source_hash'];self.md.write_text(self.md.read_text()+'\nChanged formatting\n')
        self.assertNotEqual(before,cl.context(1)['source_hash'])
    def test_dismissal_prevents_new_letters(self):
        with self.engine.begin() as db:db.exec_driver_sql("UPDATE jobs SET dismissed_at='today' WHERE id=1")
        with self.assertRaises(ValueError):cl.context(1)
    def test_unverified_edits_keep_history_and_cannot_attach(self):
        first=self.publish();original=cl.get(first);new=cl.edit(first,original['content']+' Additional user draft text.')
        self.assertEqual(cl.get(new)['status'],'requires_correction');self.assertEqual(cl.get(first)['status'],'ready')
        appid=a.create(1);self.assertFalse(cl.attach(appid));self.assertFalse(a.detail(appid)['application']['cover_letter_path'])
    def test_generated_grounded_letter_attaches_locally(self):
        id=self.publish();appid=a.create(1);self.assertTrue(cl.attach(appid));row=a.detail(appid)['application']
        self.assertTrue(Path(row['cover_letter_path']).is_file());self.assertEqual(row['cover_profile_sha256'],cl.get(id)['profile_sha256'])
        with self.engine.connect() as db:self.assertEqual(db.execute(text("SELECT count(*) FROM application_history WHERE status='submitted'")).scalar(),1)
    def test_modified_file_is_not_attached_or_downloaded(self):
        id=self.publish();Path(cl.get(id)['pdf_path']).write_bytes(b'modified')
        with self.assertRaises(ValueError):cl.attach(a.create(1))
        self.assertEqual(self.client.get(f'/application-autonomy/covers/{id}/pdf').status_code,404)
    def test_cover_preview_and_downloads_no_submission_control(self):
        id=self.publish()
        for part in ('','/pdf','/docx'):self.assertEqual(self.client.get(f'/application-autonomy/covers/{id}'+part).status_code,200)
        self.assertEqual(self.client.post('/application-autonomy/submit').status_code,404)
    def test_model_invalid_output_falls_back_to_exact_source_selection(self):
        with patch.object(cl,'select_plan',side_effect=ValueError('Unverified output')):id=cl.generate(1)
        self.assertEqual(cl.get(id)['status'],'ready')
    def test_model_busy_does_not_start_or_override_other_model_work(self):
        from app.workload_lock import ModelWorkloadBusy
        with patch.object(cl,'select_plan',side_effect=ModelWorkloadBusy('busy')):
            with self.assertRaises(ModelWorkloadBusy):cl.generate(1)
        self.assertEqual(cl.history(),[])
    def test_current_cover_reused_without_model_call(self):
        id=self.publish()
        with patch.object(cl,'select_plan') as model:self.assertEqual(cl.generate(1),id);model.assert_not_called()
    def test_private_circumstances_excluded_from_edits(self):
        id=self.publish()
        with self.assertRaises(ValueError):cl.edit(id,'My lawsuit and termination. '+cl.get(id)['content'])
    def test_schema_idempotent_and_original_history_preserved(self):
        self.assertFalse(au.migrate());self.assertFalse(cl.migrate());self.publish()
        with self.engine.connect() as db:
            self.assertEqual(db.execute(text('SELECT confirmation FROM application_history WHERE id=1')).scalar(),'Preserve original confirmation')
            self.assertEqual(db.execute(text('SELECT count(*) FROM resume_history')).scalar(),6)
            self.assertEqual(db.execute(text('SELECT count(*) FROM jobs')).scalar(),6)
    def test_migration_collision_rolls_back(self):
        other=create_engine('sqlite:///'+str(self.root/'collision.sqlite'))
        try:
            with other.begin() as db:db.exec_driver_sql('CREATE TABLE application_autonomy_events(original TEXT)')
            with patch.object(au,'engine',other):
                with self.assertRaises(Exception):au.migrate()
            self.assertNotIn('application_autonomy_settings',inspect(other).get_table_names())
        finally:other.dispose()
    def test_worker_env_does_not_inherit_smtp_or_debug_secrets(self):
        with patch.dict('os.environ',{'SMTP_PASSWORD':'do-not-copy','DEBUG':'pw:api','PWDEBUG':'1'}):
            env=au.worker_env();self.assertNotIn('SMTP_PASSWORD',env);self.assertNotIn('DEBUG',env);self.assertNotIn('PWDEBUG',env)
    def test_task_timeout_stops_process_and_records_safe_error(self):
        self.enabled(preparation_enabled=True);task=au.reserve('preparation',self.job());process=Mock();process.poll.return_value=None
        with patch.object(au.subprocess,'Popen',return_value=process),patch.object(c,'stop_process') as stop:
            au.run_task(task,timeout=-1);stop.assert_called()
        with self.engine.connect() as db:row=db.execute(text('SELECT status,code FROM application_autonomy_tasks WHERE id=:id'),{'id':task}).one()
        self.assertEqual(row,('failed','LOCAL_TASK_TIMEOUT_NO_AUTOMATIC_RETRY'))
    def test_disabled_settings_never_launch_browser_or_model(self):
        self.enabled(cover_letters_enabled=False)
        with patch.object(c,'enqueue') as browser,patch.object(au,'run_task') as task:au.run();browser.assert_not_called();task.assert_not_called()
    def test_restricted_site_not_automatically_retried_after_source_change(self):
        self.enabled(compatibility_enabled=True,cover_letters_enabled=False)
        batch=c.enqueue([1],True);id=batch['inspection_ids'][0];c.claim(id);c.finish(id,{'score':None,'error':'ROBOTS_DENIED'})
        with self.engine.begin() as db:db.execute(text("UPDATE compatibility_batches SET state='completed'"));db.exec_driver_sql("UPDATE jobs SET description=description||' Changed job' WHERE id=1")
        with patch.object(au,'eligible',return_value=[self.job()]),patch.object(c,'enqueue') as enqueue:au.run();enqueue.assert_not_called()
    def test_daily_summary_counts_actual_artifacts_not_requests(self):
        task=au.reserve('cover',self.job());au.finish(task,'FAILED','failed')
        self.assertEqual(au.snapshot()['counts']['cover'],0);self.assertEqual(au.snapshot()['counts']['attention'],1);self.publish();self.assertEqual(au.snapshot()['counts']['cover'],1);self.assertEqual(au.snapshot()['counts']['attention'],0)
    def test_compatibility_uncertainty_does_not_block_local_cover_generation(self):
        batch=c.enqueue([1],True);c.claim(batch['inspection_ids'][0]);c.finish(batch['inspection_ids'][0],{'score':None,'error':'LAYOUT_UNKNOWN'})
        with self.assertRaises(ValueError):
            with self.engine.connect() as db:a.job_ready(db,1)
        self.assertIsNotNone(cl.context(1))

    def test_new_eligible_jobs_are_checked_in_priority_order_and_bounded(self):
        self.enabled(compatibility_enabled=True,cover_letters_enabled=False,batch_size=2,daily_inspection_budget=2)
        order=[]
        def run(batch):
            with self.engine.connect() as db:ids=list(db.execute(text('SELECT id,job_id FROM compatibility_inspections WHERE batch_id=:batch'),{'batch':batch}))
            for id,job in ids:
                order.append(job);c.claim(id);c.finish(id,{'score':90,'platform':'Lever'})
            with self.engine.begin() as db:db.execute(text("UPDATE compatibility_batches SET state='completed' WHERE id=:batch"),{'batch':batch})
        with patch.object(c,'run_batch',side_effect=run):au.run()
        self.assertEqual(order,[1,2]);self.assertEqual(au.snapshot()['counts']['inspection'],2)
    def test_recent_result_reused_without_network_or_budget_consumption(self):
        self.enabled(compatibility_enabled=True,cover_letters_enabled=False)
        batch=c.enqueue([1],True);id=batch['inspection_ids'][0];c.claim(id);c.finish(id,{'score':95,'platform':'Lever'})
        with self.engine.begin() as db:db.execute(text("UPDATE compatibility_batches SET state='completed'"))
        with patch.object(au,'eligible',return_value=[self.job()]),patch.object(c,'enqueue') as enqueue:au.run();enqueue.assert_not_called()
        with self.engine.connect() as db:self.assertEqual(db.execute(text('SELECT count(*) FROM application_autonomy_tasks')).scalar(),0)
    def test_pause_before_worker_performs_no_preparation(self):
        self.enabled(preparation_enabled=True);task=au.reserve('preparation',self.job());self.enabled(preparation_enabled=False)
        with patch.object(a,'worker') as browser:au.perform(task);browser.assert_not_called()
        with self.engine.connect() as db:self.assertEqual(db.execute(text('SELECT status FROM application_autonomy_tasks WHERE id=:id'),{'id':task}).scalar(),'skipped')
    def test_dismissal_between_reservation_and_execution_prevents_work(self):
        task=au.reserve('cover',self.job())
        with self.engine.begin() as db:db.exec_driver_sql("UPDATE jobs SET dismissed_at='today' WHERE id=1")
        with patch.object(cl,'generate') as generate:au.perform(task);generate.assert_not_called()
    def test_settings_audit_is_append_only_and_records_known_actor(self):
        self.enabled(compatibility_enabled=True)
        with self.engine.connect() as db:row=db.execute(text('SELECT * FROM application_autonomy_setting_history ORDER BY id DESC LIMIT 1')).mappings().one()
        self.assertTrue(json.loads(row['after_json'])['compatibility_enabled']);self.assertIn('not authenticated browser identity',row['actor'])
        with self.assertRaises(Exception):
            with self.engine.begin() as db:db.exec_driver_sql('DELETE FROM application_autonomy_setting_history')
    def test_compatibility_and_local_documents_do_not_create_submission_events(self):
        batch=c.enqueue([1],True);c.claim(batch['inspection_ids'][0]);c.finish(batch['inspection_ids'][0],{'score':95});self.publish()
        from app.weekly_reports import build_report
        with self.engine.connect() as db:preparation=a.weekly_activity(db)
        snapshot={'preparation':preparation,'jobs':[],'resumes':[]}
        from datetime import datetime,timezone
        report=build_report(snapshot,'2026-10-26','2026-11-01',datetime(2026,10,29,tzinfo=timezone.utc))
        self.assertEqual(report['summary']['applications_submitted'],0)

    def test_scheduled_background_work_survives_search_oneshot_without_new_timer(self):
        with patch.object(au.subprocess,'run',return_value=Mock(returncode=0)) as launch:
            self.assertTrue(au.launch())
        args=launch.call_args.args[0]
        self.assertIn('/usr/bin/systemd-run',args);self.assertIn('--property=RuntimeMaxSec=960',args)
        self.assertIn('--unit=ai-job-agent-local-automation',args);self.assertNotIn('--on-calendar',str(args));self.assertIn('-i',args)

    def test_delayed_readiness_failure_cannot_change_different_job_with_same_id(self):
        appid=a.create(1)
        def escaped_worker(id):
            with self.engine.begin() as db:db.execute(text("UPDATE browser_applications SET job_id=2,application_key='https://jobs.lever.co/fixture/2',state='Manual Application Required' WHERE id=:id"),{'id':id})
            raise ValueError('readiness changed')
        class ImmediateThread:
            def __init__(self,target,**kwargs):self.target=target
            def start(self):self.target()
        with patch.object(a,'worker',side_effect=escaped_worker),patch.object(a.threading,'Thread',ImmediateThread):a.launch(appid,True)
        self.assertEqual(a.detail(appid)['application']['state'],'Manual Application Required')

class FieldRecognitionTests(unittest.TestCase):
    def test_common_questions_map_to_explicit_answers(self):
        for label,key in [('What are your salary expectations?','salary_expectation'),('Will you now or in the future require visa sponsorship?','sponsorship'),('Current company','employment.0.employer'),('Current location','city'),('Upload cover letter','cover_letter')]:
            self.assertEqual(profile.field_key({'label':label})[0],key)
    def test_sensitive_question_overrides_yes_no_and_autocomplete(self):
        key,reason=profile.field_key({'label':'Yes','question':'Do you consent to a background check?','autocomplete':'name','type':'radio'})
        self.assertIsNone(key);self.assertIn('Sensitive',reason)
    def test_salary_and_sponsorship_have_no_inferred_answer(self):
        source=profile.catalog(qfixture.PROFILE)
        for key in ('salary_expectation','sponsorship','work_authorization','relocation'):
            value,reason=profile.resolve(key,source,{})
            self.assertIsNone(value);self.assertIn('missing',reason)
    def test_employment_months_are_not_invented(self):
        source=profile.catalog(qfixture.PROFILE);self.assertIsNone(profile.resolve('employment.0.start_date',source,{})[0])

# Additional tests use the Phase 1 real-browser loopback fixture lifecycle, without
# inheriting its tests (keeps the regression count meaningful).
class ConditionalBrowserTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):phase1_browser_tests.BrowserPreparationTests.setUpClass.__func__(cls)
    @classmethod
    def tearDownClass(cls):phase1_browser_tests.BrowserPreparationTests.tearDownClass.__func__(cls)
    def setUp(self):phase1_browser_tests.BrowserPreparationTests.setUp(self)
    def run_page(self,*args,**kwargs):return phase1_browser_tests.BrowserPreparationTests.run_page(self,*args,**kwargs)
    def test_radio_question_legend_with_exact_saved_answer_label(self):
        html=self.greenhouse.replace('</form>','<fieldset><legend>Will you now or in the future require visa sponsorship?</legend><label>No<input type="radio" name="custom_sponsor" value="0" required></label><label>Yes<input type="radio" name="custom_sponsor" value="1" required></label></fieldset></form>')
        answers=copy.deepcopy(self.answers);answers['sponsorship']=dict(value='No',authorized=1,profile_sha256=self.source['sha256'])
        result=self.run_page(html,answers=answers);self.assertEqual(result['state'],'Awaiting Final Approval');self.assertIn('sponsorship',[r['field'] for r in result['filled']]);self.assertFalse(any(method!='GET' for method,_ in self.requests))
    def test_conditional_required_field_exposed_offline_is_flagged(self):
        html=self.greenhouse.replace('</form>','<label id="conditional" hidden>Special qualification<input name="unknown_custom" required></label><script>document.querySelector("input[name=email]").addEventListener("input",()=>document.querySelector("#conditional").hidden=false)</script></form>')
        result=self.run_page(html);self.assertEqual(result['state'],'Awaiting User Information');self.assertFalse(any(method!='GET' for method,_ in self.requests))
    def test_saved_salary_dropdown_uses_exact_option_without_guessing(self):
        html=self.greenhouse.replace('</form>','<label>What are your salary expectations?<select name="unknown_salary" required><option value="">Select</option><option value="custom">$110,000</option></select></label></form>')
        answers=copy.deepcopy(self.answers);answers['salary_expectation']=dict(value='$110,000',authorized=1,profile_sha256=self.source['sha256'])
        result=self.run_page(html,answers=answers);self.assertEqual(result['state'],'Awaiting Final Approval');self.assertIn('salary_expectation',[r['field'] for r in result['filled']])
