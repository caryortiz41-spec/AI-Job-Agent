"""Canonical exception decisions: atomic notes, rejection protection and audit continuity."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch,Mock
from uuid import uuid4
import sqlite3,unittest
from bs4 import BeautifulSoup
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from fastapi.testclient import TestClient
from app import application_exception_approvals as e,main
from app.models import Base,Job

ROOT=Path(__file__).resolve().parents[1]
RULES={'minimum_annual_salary':70000,'approved_categories':['IT Management','IT Support','Needs Review']}
SCHEMA='''CREATE TABLE application_exception_approvals(id INTEGER PRIMARY KEY AUTOINCREMENT,job_id INTEGER NOT NULL,
exception_type TEXT NOT NULL CHECK(exception_type IN ('salary','location','category')),
decision TEXT NOT NULL DEFAULT 'pending' CHECK(decision IN ('pending','approved','rejected')),reason TEXT,decided_at TEXT,
created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,UNIQUE(job_id,exception_type))'''

class ExceptionReviewTests(unittest.TestCase):
    def setUp(self):
        self.tmp=TemporaryDirectory(dir=ROOT/'logs');self.addCleanup(self.tmp.cleanup);self.path=Path(self.tmp.name)/'test.db'
        self.engine=create_engine('sqlite:///'+str(self.path),connect_args={'check_same_thread':False});self.addCleanup(self.engine.dispose)
        Base.metadata.create_all(self.engine);self.sessions=sessionmaker(bind=self.engine)
        with self.sessions() as db:
            db.add(Job(id=1,title='IT Manager',company='Fixture employer',location='Remote',category='Needs Review',salary_min=None,salary_max=None,status='New',match_score=90,url='https://example.test/jobs/123'))
            db.commit()
        with sqlite3.connect(self.path) as db:db.execute(SCHEMA)
        for module,key,value in [(e,'DATABASE_PATH',self.path),(e,'backup_database',Mock(return_value='fixture backup')),(e,'load_rules',lambda:RULES),(main,'SessionLocal',self.sessions)]:
            patcher=patch.object(module,key,value);patcher.start();self.addCleanup(patcher.stop)
        e.migrate();self.client=TestClient(main.app)
    def model(self):
        with sqlite3.connect(self.path) as db:return e.review_model(e.load_job(db,1),e.records(db,1))
    def values(self):
        with sqlite3.connect(self.path) as db:return e.records(db,1)
    def count(self,table):
        with sqlite3.connect(self.path) as db:return db.execute('SELECT count(*) FROM '+table).fetchone()[0]
    def save(self,action='approve_all',notes=None,model=None,request_id=None,confirm=False,selected=None):
        model=model or self.model();notes=notes if notes is not None else {key:self.values().get(key,{}).get('reason') or '' for key in e.VALID_TYPES}
        return e.save_review(1,action,notes,model['version'],request_id or uuid4().hex,confirm,_single=selected)
    def form(self,action='approve_all',**changes):
        model=self.model();data={'action':action,'version':model['version'],'request_id':model['request_id'],**{'note_'+key:self.values().get(key,{}).get('reason') or '' for key in e.VALID_TYPES}}
        data.update(changes);return data
    def test_bulk_approval_and_all_notes_are_atomic(self):
        notes={'salary':'Confirm compensation','location':'US location reviewed','category':'Transferable IT skills'}
        self.assertEqual(self.save(notes=notes)['changed'],3)
        self.assertEqual(e.get_exception_approvals(1),dict.fromkeys(e.VALID_TYPES,'approved'))
        self.assertEqual({key:row['reason'] for key,row in self.values().items()},notes)
        self.assertEqual(self.count('application_exception_audit'),3)
    def test_optional_notes_can_be_empty(self):
        self.save(notes=dict.fromkeys(e.VALID_TYPES,''))
        self.assertTrue(all(row['reason'] is None for row in self.values().values()))
    def test_existing_decisions_notes_and_actor_load(self):
        e.set_exception_approval(1,'salary','approved','Previously reviewed')
        html=self.client.get('/jobs/1');self.assertEqual(html.status_code,200)
        page=BeautifulSoup(html.text,'html.parser');self.assertEqual(page.select_one('#exception-note-salary').text,'Previously reviewed')
        self.assertIn('Approved',page.select_one('#exception-review').text);self.assertIn('Local API / OS account',html.text)
    def test_single_form_and_primary_accessible_button(self):
        page=BeautifulSoup(self.client.get('/jobs/1').text,'html.parser');section=page.select_one('#exception-review')
        self.assertEqual(len(section.find_all('form')),1);self.assertEqual(len(section.find_all('textarea')),3)
        self.assertEqual(section.find('button',{'value':'approve_all'}).text,'Approve All Exceptions')
        for kind in e.VALID_TYPES:self.assertIsNotNone(section.find('label',{'for':'exception-note-'+kind}))
    def test_no_exceptions_clearly_indicated_and_bulk_disabled(self):
        with self.sessions() as db:
            job=db.get(Job,1);job.location='Charleston, SC';job.category='IT Management';job.salary_min=90000;job.salary_max=110000;db.commit()
        page=BeautifulSoup(self.client.get('/jobs/1').text,'html.parser');section=page.select_one('#exception-review')
        self.assertIn('No approval is needed',section.text);self.assertTrue(section.find('button',{'value':'approve_all'}).has_attr('disabled'))
        self.assertEqual(self.save()['changed'],0);self.assertEqual(self.count('application_exception_approvals'),0)
    def test_individual_rejection_does_not_approve_other_categories(self):
        self.save('reject',notes={'salary':'Not acceptable','location':'Location note','category':''},selected='salary')
        self.assertEqual(self.values()['salary']['decision'],'rejected');self.assertEqual(self.values()['location']['decision'],'pending')
        self.assertNotIn('category',self.values())
    def test_bulk_cannot_silently_override_rejection(self):
        e.set_exception_approval(1,'salary','rejected','Previously rejected');before=self.values();count=self.count('application_exception_audit')
        with self.assertRaises(e.ReviewConflict):self.save()
        self.assertEqual(self.values(),before);self.assertEqual(self.count('application_exception_audit'),count)
        page=BeautifulSoup(self.client.get('/jobs/1').text,'html.parser');checkbox=page.select_one('input[name=confirm_rejections]')
        self.assertIsNotNone(checkbox);self.assertFalse(checkbox.has_attr('checked'))
    def test_explicit_rejection_confirmation_records_before_and_after(self):
        e.set_exception_approval(1,'salary','rejected','Prior concern')
        self.save(notes={'salary':'Resolved concern','location':'','category':''},confirm=True)
        self.assertEqual(self.values()['salary']['decision'],'approved')
        with sqlite3.connect(self.path) as db:
            row=db.execute("SELECT old_decision,old_reason,new_decision,new_reason,new_decided_by FROM application_exception_audit WHERE old_decision='rejected'").fetchone()
        self.assertEqual(row[:4],('rejected','Prior concern','approved','Resolved concern'));self.assertIn('browser identity not authenticated',row[4])
    def test_legacy_api_uses_same_rejection_guard(self):
        e.set_exception_approval(1,'salary','rejected','Keep')
        with self.assertRaises(e.ReviewConflict):e.set_exception_approval(1,'salary','approved')
        e.set_exception_approval(1,'salary','approved',confirm_rejections=True)
        self.assertEqual(self.values()['salary']['reason'],'Keep')
    def test_nonapplicable_rejection_is_never_bulk_approved(self):
        e.set_exception_approval(1,'location','rejected','Preserve historical rejection')
        with self.sessions() as db:db.get(Job,1).location='Charleston, SC';db.commit()
        self.save();self.assertEqual(self.values()['location']['decision'],'rejected')
    def test_repeat_request_is_idempotent(self):
        model=self.model();request=uuid4().hex
        first=self.save(model=model,request_id=request);count=self.count('application_exception_audit')
        second=self.save(model=model,request_id=request)
        self.assertFalse(first['duplicate']);self.assertTrue(second['duplicate']);self.assertEqual(self.count('application_exception_audit'),count)
    def test_conflicting_reuse_of_request_is_rejected(self):
        model=self.model();request=uuid4().hex;self.save(model=model,request_id=request)
        before=self.values()
        with self.assertRaises(e.ReviewConflict):self.save(notes={'salary':'Different','location':'','category':''},model=model,request_id=request)
        self.assertEqual(self.values(),before)
    def test_stale_page_cannot_overwrite_new_decision(self):
        stale=self.model();e.set_exception_approval(1,'category','rejected','New review')
        with self.assertRaises(e.ReviewConflict):self.save(model=stale,confirm=True)
        self.assertEqual(self.values()['category']['decision'],'rejected')
    def test_changed_job_and_preferences_invalidate_form(self):
        stale=self.model()
        with self.sessions() as db:db.get(Job,1).salary_min=100000;db.commit()
        with self.assertRaises(e.ReviewConflict):self.save(model=stale)
        stale=self.model()
        with patch.object(e,'load_rules',return_value=dict(RULES,minimum_annual_salary=110000)):
            with self.assertRaises(e.ReviewConflict):self.save(model=stale)
    def test_rollback_covers_all_decisions_notes_audit_and_request(self):
        model=self.model();request=uuid4().hex
        with sqlite3.connect(self.path) as db:db.execute("CREATE TRIGGER fixture_failure BEFORE INSERT ON application_exception_approvals WHEN NEW.exception_type='location' BEGIN SELECT RAISE(ABORT,'fixture failure'); END")
        with self.assertRaises(sqlite3.IntegrityError):self.save(notes={'salary':'First write','location':'Fails second','category':'Never committed'},model=model,request_id=request)
        for table in ('application_exception_approvals','application_exception_audit','application_exception_requests'):self.assertEqual(self.count(table),0)
        with sqlite3.connect(self.path) as db:db.execute('DROP TRIGGER fixture_failure')
        self.assertEqual(self.save(model=model,request_id=request)['changed'],3)
    def test_migration_preserves_original_record_and_unknown_actor(self):
        with TemporaryDirectory(dir=ROOT/'logs') as temp:
            path=Path(temp)/'legacy.db'
            with sqlite3.connect(path) as db:
                db.execute('CREATE TABLE jobs(id INTEGER PRIMARY KEY)');db.execute('INSERT INTO jobs VALUES(8)');db.execute(SCHEMA)
                db.execute("INSERT INTO application_exception_approvals(job_id,exception_type,decision,reason,decided_at,created_at) VALUES(8,'salary','rejected','Original notes','2026-01-02','2026-01-01')")
                original=db.execute('SELECT * FROM application_exception_approvals').fetchone()
            with patch.object(e,'DATABASE_PATH',path):self.assertTrue(e.migrate());self.assertFalse(e.migrate())
            with sqlite3.connect(path) as db:
                self.assertEqual(db.execute('SELECT * FROM application_exception_approvals').fetchone()[:len(original)],original)
                snapshot=db.execute('SELECT event_type,new_decision,new_reason,new_decided_at,new_decided_by FROM application_exception_audit').fetchone()
                self.assertEqual(snapshot,('legacy_snapshot','rejected','Original notes','2026-01-02',None))
    def test_audit_cannot_be_updated_or_deleted(self):
        self.save()
        for sql in ['DELETE FROM application_exception_audit',"UPDATE application_exception_audit SET new_reason='changed'",'DELETE FROM application_exception_requests']:
            with self.assertRaises(sqlite3.IntegrityError):
                with sqlite3.connect(self.path) as db:db.execute(sql)
    def test_http_bulk_duplicate_and_success_message(self):
        data=self.form(note_salary='Reviewed salary',note_location='Reviewed location',note_category='Reviewed category')
        response=self.client.post('/jobs/1/exception-approval',data=data,follow_redirects=True)
        self.assertEqual(response.status_code,200);self.assertIn('saved together',response.text)
        self.assertEqual(self.values()['salary']['reason'],'Reviewed salary')
        count=self.count('application_exception_audit')
        response=self.client.post('/jobs/1/exception-approval',data=data,follow_redirects=True)
        self.assertIn('already processed',response.text);self.assertEqual(self.count('application_exception_audit'),count)
    def test_http_conflict_clear_and_legacy_stale_form_protected(self):
        data=self.form();e.set_exception_approval(1,'salary','rejected','Other tab')
        response=self.client.post('/jobs/1/exception-approval',data=data);self.assertEqual(response.status_code,409)
        self.assertIn('no changes were saved',response.text.lower());self.assertIn('Other tab',response.text)
        response=self.client.post('/jobs/1/exception-approval',data={'exception_type':'salary','decision':'approved','reason':'Old form'})
        self.assertEqual(response.status_code,409);self.assertEqual(self.values()['salary']['decision'],'rejected')
    def test_cross_origin_and_oversized_notes_are_rejected(self):
        self.assertEqual(self.client.post('/jobs/1/exception-approval',data=self.form(),headers={'Origin':'https://evil.test'}).status_code,403)
        response=self.client.post('/jobs/1/exception-approval',data=self.form(note_salary='x'*2001));self.assertEqual(response.status_code,400)
        self.assertEqual(self.count('application_exception_approvals'),0)
    def test_notes_are_escaped_and_original_job_is_unchanged(self):
        with self.sessions() as db:before=db.get(Job,1).__dict__.copy();before.pop('_sa_instance_state')
        self.save(notes={'salary':'<script>bad()</script>','location':'','category':''})
        html=self.client.get('/jobs/1').text;self.assertNotIn('<script>bad()</script>',html);self.assertIn('&lt;script&gt;',html)
        with self.sessions() as db:after=db.get(Job,1).__dict__.copy();after.pop('_sa_instance_state')
        self.assertEqual(before,after)
    def test_noop_preserves_decision_timestamp_and_audit_count(self):
        self.save();before=self.values();count=self.count('application_exception_audit')
        self.assertEqual(self.save()['changed'],0);self.assertEqual(before,self.values());self.assertEqual(self.count('application_exception_audit'),count)
    def test_downstream_decision_contract_is_unchanged(self):
        self.save();self.assertEqual(e.get_exception_approvals(1),{'salary':'approved','location':'approved','category':'approved'})
        self.save('reject',selected='category');self.assertEqual(e.get_exception_approvals(1)['category'],'rejected')

if __name__=='__main__':unittest.main()
