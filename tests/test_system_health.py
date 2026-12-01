"""Read-only health page tests, with isolated receipt fixtures."""
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from fastapi.testclient import TestClient
from app.main import app
from app import system_health


class SystemHealthTests(unittest.TestCase):
    def test_workflow_receipts_read_without_changes(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            folder=root/'data/automation_reliability'
            folder.mkdir(parents=True)
            path=folder/'search.json'
            data={'day':system_health.today(),'status':'completed','runs':1,
                  'updated_at':'2026-11-15T12:00:00Z','stages':{
                      'backup':{'status':'completed','finished_at':'2026-11-15T11:59:59Z'}}}
            path.write_text(json.dumps(data))
            before=path.read_bytes()
            rows=system_health.workflow_snapshot(root)
            self.assertEqual(rows[0]['status'],'completed')
            self.assertFalse(rows[0]['stale'])
            self.assertEqual(rows[0]['stages'][0]['name'],'backup')
            self.assertEqual(rows[1]['status'],'No recorded run')
            self.assertEqual(path.read_bytes(),before)

    def test_invalid_receipt_has_safe_message(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            folder=root/'data/automation_reliability'
            folder.mkdir(parents=True)
            (folder/'resumes.json').write_text('{invalid')
            self.assertEqual(system_health.workflow_snapshot(root)[1]['status'],'Status unavailable')

    def test_health_page_is_read_only_and_linked(self):
        with TestClient(app) as client:
            page=client.get('/system-health')
            home=client.get('/')
        self.assertEqual(page.status_code,200)
        for phrase in ('System Health','Scheduled workflow status','Application review status',
                       'Problems requiring attention','Automatic employer submissions remain disabled'):
            self.assertIn(phrase,page.text)
        self.assertIn('Deferred Resume Reviews',page.text)
        self.assertIn('Automatic Application Pipeline — Preflight',page.text)
        self.assertIn('Scheduled Resume Worker — Last 7 Days',page.text)
        self.assertIn("Tomorrow's Resume Readiness",page.text)
        self.assertIn('First Post-Repair Scheduled Resume Verification',page.text)
        self.assertIn('Resume Reliability — Last 7 Days After Repair',page.text)
        self.assertNotIn('method="post"',page.text)
        self.assertIn('href="/system-health"',home.text)

    def test_deferred_list_is_read_only_and_escaped(self):
        sample={'workflows':[],'counts':dict(all=0,authentication=0,failed_preparation=0,
                 missing_answers=0,manual_review=0),'progress':{'cleared_locally':0},
                 'assessment_failures':0,'notices':[],
                 'application_pipeline':{'compatibility_enabled':True,'preparation_enabled':True,'cover_letters_enabled':True,'submission_enabled':False,'submission_policy':'Locked','queue':[],'candidates':[],'local_submitted_records':0,'note':'Read-only'},
                  'application_pipeline':{'compatibility_enabled':True,'preparation_enabled':True,'cover_letters_enabled':True,'submission_enabled':False,'submission_policy':'Locked','queue':[],'candidates':[],'local_submitted_records':0,'note':'Read-only'},
                'postrun_verification':{'day':'2026-11-16','scheduled_at':'2026-11-16 08:30 AM EST',
                    'status':'Awaiting scheduled run','receipt_status':'No receipt for target day',
                    'worker_log_count':0,'reported_job_ids':[],'verified_job_ids':[],
                    'unverified_job_ids':[],'notes':[]},
                 'resume_readiness':{'timer_state':'active','timer_enabled':'enabled',
                    'next_run':'Mon 2026-11-16 08:30:00 EST','service_result':'success',
                    'ollama':'Responding','eligible_count':0,'ready_count':0,
                    'deferred_count':0,'next_candidate':None,'notices':[]},
                 'scheduled_resume_history':{'days':[], 'completed_work_days':0,
                    'attention_days':0,'no_work_days':0,'no_log_days':7,'unverified_days':0},
                 'resume_rolling':{'cutoff':'2026-11-15T20:56:09','days':[],
                    'completed':0,'failed':0,'rate':None,'successful_days_only':0,
                    'failed_days_only':0,'mixed_days':0,'no_attempt_days':7},
                 'deferred_resumes':[{'job_id':42,'company':'<script>unsafe</script>',
                   'title':'Engineer','reason':'Repeated resume-plan validation rejection',
                   'last_failure_at':'2026-11-15T08:30:00',
                   'eligible_after':'2026-11-22T08:30:00'}]}
        with patch('app.system_health.snapshot',return_value=sample):
            with TestClient(app) as client:
                page=client.get('/system-health')
        self.assertEqual(page.status_code,200)
        self.assertIn('/jobs/42',page.text)
        self.assertIn('2026-11-22T08:30:00',page.text)
        self.assertNotIn('<script>unsafe</script>',page.text)
        self.assertIn('&lt;script&gt;',page.text)
        self.assertNotIn('method="post"',page.text)

    def test_health_page_escapes_receipt_content(self):
        sample={'workflows':[{'label':'<script>alert(1)</script>','name':'search',
                 'status':'attention','day':'2026-11-15','runs':1,
                 'last_updated':None,'stale':False,'stages':[]}],
                'counts':dict(all=0,authentication=0,failed_preparation=0,
                              missing_answers=0,manual_review=0),
                'progress':{'cleared_locally':0},'assessment_failures':0,'notices':[],
                 'application_pipeline':{'compatibility_enabled':True,'preparation_enabled':True,'cover_letters_enabled':True,'submission_enabled':False,'submission_policy':'Locked','queue':[],'candidates':[],'local_submitted_records':0,'note':'Read-only'},
                'postrun_verification':{'day':'2026-11-16','scheduled_at':'2026-11-16 08:30 AM EST',
                    'status':'Awaiting scheduled run','receipt_status':'No receipt for target day',
                    'worker_log_count':0,'reported_job_ids':[],'verified_job_ids':[],
                    'unverified_job_ids':[],'notes':[]},
                 'resume_readiness':{'timer_state':'active','timer_enabled':'enabled',
                    'next_run':'Mon 2026-11-16 08:30:00 EST','service_result':'success',
                    'ollama':'Responding','eligible_count':0,'ready_count':0,
                    'deferred_count':0,'next_candidate':None,'notices':[]},
                 'scheduled_resume_history':{'days':[], 'completed_work_days':0,
                    'attention_days':0,'no_work_days':0,'no_log_days':7,'unverified_days':0},
                 'resume_rolling':{'cutoff':'2026-11-15T20:56:09','days':[],
                    'completed':0,'failed':0,'rate':None,'successful_days_only':0,
                    'failed_days_only':0,'mixed_days':0,'no_attempt_days':7}}
        with patch('app.system_health.snapshot',return_value=sample):
            with TestClient(app) as client:page=client.get('/system-health')
        self.assertNotIn('<script>alert(1)</script>',page.text)
        self.assertIn('&lt;script&gt;',page.text)
