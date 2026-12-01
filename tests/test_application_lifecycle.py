"""Lifecycle derivation: isolated facts/settings only, never employer contacts."""
import copy,json,unittest
from datetime import date,timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from sqlalchemy import create_engine,text
from sqlalchemy.orm import sessionmaker
from starlette.requests import Request
from bs4 import BeautifulSoup
from app import application_lifecycle as life
from app.models import Job

class LifecycleTests(unittest.TestCase):
    def snapshot(self,**changes):
        return {'jobs':[dict(id=1,company='Fixture',title='IT Manager',url='https://fixture.invalid/1',status='Applied',applied_date='2026-01-01',created_at='2000-01-01',**changes)]}
    def value(self,snapshot=None,days=21,as_of='2026-01-22'):
        return life.derive(snapshot or self.snapshot(),days,as_of)[1]
    def test_21_calendar_day_boundary(self):
        self.assertEqual(self.value(as_of='2026-01-21')['state'],'awaiting')
        self.assertEqual(self.value(as_of='2026-01-22')['state'],'inactive')
        self.assertEqual(self.value(as_of='2026-01-23')['state'],'inactive')
    def test_configurable_threshold(self):
        self.assertEqual(self.value(days=30)['state'],'awaiting')
        self.assertEqual(self.value(days=10)['state'],'inactive')
    def test_missing_date_is_never_estimated_from_creation(self):
        snapshot=self.snapshot();snapshot['jobs'][0]['applied_date']=None
        r=self.value(snapshot);self.assertEqual(r['state'],'date_verification');self.assertIsNone(r['days_since_application'])
    def test_invalid_and_future_dates_need_verification(self):
        for raw in ('bad-date','2026-02-30','2027-01-01'):
            s=self.snapshot();s['jobs'][0]['applied_date']=raw
            self.assertEqual(self.value(s)['state'],'date_verification')
    def test_manual_confirmation_timestamp_is_not_external_application_date(self):
        s=self.snapshot();s['jobs'][0]['applied_date']=None
        s['queue']=[dict(id=1,job_id=1,state='externally_submitted',submitted_at='2026-01-01',application_history_id=1)]
        s['history']=[dict(id=1,job_id=1,status='submitted',submitted_at='2026-01-01')]
        self.assertEqual(self.value(s)['state'],'date_verification')
    def test_verified_submission_uses_confirmation_time_and_keeps_provenance(self):
        s=self.snapshot();s['jobs'][0].update(status='New',applied_date=None)
        s['pilot_packages']=[dict(id=1,job_id=1)]
        s['pilot_events']=[dict(id=1,package_id=1,state='SUBMITTED_VERIFIED',occurred_at='2026-01-02T01:00:00+00:00')]
        r=self.value(s);self.assertEqual(r['application_date'],'2026-01-01');self.assertEqual(r['submission_kinds'],['verified'])
    def test_prepared_authorized_and_unknown_outcomes_are_not_submissions(self):
        for state in ('PREPARED','READY_FOR_REVIEW','AUTHORIZED','SUBMITTING','UNKNOWN_OUTCOME'):
            s=self.snapshot();s['jobs'][0].update(status='New',applied_date=None)
            s['pilot_packages']=[dict(id=1,job_id=1)];s['pilot_events']=[dict(id=1,package_id=1,state=state)]
            self.assertEqual(life.derive(s,as_of='2026-01-22'),{})
    def test_late_recorded_response_changes_inactivity_without_writing_facts(self):
        s=self.snapshot();self.assertEqual(self.value(s)['state'],'inactive')
        s['revisions']=[dict(id=1,activity_id=1,revision=1,job_id=1,activity_type='employer_response',event_date='2026-01-22')]
        before=copy.deepcopy(s);r=self.value(s);self.assertEqual(r['state'],'awaiting');self.assertTrue(r['response_recorded']);self.assertEqual(s,before)
    def test_planned_voided_future_responses_do_not_suppress_inactivity(self):
        for extra in ({'is_planned':1},{'voided':1},{'event_date':'2027-01-01'}):
            s=self.snapshot();r=dict(id=1,activity_id=1,revision=1,job_id=1,activity_type='employer_response',event_date='2026-01-22');r.update(extra);s['revisions']=[r]
            self.assertEqual(self.value(s)['state'],'inactive')
    def test_rejected_interviewing_and_offer_are_explicit_not_age_inferences(self):
        for status,state in [('Rejected','rejected'),('Interviewing','interviewing'),('Offer Received','offers')]:
            s=self.snapshot();s['jobs'][0].update(status=status,applied_date=None)
            r=self.value(s);self.assertEqual(r['state'],state);self.assertTrue(r['date_verification_required']);self.assertEqual(s['jobs'][0]['status'],status)
        self.assertNotEqual(self.value()['state'],'rejected')
    def test_completed_interview_activity_is_recognized(self):
        s=self.snapshot();s['revisions']=[dict(activity_id=1,revision=1,job_id=1,activity_type='interview',event_date='2026-01-20')]
        self.assertEqual(self.value(s)['state'],'interviewing')
    def test_corrected_response_uses_latest_revision(self):
        s=self.snapshot();s['revisions']=[dict(activity_id=1,revision=1,job_id=1,activity_type='employer_response',event_date='2026-01-20'),dict(activity_id=1,revision=2,job_id=1,activity_type='employer_response',event_date='2026-01-20',voided=1)]
        self.assertEqual(self.value(s)['state'],'inactive')
    def test_conflicting_explicit_application_dates_require_review(self):
        s=self.snapshot();s['revisions']=[dict(activity_id=1,revision=1,job_id=1,activity_type='application',event_date='2026-01-02')]
        self.assertEqual(self.value(s)['state'],'date_verification')
    def test_unknown_dates_are_accessible_under_awaiting_filter(self):
        s=self.snapshot();s['jobs'][0]['applied_date']=None
        rows=life.derive(s,as_of='2026-01-22');self.assertEqual(life.summary(rows)['awaiting'],1)
    def test_settings_atomic_update_stale_revision_and_validation(self):
        with TemporaryDirectory() as tmp:
            path=Path(tmp)/'settings.json';self.assertEqual(life.settings(path)['threshold_days'],21)
            result=life.save_settings(30,0,path);self.assertEqual(result['revision'],1);self.assertEqual(life.settings(path)['threshold_days'],30)
            with self.assertRaises(ValueError):life.save_settings(25,0,path)
            for value in (0,-1,3651,True,'21'):
                with self.assertRaises(ValueError):life.save_settings(value,1,path)
            self.assertEqual(path.stat().st_mode&0o777,0o600)

class LifecycleIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.tmp=TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name);self.engine=create_engine('sqlite:///'+str(self.root/'test.db'));self.addCleanup(self.engine.dispose)
        self.sessions=sessionmaker(bind=self.engine);Job.__table__.create(self.engine)
        with self.sessions() as db:
            db.add(Job(id=1,title='Inactive fixture',status='Applied',applied_date=(date.today()-timedelta(days=22)).isoformat(),url='https://fixture.invalid/1'))
            db.add(Job(id=2,title='Rejected fixture',status='Rejected',url='https://fixture.invalid/2'))
            db.add(Job(id=3,title='New fixture',status='New',url='https://fixture.invalid/3'));db.commit()
        from app import main
        self.main=main
        values=[(main,'SessionLocal',self.sessions),(main,'dashboard_overview',lambda db:dict(jobs_found=3,prepared=0,covers=0,attention_count=0,attention=[],recent=[])),(main.supervised_queue,'rows',lambda *a,**k:[]),(main.activity_reports,'report_history',lambda *a:[]),(main.application_automation,'rows',lambda *a:[]),(main.daily_email_reports,'history',lambda *a:[]),(main.daily_email_delivery,'dashboard_status',lambda *a:{}),(main.activity_reports,'master_workbook_path',lambda:None),(main,'get_preliminary_matches',lambda *a:[]),(main,'inspect_eligible_jobs',lambda:[]),(life,'SETTINGS',self.root/'settings.json')]
        for target,key,value in values:
            p=patch.object(target,key,value);p.start();self.addCleanup(p.stop)
    def page(self,**kwargs):
        request=Request({'type':'http','method':'GET','scheme':'http','path':'/jobs','query_string':b'','headers':[],'server':('localhost',80)})
        return self.main.dashboard(request,**kwargs)
    def test_applied_queue_keeps_inactive_and_undated_rejections(self):
        self.assertEqual({j.id for j in self.page().context['jobs']},{3})
        self.assertEqual({j.id for j in self.page(queue='applied').context['jobs']},{1,2})
        self.assertEqual({j.id for j in self.page(queue='applied',lifecycle='inactive').context['jobs']},{1})
        self.assertEqual({j.id for j in self.page(queue='applied',lifecycle='rejected').context['jobs']},{2})
    def test_rejected_rediscovery_cannot_reactivate_the_same_application(self):
        from app.job_dismissal import matching_imported_job
        from types import SimpleNamespace
        with self.sessions() as db:
            rejected=db.get(Job,2);rejected.company='Fixture';rejected.location='Remote';db.commit()
            incoming=SimpleNamespace(company='Fixture',title='Rejected fixture',location='Remote',url='https://another.invalid/2')
            self.assertEqual(matching_imported_job(db,incoming).id,2)
    def test_summary_cards_match_filtered_ids_and_no_followup_center(self):
        from urllib.parse import urlsplit,parse_qs
        r=self.page();soup=BeautifulSoup(r.body,'html.parser');self.assertIsNone(soup.select_one('#followup-center'))
        for card in soup.select('a.lifecycle-card'):
            query=parse_qs(urlsplit(card['href']).query);dest=self.page(queue=query['queue'][0],lifecycle=query['lifecycle'][0])
            self.assertEqual(dest.context['filtered'],int(card.strong.get_text()))
        self.assertEqual(len(soup.select('a.lifecycle-card')),5)
        filtered=self.page(queue='applied',lifecycle='inactive')
        active=next(t for t in filtered.context['queue_tabs'] if t['key']=='active')
        self.assertNotIn('lifecycle',parse_qs(urlsplit(active['url']).query))
    def test_threshold_settings_change_derived_state_without_database_writes(self):
        with self.engine.connect() as db:before=db.exec_driver_sql('SELECT * FROM jobs').fetchall()
        self.assertEqual(self.page().context['lifecycles'][1]['state'],'inactive')
        from app.ui_routes import save_lifecycle_settings
        self.assertEqual(save_lifecycle_settings(30,0).status_code,303)
        self.assertEqual(self.page().context['lifecycles'][1]['state'],'awaiting')
        with self.engine.connect() as db:self.assertEqual(before,db.exec_driver_sql('SELECT * FROM jobs').fetchall())
    def test_lifecycle_changes_do_not_add_submission_or_response_evidence(self):
        from app.cumulative_attorney_report import collect_source_evidence
        with self.engine.connect() as db:before=collect_source_evidence(db,'2026-10-29T20:00:00Z')
        with self.engine.connect() as db:life.for_jobs(db,as_of='2027-01-01')
        life.save_settings(30,0)
        self.page(queue='applied')
        with self.engine.connect() as db:after=collect_source_evidence(db,'2026-10-29T20:00:00Z')
        self.assertEqual(before,after)
    def test_weekly_report_keeps_inactivity_separate_from_employer_rejection(self):
        from app.weekly_reports import build_report
        from app.report_exports import grids
        with self.engine.connect() as db:snapshot=life.read_snapshot(db)
        snapshot.update(preparation=[],resumes=[])
        r=build_report(snapshot,'2026-10-19','2026-10-25')
        self.assertIn('inactive',{x['state'] for x in r['application_lifecycle']})
        self.assertEqual(r['summary']['employer_responses_recorded'],0)
        self.assertIn('No Response / Inactive',str(grids(r)))

