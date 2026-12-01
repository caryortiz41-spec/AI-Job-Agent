"""The readiness view must reflect current confirmations, not yesterday's snapshot."""
import unittest
from unittest.mock import patch
from fastapi.testclient import TestClient
from app.main import app


class LiveReadinessTests(unittest.TestCase):
    def test_page_reads_fresh_snapshot_each_request(self):
        first={'mode':'local_preparation_only','checked_at':'2026-11-16T00:00:00+00:00',
               'live_employer_submissions_locked':True,'compatibility_enabled':True,
               'preparation_enabled':True,'cover_letters_enabled':True,
               'contacts':[{'field':'email','status':'Needs reconfirmation after profile update'}],
               'actions':[{'type':'reconfirm_contact','field':'email',
                 'url':'/automatic-applications/contact-confirmations#confirm-email',
                 'message':'Confirm contact'}],
               'queue':[],'application_attention':[],'verified_high_match_count':0,
               'preliminary_review_count':0,'preliminary_review_shortlist':[]}
        second={**first,'contacts':[{'field':'email','status':'Current saved answer'}],
                'actions':[]}
        with patch('app.daily_application_readiness.snapshot',side_effect=[first,second]) as snapshot:
            with TestClient(app) as client:
                a=client.get('/application-readiness-report')
                b=client.get('/application-readiness-report')
        self.assertEqual(snapshot.call_count,2)
        self.assertEqual(a.status_code,200)
        self.assertIn('Needs reconfirmation after profile update',a.text)
        self.assertIn('#confirm-email',a.text)
        self.assertNotIn('Needs reconfirmation after profile update',b.text)
        self.assertIn('Current saved answer',b.text)
        self.assertIn('Employer submissions: Locked',b.text)

    def test_confirmation_redirect_returns_to_same_field(self):
        with patch('app.application_automation.save_answer') as save:
            with TestClient(app) as client:
                response=client.post('/automatic-applications/contact-confirmations/save',
                    data={'field_key':'linkedin','value':'https://www.linkedin.com/in/example','confirmed':'true'},follow_redirects=False)
        self.assertEqual(response.status_code,303)
        save.assert_called_once_with('linkedin','https://www.linkedin.com/in/example','',True)
        self.assertIn('#confirm-linkedin',response.headers['location'])

if __name__=='__main__':unittest.main()
