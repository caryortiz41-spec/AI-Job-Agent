"""Read-only scheduler readiness tests and no false success guarantees."""
import unittest
from unittest.mock import patch
from tempfile import TemporaryDirectory
from pathlib import Path
import json
from fastapi.testclient import TestClient
from app.main import app
from app.resume_readiness import readiness,selection_health


class ResumeReadinessTests(unittest.TestCase):
    def setUp(self):
        self.candidates=[dict(job_id=68,company='6sense',title='IT Support Specialist'),
                         dict(job_id=76,company='Coretelligent',title='Support Engineer')]
        self.timer=dict(ActiveState='active',UnitFileState='enabled',
                        NextElapseUSecRealtime='Mon 2026-11-16 08:30:00 EST')
        self.service=dict(ActiveState='failed',Result='exit-code')

    def test_enabled_timer_two_candidates_and_prior_failure_note(self):
        r=readiness(candidates=self.candidates,deferred={},timer=self.timer,
                    service=self.service,ollama='Responding',selection={'status':'Not selected today'})
        self.assertEqual(r['eligible_count'],2)
        self.assertEqual(r['ready_count'],2)
        self.assertEqual(r['next_candidate']['job_id'],68)
        self.assertIn('Most recent scheduled service result needs review',r['notices'][0])
        self.assertEqual(r['next_run'],'Mon 2026-11-16 08:30:00 EST')

    def test_deferred_candidate_does_not_consume_next_selection(self):
        r=readiness(candidates=self.candidates,deferred={68:'Repeated plan failure'},timer=self.timer,
                    service={'Result':'success'},ollama='Responding',selection={'status':'Not selected today'})
        self.assertEqual(r['ready_count'],1)
        self.assertEqual(r['deferred_count'],1)
        self.assertEqual(r['next_candidate']['job_id'],76)
        self.assertTrue(any('deferred' in note for note in r['notices']))

    def test_resume_drafting_does_not_imply_application_approval(self):
        candidates=[dict(job_id=68,company='6sense',title='IT Support Specialist',eligibility='needs_approval'),
                    dict(job_id=76,company='Coretelligent',title='Support Engineer',eligibility='needs_approval')]
        r=readiness(candidates=candidates,deferred={},timer=self.timer,
                    service={'Result':'success'},ollama='Responding',selection={'status':'Not selected today'})
        self.assertEqual(r['ready_count'],2)
        self.assertEqual(r['application_review_count'],2)
        self.assertEqual(r['next_candidate']['eligibility'],'needs_approval')
        r=readiness(candidates=candidates,deferred={68:'Review'},timer=self.timer,
                    service={'Result':'success'},ollama='Responding',selection={'status':'Not selected today'})
        self.assertEqual(r['application_review_count'],1)

    def test_disabled_timer_empty_queue_and_offline_model_are_visible(self):
        r=readiness(candidates=[],deferred={},timer={'ActiveState':'inactive','UnitFileState':'disabled'},
                    service={'Result':'success'},ollama='Not responding',selection={'status':'Not selected today'})
        self.assertEqual(r['next_run'],'Unavailable')
        self.assertIsNone(r['next_candidate'])
        self.assertEqual(len(r['notices']),3)
        self.assertEqual(r['eligible_count'],0)

    def test_missing_systemd_info_not_marked_ready(self):
        r=readiness(candidates=self.candidates,deferred={},timer={},service={},ollama='Unverified',selection={'status':'Not selected today'})
        self.assertEqual(r['timer_state'],'Unknown')
        self.assertEqual(r['timer_enabled'],'Unknown')
        self.assertIn('timer is not confirmed',r['notices'][0])

    def test_cached_selection_warns_on_old_day_and_ineligible_ids(self):
        with TemporaryDirectory() as folder:
            f=Path(folder)/'resumes_selection.json'
            f.write_text(json.dumps({'day':'2026-11-15','ids':[73]}))
            before=f.read_bytes()
            old=selection_health(eligible_ids={68},deferred_ids=set(),path=f,today='2026-11-16')
            self.assertEqual(old['status'],'Not selected today')
            invalid=selection_health(eligible_ids={68},deferred_ids=set(),path=f,today='2026-11-15')
            self.assertEqual(invalid['status'],'Contains no-longer-eligible jobs')
            self.assertEqual(invalid['blocked_ids'],[73])
            f.write_text(json.dumps({'day':'2026-11-15','ids':[68]}))
            good=selection_health(eligible_ids={68},deferred_ids=set(),path=f,today='2026-11-15')
            self.assertEqual(good['status'],'Matches current eligibility')
            self.assertEqual(f.read_text(),json.dumps({'day':'2026-11-15','ids':[68]}))

    def test_cached_selection_warning_is_displayed_without_replacement(self):
        r=readiness(candidates=self.candidates,deferred={},timer=self.timer,
                    service={'Result':'success'},ollama='Responding',
                    selection={'status':'Contains no-longer-eligible jobs'})
        self.assertEqual(r['selection_status'],'Contains no-longer-eligible jobs')
        self.assertTrue(any('cached resume selection' in note for note in r['notices']))

    def test_dashboard_displays_readiness_without_side_effects(self):
        with TestClient(app) as client:
            page=client.get('/system-health')
        self.assertEqual(page.status_code,200)
        self.assertIn("Tomorrow's Resume Readiness",page.text)
        self.assertIn('Ollama endpoint',page.text)
        self.assertIn('Requiring application approval',page.text)
        self.assertIn('Previous scheduled service result',page.text)
        self.assertNotIn('method="post"',page.text)

if __name__=='__main__':unittest.main()