class LifecycleHttpTests(unittest.TestCase):
    def setUp(self):
        import test_dashboard_phase2c as fixture
        from fastapi.testclient import TestClient
        helper=fixture.DashboardLayoutTests();helper.setUp();self.addCleanup(helper.doCleanups)
        self.helper=helper;self.client=helper.client;self.root=helper.root
        patcher=patch.object(life,'SETTINGS',self.root/'lifecycle.json');patcher.start();self.addCleanup(patcher.stop)
        with helper.sessions() as db:
            db.add(Job(id=900,title='Inactive HTTP fixture',status='Applied',applied_date=(date.today()-timedelta(days=22)).isoformat(),url='https://fixture.invalid/900'))
            db.add(Job(id=901,title='Rejected HTTP fixture',status='Rejected',url='https://fixture.invalid/901'));db.commit()
    def test_http_lifecycle_filters_and_summary_destinations(self):
        for value in life.FILTERS:
            response=self.client.get('/jobs?queue=applied&lifecycle='+value)
            self.assertEqual(response.status_code,200)
        page=self.client.get('/jobs');self.assertEqual(page.status_code,200)
        soup=BeautifulSoup(page.text,'html.parser');self.assertIsNone(soup.select_one('#followup-center'))
        for card in soup.select('.lifecycle-card'):
            response=self.client.get(card['href']);self.assertEqual(response.status_code,200)
            self.assertEqual(response.context['filtered'],int(card.strong.get_text()))
        self.assertNotIn(900,{j.id for j in page.context['jobs']})
    def test_settings_get_save_and_cross_origin_rejection(self):
        response=self.client.get('/settings');self.assertEqual(response.status_code,200)
        soup=BeautifulSoup(response.text,'html.parser');self.assertEqual(soup.select_one('input[name=threshold_days]')['value'],'21')
        response=self.client.post('/settings/application-lifecycle',data={'threshold_days':'30','revision':'0'},follow_redirects=False)
        self.assertEqual(response.status_code,303);self.assertEqual(life.settings()['threshold_days'],30)
        blocked=self.client.post('/settings/application-lifecycle',data={'threshold_days':'1','revision':'1'},headers={'Origin':'https://untrusted.invalid'})
        self.assertEqual(blocked.status_code,403);self.assertEqual(life.settings()['threshold_days'],30)
