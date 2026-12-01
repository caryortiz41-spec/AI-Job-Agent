"""No handoff can infer a submission or turn a stale preflight into approval."""
import unittest
from datetime import datetime,timedelta,timezone
from app.form_handoff_summary import summarize

class FormHandoffSummaryTests(unittest.TestCase):
    def sample(self,reason):
        return {'generated_at':datetime.now(timezone.utc).isoformat(),
                'rows':[{'job_id':20,'company':'Example','title':'IT Role','form_reason':reason,
                         'form_supported':False,'preliminary_score':85,
                         'preliminary_screen_passed':False,'salary_review':None}]}
    def test_manual_field_and_captcha_handoffs_are_never_authorizations(self):
        for reason in ('CAPTCHA_OR_AUTHENTICATION','UNMAPPED_REQUIRED_FIELDS','POSTING_UNAVAILABLE'):
            with self.subTest(reason=reason):
                result=summarize(self.sample(reason))
                self.assertTrue(result['fresh'])
                self.assertEqual(result['count'],1)
                self.assertFalse(result['rows'][0]['form_supported'])
                self.assertFalse(result['rows'][0]['preliminary_screen_passed'])
                self.assertTrue(result['rows'][0]['instruction'])
    def test_stale_and_future_results_are_not_current(self):
        now=datetime.now(timezone.utc)
        data=self.sample('CAPTCHA_OR_AUTHENTICATION')
        for time in (now-timedelta(hours=37),now+timedelta(minutes=1)):
            data['generated_at']=time.isoformat()
            self.assertFalse(summarize(data,now=now)['fresh'])
    def test_missing_result(self):
        self.assertEqual(summarize(None),{'fresh':False,'rows':[],'count':0})

if __name__=='__main__':unittest.main()
