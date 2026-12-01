from datetime import date
import unittest
from unittest.mock import patch

from bs4 import BeautifulSoup
from fastapi import HTTPException
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import sessionmaker
from starlette.requests import Request

from app.main import dashboard, job_details, mark_job_applied, preliminary_matches, update_job
from app.models import Base, Job


class ManualTrackingTests(unittest.TestCase):
    def setUp(self):
        self.engine=create_engine('sqlite://')
        Base.metadata.create_all(self.engine)
        self.sessions=sessionmaker(bind=self.engine)
        with self.sessions() as db:
            db.add_all([
                Job(id=1,title='IT Manager',status='Interested',url='https://example.com/apply',
                    match_score=93,match_explanation='Keep score',application_notes='Keep notes',follow_up_date='2026-11-10'),
                Job(id=2,title='Systems Engineer',status='Interviewing',applied_date='2026-10-01',
                    match_score=90,application_notes='Other job notes',follow_up_date='2026-11-01')])
            db.execute(text('CREATE TABLE application_history (id INTEGER PRIMARY KEY, job_id INTEGER, status TEXT)'))
            db.execute(text("INSERT INTO application_history VALUES (1,2,'submitted')"))
            db.commit()
        self.patches=[patch('app.main.SessionLocal',self.sessions),
                      patch('app.main.backup_database',return_value='test backup'),
                      patch('app.main.get_exception_approvals',return_value={}),
                      patch('app.main.get_preliminary_matches',return_value=[]),
                      patch('app.main.inspect_eligible_jobs',return_value=[])]
        self.mocks=[p.start() for p in self.patches]
        self.addCleanup(lambda:[p.stop() for p in reversed(self.patches)])
        self.addCleanup(self.engine.dispose)

    def rows(self):
        with self.sessions() as db:
            return [dict(row) for row in db.execute(select(Job.__table__).order_by(Job.id)).mappings()]

    def request(self,query=b''):
        return Request({'type':'http','method':'GET','path':'/jobs/1','headers':[], 'query_string':query})

    def update(self,status='Applied',applied_date='',**kwargs):
        return update_job(1,status,kwargs.get('application_notes'),applied_date,kwargs.get('follow_up_date'))

    def record(self,day=None):
        from app import manual_applications as manual
        with self.sessions() as db:review=manual.detail(db,1)
        return manual.confirm(1,day or date.today().isoformat(),'completed',review['review_digest'],db_engine=self.engine)

    def test_explicit_confirmation_and_legacy_shortcut_blocked(self):
        before=self.rows()
        with self.assertRaises(HTTPException):mark_job_applied(1)
        with patch('requests.post') as post, patch('requests.get') as get:
            self.record();self.record()
            post.assert_not_called();get.assert_not_called()
        after=self.rows()
        self.assertEqual(after[0]['status'],'Applied')
        self.assertEqual(after[1],before[1])
        for key in before[0]:
            if key not in ('status','applied_date'):self.assertEqual(after[0][key],before[0][key])
        with self.sessions() as db:
            self.assertEqual(db.execute(text('SELECT * FROM application_history')).all(),[(1,2,'submitted')])
            self.assertEqual(db.execute(text("SELECT count(*) FROM manual_application_events")).scalar(),1)

    def test_correct_earlier_date_and_undo_preserve_recorded_date_and_other_fields(self):
        self.record()
        self.update(applied_date='2026-09-15')
        self.assertEqual(self.rows()[0]['applied_date'],'2026-09-15')
        self.update(status='Interested')
        row=self.rows()[0]
        self.assertEqual(row['status'],'Interested')
        self.assertEqual(row['applied_date'],'2026-09-15')
        self.assertEqual(row['application_notes'],'Keep notes')
        self.assertEqual(row['follow_up_date'],'2026-11-10')
        self.assertTrue(self.record()['duplicate'])
        self.assertEqual(self.rows()[0]['applied_date'],'2026-09-15')

    def test_existing_edit_form_still_updates_notes_and_followups(self):
        self.record()
        self.update(applied_date='2026-09-15',application_notes='Updated manually',follow_up_date='2026-12-01')
        row=self.rows()[0]
        self.assertEqual(row['application_notes'],'Updated manually')
        self.assertEqual(row['follow_up_date'],'2026-12-01')
        self.update(application_notes='',follow_up_date='')
        self.assertEqual(self.rows()[0]['application_notes'],'')
        self.assertIsNone(self.rows()[0]['follow_up_date'])

    def test_invalid_dates_status_and_unknown_jobs_do_not_write(self):
        before=self.rows()
        for kwargs in ({'applied_date':'2026-02-30'}, {'follow_up_date':'invalid'}, {'status':'Unknown'}):
            with self.assertRaises(HTTPException) as exc:self.update(**kwargs)
            self.assertEqual(exc.exception.status_code,400)
        with self.assertRaises(HTTPException) as exc:mark_job_applied(999)
        self.assertEqual(exc.exception.status_code,404)
        self.mocks[1].assert_not_called()
        self.assertEqual(self.rows(),before)

    def test_detail_page_mark_form_and_saved_status_date(self):
        before=self.rows()
        page=BeautifulSoup(job_details(self.request(),1).body,'html.parser')
        form=page.find('form',action='/jobs/1/confirm-submission')
        self.assertEqual(form['method'],'post')
        self.assertEqual(form.button.get_text(strip=True),'I Submitted My Application')
        apply_link=page.find(id='apply-job-link')
        self.assertEqual(apply_link['action'],'/jobs/1/start-application')
        self.assertNotIn('onclick',apply_link.attrs)
        self.assertEqual(self.rows(),before)
        self.record()
        page=BeautifulSoup(job_details(self.request(b'tracking_saved=1'),1).body,'html.parser')
        self.assertIn('Application tracking saved: Applied',page.get_text())
        self.assertEqual(page.find('time')['datetime'],date.today().isoformat())
        self.assertIn('Change Status / Correct Application Date',page.get_text())
        self.assertEqual(page.find('input',id='applied_date')['value'],date.today().isoformat())

    def test_dashboard_applied_filter_count_and_preliminary_page_render(self):
        self.record()
        response=dashboard(self.request(),status='Applied')
        self.assertEqual(response.status_code,200)
        self.assertEqual([job.id for job in response.context['jobs']],[1])
        self.assertEqual(response.context['applications'],1)
        self.assertEqual(response.context['total'],2)
        page=BeautifulSoup(response.body,'html.parser')
        self.assertIsNotNone(page.select_one('select[name="status"] option[value="Applied"][selected]'))
        self.assertIn('Jobs Marked Applied',page.get_text())
        self.assertEqual(preliminary_matches(self.request()).status_code,200)
        self.update(status='Interested')
        self.assertNotIn(1,{j.id for j in dashboard(self.request()).context['jobs']})
        self.assertEqual(dashboard(self.request()).context['applications'],0)
