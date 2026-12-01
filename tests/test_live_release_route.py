"""Exact-version final user consent, never an employer network operation in tests."""
import unittest
from unittest.mock import patch
from fastapi.testclient import TestClient
from app.main import app

class RealReleaseRouteTests(unittest.TestCase):
    def setUp(self):
        self.client=TestClient(app)
        self.client.__enter__()
        self.addCleanup(self.client.__exit__,None,None,None)
        self.entry={'id':42,'state':'READY_FOR_REVIEW','version':'a'*64,
                    'review_token':'some_token','posting_key':'https://jobs.lever.co/example/42',
                    'package':{'blockers':[],'url':'https://jobs.lever.co/example/42'}}
        self.cookies={'pilot_csrf':'fixturecsrf'}
        self.headers={'Origin':'http://testserver'}
        self.fields={'version':self.entry['version'],'token':self.entry['review_token'],
                     'csrf':'fixturecsrf','confirmed':'true','release_phrase':'SUBMIT THIS APPLICATION'}
    def send(self,**changes):
        fields=dict(self.fields,**changes)
        return self.client.post('/applications/pilot/42/submit',data=fields,
                                headers=self.headers,cookies=self.cookies,follow_redirects=False)
    def test_complete_same_origin_review_can_release_one_exact_package(self):
        with patch('app.native_live_preflight.verify',return_value={'native_post_supported':True}),\
             patch('app.controlled_submission_routes.pilot.rows',return_value=[self.entry]),\
             patch('app.controlled_submission_routes.pilot.execute',return_value={'state':'FAILED_BEFORE_SUBMISSION'}) as execute:
            response=self.send()
            self.assertEqual(response.status_code,303)
            self.assertEqual(response.headers['location'],'/applications/pilot')
            execute.assert_called_once_with(42,self.entry['version'],'some_token',
                live_authorization={'posting_key':self.entry['posting_key'],'version':self.entry['version']})
    def test_missing_or_wrong_approval_cannot_execute(self):
        with patch('app.native_live_preflight.verify',return_value={'native_post_supported':True}),\
             patch('app.controlled_submission_routes.pilot.rows',return_value=[self.entry]),\
             patch('app.controlled_submission_routes.pilot.execute') as execute:
            self.assertEqual(self.send(release_phrase='').status_code,400)
            self.assertEqual(self.send(confirmed='false').status_code,400)
            self.assertEqual(self.send(version='stale').status_code,400)
            self.assertEqual(self.send(token='stale').status_code,400)
            execute.assert_not_called()
    def test_blocked_or_nonready_package_cannot_execute(self):
        with patch('app.native_live_preflight.verify',return_value={'native_post_supported':True}),\
             patch('app.controlled_submission_routes.pilot.rows',return_value=[dict(self.entry,package={'blockers':['missing']})]),\
             patch('app.controlled_submission_routes.pilot.execute') as execute:
            self.assertEqual(self.send().status_code,400)
            execute.assert_not_called()
        with patch('app.native_live_preflight.verify',return_value={'native_post_supported':True}),\
             patch('app.controlled_submission_routes.pilot.rows',return_value=[dict(self.entry,state='SUBMITTING')]),\
             patch('app.controlled_submission_routes.pilot.execute') as execute:
            self.assertEqual(self.send().status_code,400)
            execute.assert_not_called()
    def test_unsupported_js_form_is_rejected_before_audit(self):
        with patch('app.native_live_preflight.verify',side_effect=ValueError('Unsupported native form')) as preflight,\
             patch('app.controlled_submission_routes.pilot.rows',return_value=[self.entry]),\
             patch('app.controlled_submission_routes.pilot.execute') as execute:
            response=self.send()
            self.assertEqual(response.status_code,400)
            preflight.assert_called_once_with(self.entry['package']['url'])
            execute.assert_not_called()
    def test_cross_origin_request_cannot_execute(self):
        with patch('app.controlled_submission_routes.pilot.execute') as execute:
            response=self.client.post('/applications/pilot/42/submit',data=self.fields,
                headers={'Origin':'https://bad.example'},cookies=self.cookies,follow_redirects=False)
            self.assertEqual(response.status_code,403)
            execute.assert_not_called()
if __name__=='__main__':unittest.main()
