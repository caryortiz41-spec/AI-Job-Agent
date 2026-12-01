"""Scheduled auto-applications require standing consent, verified jobs, and safe native forms."""
import unittest
from unittest.mock import patch
from contextlib import nullcontext
from datetime import datetime
from zoneinfo import ZoneInfo
from sqlalchemy import create_engine,text
from app import verified_auto_apply as runner

class VerifiedAutoApplyTests(unittest.TestCase):
    def test_off_by_default_never_calls_eligibility_or_submission(self):
        with patch.object(runner,'load_rules',return_value={'automatic_submission_enabled':False}),\
             patch.object(runner,'candidates') as candidates,\
             patch.object(runner.pilot,'execute') as execute:
            self.assertEqual(runner.run()['status'],'disabled')
            candidates.assert_not_called();execute.assert_not_called()
    def test_unconfirmed_contact_never_checks_jobs(self):
        rules={'automatic_submission_enabled':True,'maximum_daily_applications':10}
        with patch.object(runner,'load_rules',return_value=rules),\
             patch.object(runner,'ready_contact',return_value=False),\
             patch.object(runner,'candidates') as candidates,\
             patch.object(runner.pilot,'execute') as execute:
            self.assertEqual(runner.run()['status'],'contact_confirmation_required')
            candidates.assert_not_called();execute.assert_not_called()
    def test_strict_native_verified_approved_one_attempt(self):
        rules={'automatic_submission_enabled':True,'maximum_daily_applications':10}
        p={'url':'https://jobs.lever.co/example/100','platform':'Lever','blockers':[],'documents':{}}
        row={'id':8,'state':'READY_FOR_REVIEW','posting_key':p['url'],'version':'a'*64,
             'review_token':'secret'}
        with patch.object(runner,'load_rules',return_value=rules),\
             patch.object(runner,'ready_contact',return_value=True),\
             patch.object(runner,'candidates',return_value=[{'job_id':100}]),\
             patch.object(runner,'attempted_today',return_value=0),\
             patch.object(runner,'exclusive_lock',return_value=nullcontext(True)),\
             patch.object(runner,'supervised_blockers',return_value=[]),\
             patch.object(runner.pilot,'package',return_value=p),\
             patch.object(runner.pilot,'documents_intact',return_value=True),\
             patch.object(runner,'safe_url'),\
             patch.object(runner,'native_verify') as preflight,\
             patch.object(runner.pilot,'prepare',return_value=8) as prepare,\
             patch.object(runner.pilot,'rows',return_value=[row]),\
             patch.object(runner.pilot,'execute',return_value={'state':'SUBMITTED_VERIFIED'}) as execute:
            r=runner.run()
            self.assertEqual((r['attempted'],r['verified'],r['uncertain']),(1,1,0))
            preflight.assert_called_once_with(p['url'])
            prepare.assert_called_once_with(100)
            execute.assert_called_once_with(8,row['version'],row['review_token'],
                live_authorization={'posting_key':row['posting_key'],'version':row['version']}, standing_auto_apply=True)
    def test_uncertain_outcome_stops_remaining_jobs_for_manual_reconciliation(self):
        rules={'automatic_submission_enabled':True,'maximum_daily_applications':10}
        package={'url':'https://jobs.lever.co/example/100','platform':'Lever','blockers':[],'documents':{}}
        row={'id':8,'state':'READY_FOR_REVIEW','posting_key':package['url'],'version':'a'*64,'review_token':'test'}
        with patch.object(runner,'load_rules',return_value=rules), \
             patch.object(runner,'ready_contact',return_value=True), \
             patch.object(runner,'candidates',return_value=[{'job_id':100},{'job_id':101}]), \
             patch.object(runner,'attempted_today',return_value=0), \
             patch.object(runner,'exclusive_lock',return_value=nullcontext(True)), \
             patch.object(runner,'supervised_blockers',return_value=[]), \
             patch.object(runner.pilot,'package',return_value=package), \
             patch.object(runner.pilot,'documents_intact',return_value=True), \
             patch.object(runner,'safe_url'), \
             patch.object(runner,'native_verify'), \
             patch.object(runner.pilot,'prepare',return_value=8), \
             patch.object(runner.pilot,'rows',return_value=[row]), \
             patch.object(runner.pilot,'execute',return_value={'state':'UNKNOWN_OUTCOME'}) as send:
            result=runner.run()
            self.assertEqual(result['status'],'needs_reconciliation')
            self.assertEqual((result['attempted'],result['uncertain']),(1,1))
            send.assert_called_once()

    def test_native_rejection_does_not_prepare_or_send(self):
        rules={'automatic_submission_enabled':True,'maximum_daily_applications':10}
        p={'url':'https://job-boards.greenhouse.io/example/jobs/5','platform':'Greenhouse','blockers':[],'documents':{}}
        with patch.object(runner,'load_rules',return_value=rules),\
             patch.object(runner,'ready_contact',return_value=True),\
             patch.object(runner,'candidates',return_value=[{'job_id':5}]),\
             patch.object(runner,'attempted_today',return_value=0),\
             patch.object(runner,'exclusive_lock',return_value=nullcontext(True)),\
             patch.object(runner,'supervised_blockers',return_value=[]),\
             patch.object(runner.pilot,'package',return_value=p),\
             patch.object(runner.pilot,'documents_intact',return_value=True),\
             patch.object(runner,'safe_url'),\
             patch.object(runner,'native_verify',side_effect=ValueError('React not supported')),\
             patch.object(runner,'js_verify',return_value={'supported':False,'reason':'CAPTCHA_OR_AUTHENTICATION'}),\
             patch.object(runner.pilot,'prepare') as prepare,\
             patch.object(runner.pilot,'execute') as execute:
            result=runner.run()
            self.assertEqual(result['attempted'],0)
            self.assertEqual(result['blocked'],1)
            prepare.assert_not_called();execute.assert_not_called()
    def test_js_allowed_only_after_readonly_capability_preflight(self):
        rules={'automatic_submission_enabled':True,'maximum_daily_applications':10}
        p={'url':'https://job-boards.greenhouse.io/example/jobs/5','platform':'Greenhouse','blockers':[],'documents':{}}
        row={'id':22,'state':'READY_FOR_REVIEW','posting_key':p['url'],'version':'b'*64,'review_token':'token'}
        with patch.object(runner,'load_rules',return_value=rules),\
             patch.object(runner,'ready_contact',return_value=True),\
             patch.object(runner,'candidates',return_value=[{'job_id':5}]),\
             patch.object(runner,'attempted_today',return_value=0),\
             patch.object(runner,'exclusive_lock',return_value=nullcontext(True)),\
             patch.object(runner,'supervised_blockers',return_value=[]),\
             patch.object(runner.pilot,'package',return_value=p),\
             patch.object(runner.pilot,'documents_intact',return_value=True),\
             patch.object(runner,'safe_url'),\
             patch.object(runner,'native_verify',side_effect=ValueError('No native form')),\
             patch.object(runner,'js_verify',return_value={'supported':True}),\
             patch.object(runner.pilot,'prepare',return_value=22),\
             patch.object(runner.pilot,'rows',return_value=[row]),\
             patch.object(runner.pilot,'execute',return_value={'state':'SUBMITTED_VERIFIED'}) as submit:
            outcome=runner.run()
            self.assertEqual((outcome['attempted'],outcome['verified']),(1,1))
            submit.assert_called_once_with(22,row['version'],row['review_token'],
                live_authorization={'posting_key':row['posting_key'],'version':row['version']},
                standing_auto_apply=True,fixture_mode='greenhouse_js_live')
    def test_js_no_live_probe_is_blocked_before_pilot_authorization(self):
        p={'url':'https://job-boards.greenhouse.io/example/jobs/5','platform':'Greenhouse'}
        with patch.object(runner,'native_verify',side_effect=ValueError('Not native')),\
             patch.object(runner,'js_verify',return_value={'supported':False,'reason':'CAPTCHA_OR_AUTHENTICATION'}):
            with self.assertRaisesRegex(ValueError,'CAPTCHA_OR_AUTHENTICATION'):
                runner.compatible_transport(p)

    def test_hard_cap_prevents_new_attempt(self):
        rules={'automatic_submission_enabled':True,'maximum_daily_applications':50}
        with patch.object(runner,'load_rules',return_value=rules),\
             patch.object(runner,'ready_contact',return_value=True),\
             patch.object(runner,'candidates',return_value=[{'job_id':1}]),\
             patch.object(runner,'attempted_today',return_value=10),\
             patch.object(runner,'exclusive_lock',return_value=nullcontext(True)),\
             patch.object(runner.pilot,'execute') as execute:
            self.assertEqual(runner.run()['attempted'],0)
            execute.assert_not_called()
    def test_daily_count_is_distinct_by_package(self):
        db_engine=create_engine('sqlite:///:memory:')
        with db_engine.begin() as db:
            db.exec_driver_sql('CREATE TABLE pilot_events(package_id INTEGER,state TEXT,occurred_at TEXT)')
            stamp=datetime.now(ZoneInfo('America/New_York')).isoformat()
            for state in ('AUTHORIZED','AUTHORIZED','SUBMITTED_VERIFIED'):
                db.execute(text('INSERT INTO pilot_events VALUES(1,:s,:at)'),{'s':state,'at':stamp})
            db.execute(text('INSERT INTO pilot_events VALUES(2,:s,:at)'),{'s':'AUTHORIZED','at':stamp})
            self.assertEqual(runner.attempted_today(db),2)
        db_engine.dispose()
if __name__=='__main__':unittest.main()
