"""Standing permission is not forged job review or experience attestation."""
import unittest
from app.standing_match_screen import screen
from app.application_eligibility import evaluate_job

PROFILE='''Worked with Windows Server, Active Directory, Microsoft 365, PowerShell, Azure, and managed IT infrastructure teams and budgets.'''
RULES={'automatic_submission_enabled':True,'minimum_match_score':75,
       'minimum_annual_salary':65000,'approved_categories':['IT Management']}
JOB={'id':42,'status':'New','category':'IT Management','match_score':90,
     'salary_min':90000,'salary_max':130000,'location':'Remote - United States',
     'title':'IT Manager','description':'''Manage Microsoft 365 administration and Windows Server upgrades,
      lead Active Directory projects and IT infrastructure operations, provide team leadership,
      and support multiple business departments with technical problem solving.'''}
class StandingCandidateTests(unittest.TestCase):
    def test_standing_consent_not_claimed_verified(self):
        s=screen(JOB,PROFILE,RULES)
        self.assertTrue(s['eligible_for_submission_checks'],s)
        self.assertFalse(s['match_verified'])
        self.assertFalse(s['human_review_fabricated'])
        outcome,reason=evaluate_job(JOB,RULES,standing_preliminary_consent=True)
        self.assertEqual(outcome,'auto_apply')
        self.assertIn('preliminary',reason)
    def test_without_delegated_permission_still_needs_review(self):
        outcome,_=evaluate_job(JOB,RULES)
        self.assertEqual(outcome,'needs_approval')
    def test_unknown_salary_and_low_score_rejected(self):
        for change in ({'salary_min':None,'salary_max':None},{'match_score':74}):
            j=dict(JOB,**change)
            self.assertFalse(screen(j,PROFILE,RULES)['eligible_for_submission_checks'])
    def test_required_degree_certification_requires_human(self):
        for clause in ('Bachelor degree required for this position',
                       'Must hold active CISSP certification for this role'):
            j=dict(JOB,description=JOB['description']+' '+clause)
            result=screen(j,PROFILE,RULES)
            self.assertFalse(result['eligible_for_submission_checks'],result)
            self.assertIn('Possible mandatory credential or degree; manual review',result['reasons'])
    def test_search_preferences_alone_are_not_qualification_evidence(self):
        preferences='''## Career Search Preferences
- Interested in Windows Server Active Directory Microsoft 365 Azure roles and training.
## AI Matching Instructions
- Search for Windows Server Active Directory jobs.
'''
        result=screen(JOB,preferences,RULES)
        self.assertFalse(result['eligible_for_submission_checks'])
        self.assertEqual(result['evidence_topics'],[])
    def test_lack_of_profile_evidence_not_approved(self):
        j=dict(JOB,description='''Manage Oracle database replication, Kubernetes clusters,
        and custom Rust firmware across distributed embedded devices. Senior technology leadership.
        Ensure highly available enterprise production operations.''')
        self.assertFalse(screen(j,PROFILE,RULES)['eligible_for_submission_checks'])
    def test_explicit_rejection_and_disabled_policy_win(self):
        outcome,_=evaluate_job(JOB,RULES,approval='rejected',standing_preliminary_consent=True)
        self.assertEqual(outcome,'skip')
        self.assertFalse(screen(JOB,PROFILE,dict(RULES,automatic_submission_enabled=False))['eligible_for_submission_checks'])
        outcome,_=evaluate_job(JOB,dict(RULES,automatic_submission_enabled=False),standing_preliminary_consent=True)
        self.assertNotEqual(outcome,'auto_apply')

if __name__=='__main__':unittest.main()
