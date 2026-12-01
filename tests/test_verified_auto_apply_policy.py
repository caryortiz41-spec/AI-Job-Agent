"""Standing auto-apply consent is atomic, explicit, and review-version bound."""
import json,unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from fastapi.testclient import TestClient
from app import verified_auto_apply_policy as policy
from app.main import app

class StandingConsentTests(unittest.TestCase):
    def setUp(self):
        self.tmp=TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.path=Path(self.tmp.name)/'rules.json'
        self.audit=Path(self.tmp.name)/'consent.jsonl'
        self.original={'minimum_match_score':75,'minimum_annual_salary':65000,
                       'maximum_daily_applications':10,'unknown_salary_requires_approval':True,
                       'automatic_submission_enabled':False,'approved_categories':['IT Management','Healthcare IT']}
        self.path.write_text(json.dumps(self.original))
    def test_enable_and_disable_only_with_exact_consented_version(self):
        before=policy.snapshot(self.path)
        with self.assertRaisesRegex(ValueError,'phrase'):
            policy.change(True,before['version'],'wrong',path=self.path,audit=self.audit)
        self.assertFalse(policy.snapshot(self.path)['enabled'])
        enabled=policy.change(True,before['version'],policy.PHRASE,path=self.path,audit=self.audit)
        self.assertTrue(enabled['enabled'])
        with self.assertRaisesRegex(ValueError,'changed'):
            policy.change(False,before['version'],path=self.path,audit=self.audit)
        disabled=policy.change(False,enabled['version'],path=self.path,audit=self.audit)
        self.assertFalse(disabled['enabled'])
        events=[json.loads(line) for line in self.audit.read_text().splitlines()]
        self.assertEqual([event['enabled'] for event in events],[True,False])
    def test_unsafe_rules_can_never_enable(self):
        for change in ({'minimum_match_score':60},{'minimum_annual_salary':40000},
                       {'maximum_daily_applications':11},{'unknown_salary_requires_approval':False}):
            with self.subTest(change=change):
                self.path.write_text(json.dumps(dict(self.original,**change)))
                with self.assertRaises(ValueError):
                    policy.change(True,policy.snapshot(self.path)['version'],policy.PHRASE,
                                  path=self.path,audit=self.audit)
    def test_disable_is_always_available_with_unsafe_modified_rules(self):
        unsafe=dict(self.original,automatic_submission_enabled=True,
                    minimum_match_score=40,minimum_annual_salary=10000,
                    approved_categories=['Needs Review'],unknown_salary_requires_approval=False)
        self.path.write_text(json.dumps(unsafe))
        result=policy.change(False,policy.snapshot(self.path)['version'],path=self.path,audit=self.audit)
        self.assertFalse(result['enabled'])
    def test_live_endpoint_is_same_origin_and_csrf_guarded(self):
        with TestClient(app) as c:
            response=c.get('/applications/auto-policy')
            self.assertEqual(response.status_code,200)
            csrf=c.cookies.get('auto_apply_policy_csrf')
            version=policy.snapshot()['version']
            data={'csrf':csrf,'version':version,'enabled':'true','confirmation':policy.PHRASE}
            with patch('app.verified_auto_apply_routes.policy.change',return_value=policy.snapshot()) as save:
                response=c.post('/applications/auto-policy/change',data=data,
                                headers={'Origin':'http://testserver'},follow_redirects=False)
                self.assertEqual(response.status_code,303)
                save.assert_called_once_with(True,version,policy.PHRASE)
                response=c.post('/applications/auto-policy/change',data=data,
                                headers={'Origin':'https://attacker.example'},follow_redirects=False)
                self.assertEqual(response.status_code,403)
                save.assert_called_once()
if __name__=='__main__':unittest.main()
