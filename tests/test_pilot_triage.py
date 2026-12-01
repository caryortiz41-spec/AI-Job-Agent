"""Pilot triage remains read-only, conservative, and free of personal values."""
import unittest
import hashlib
from sqlalchemy import create_engine
from datetime import datetime, timedelta, timezone
from app.pilot_triage import evaluate, snapshot_fresh, current_posting_hashes


class PilotTriageTests(unittest.TestCase):
    def test_missing_data_fails_closed(self):
        for value in (None, {}, {'rows': 'bad'}, {'rows': [None, {'job_id': -1}]}):
            with self.subTest(value=value):
                result = evaluate(value)
                self.assertEqual(result['posting_count'], 0)
                self.assertTrue(result['all_submissions_locked'])

    def test_incomplete_eligibility_and_form_have_actionable_blocks(self):
        result = evaluate({'rows': [
            {'job_id': 72, 'preliminary_score': 92.0,
             'preliminary_screen_passed': False,
             'preliminary_screen_reasons': ['Salary floor not independently established'],
             'form_reason': 'CAPTCHA_OR_AUTHENTICATION', 'form_supported': False,
             'qualification_verified': False,
             'company': 'Do not expose company', 'title': 'Do not expose title',
             'posting_url': 'https://private.example.invalid/path',
             'applicant_email': 'private-address@' + 'not-example.invalid'},
        ]})
        self.assertEqual(result['posting_count'], 1)
        row = result['posting_actions'][0]
        self.assertFalse(row['live_submission_authorized'])
        self.assertIn('Verify the listed salary', ' '.join(row['action_required']))
        self.assertIn('CAPTCHA_OR_AUTHENTICATION', result['form_issue_counts'])
        self.assertNotIn('private-address', str(result))
        self.assertNotIn('Do not expose', str(result))

    def test_even_compatible_form_requires_review(self):
        result = evaluate({'rows': [{'job_id': 15, 'preliminary_score': 99,
            'preliminary_screen_passed': True, 'qualification_verified': True,
            'form_supported': True}]})
        self.assertFalse(result['posting_actions'][0]['live_submission_authorized'])
        self.assertTrue(any('explicit pilot authorization' in s for s in result['posting_actions'][0]['action_required']))

    def test_snapshot_timestamp_must_be_recent_and_timezone_aware(self):
        now = datetime(2026, 11, 30, 20, 30, tzinfo=timezone.utc)
        good = {'generated_at': (now-timedelta(hours=3)).isoformat()}
        self.assertTrue(snapshot_fresh(good,now=now))
        for bad in (None,'not-a-timestamp', now.replace(tzinfo=None).isoformat(),
                    (now-timedelta(hours=25)).isoformat(),
                    (now+timedelta(minutes=6)).isoformat()):
            with self.subTest(bad=bad):
                self.assertFalse(snapshot_fresh({'generated_at':bad},now=now))
        self.assertFalse(snapshot_fresh({'generated_at':1234},now=now))

    def test_stale_snapshot_requires_fresh_inspection_even_when_form_marked_supported(self):
        now=datetime(2026,11,30,20,30,tzinfo=timezone.utc)
        stale={'generated_at':(now-timedelta(days=3)).isoformat(),
               'rows':[{'job_id':1,'preliminary_score':99,'form_supported':True,
                        'preliminary_screen_passed':True,'qualification_verified':True}]}
        result=evaluate(stale,now=now)
        self.assertFalse(result['compatibility_snapshot_fresh'])
        self.assertFalse(result['posting_actions'][0]['compatibility_evidence_fresh'])
        self.assertIn('fresh read-only', ' '.join(result['posting_actions'][0]['action_required']))
        self.assertFalse(result['posting_actions'][0]['live_submission_authorized'])
        fresh=dict(stale,generated_at=now.isoformat())
        self.assertTrue(evaluate(fresh,now=now)['compatibility_snapshot_fresh'])

    def test_nonfinite_score_is_not_reported(self):
        result=evaluate({'rows':[{'job_id':1,'preliminary_score':float('nan')}]})
        self.assertIsNone(result['posting_actions'][0]['preliminary_score'])

    def test_url_bound_snapshot_requires_exact_current_active_posting(self):
        now=datetime(2026,12,1,12,0,tzinfo=timezone.utc)
        url='https://job-boards.greenhouse.io/sample/jobs/111'
        digest=hashlib.sha256(url.encode()).hexdigest()
        row={'job_id':111,'preliminary_score':92,'posting_url_sha256':digest,
             'preliminary_screen_passed':True,'form_supported':True,
             'qualification_verified':True}
        snapshot={'generated_at':now.isoformat(),'rows':[row]}
        matched=evaluate(snapshot,now=now,current_hashes={111:digest})['posting_actions'][0]
        self.assertTrue(matched['current_posting_url_verified'])
        self.assertFalse(matched['live_submission_authorized'])
        changed=evaluate(snapshot,now=now,current_hashes={111:'0'*64})['posting_actions'][0]
        self.assertFalse(changed['current_posting_url_verified'])
        self.assertIn('Revalidate', ' '.join(changed['action_required']))
        missing=evaluate(snapshot,now=now,current_hashes={})['posting_actions'][0]
        self.assertFalse(missing['current_posting_url_verified'])

    def test_current_url_hashes_exclude_dismissed_and_inactive_jobs(self):
        database=create_engine('sqlite:///:memory:')
        try:
            with database.begin() as db:
                db.exec_driver_sql('CREATE TABLE jobs(id INTEGER PRIMARY KEY,url TEXT,status TEXT,dismissed_at TEXT)')
                db.exec_driver_sql("INSERT INTO jobs VALUES(1,'https://example.invalid/a','New',NULL)")
                db.exec_driver_sql("INSERT INTO jobs VALUES(2,'https://example.invalid/b','Interested',NULL)")
                db.exec_driver_sql("INSERT INTO jobs VALUES(3,'https://example.invalid/c','New','2026-12-01')")
                db.exec_driver_sql("INSERT INTO jobs VALUES(4,'https://example.invalid/d','Applied',NULL)")
            hashes=current_posting_hashes(database)
            self.assertEqual(set(hashes),{1,2})
            self.assertEqual(hashes[1],hashlib.sha256(b'https://example.invalid/a').hexdigest())
            self.assertNotIn('https://',str(hashes))
        finally:
            database.dispose()

    def test_malformed_ids_do_not_pass(self):
        self.assertEqual(evaluate({'rows': [{'job_id': True}, {'job_id': '72'}, {'job_id': 0} ]})['posting_count'], 0)

if __name__ == '__main__': unittest.main()
