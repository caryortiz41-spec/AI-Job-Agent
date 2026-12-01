"""Disney gate must refuse stale/mismatched resumes, keep submission locked."""
import unittest
import hashlib
from io import BytesIO
from app.disney_final_preflight import assess,EXPECTED_JOB_PATH
from app.pdf_generator import _build

PROFILE='A documented career profile for the candidate.'
GOOD_JOB={'id':398,'title':'Production Systems Engineer',
          'url':'https://www.disneycareers.com'+EXPECTED_JOB_PATH,
          'status':'New','dismissed_at':None,'salary_min':97500}
CONTACTS=[{'key':key,'status':'Current saved answer'} for key in ('email','phone','linkedin')]
DRAFT={'provenance':{'job_id':398,'profile_sha256':hashlib.sha256(PROFILE.encode()).hexdigest(),
                    'contact_keys_inserted':['email','phone']}}
PDF=_build(['# Example Applicant','## Professional Experience','- Documented IT support.',
            '*PRIVATE REVIEW DRAFT — not approved for employer submission.*'],10,13)

class DisneyFinalPreflightTests(unittest.TestCase):
    def test_matching_data_still_not_approved(self):
        r=assess(GOOD_JOB,PROFILE,DRAFT,PDF,CONTACTS)
        self.assertTrue(r['exact_saved_job_identity_matches'])
        self.assertTrue(r['draft_profile_version_matches'])
        self.assertTrue(r['pdf_text_valid'])
        self.assertTrue(r['current_authorized_contacts_present_in_draft'])
        self.assertFalse(r['qualification_verified'])
        self.assertFalse(r['application_approved'])
        self.assertFalse(r['live_employer_application_acceptance_verified'])
        self.assertEqual(r['applications_sent'],0)
    def test_different_field_services_requisition_is_rejected(self):
        other=dict(GOOD_JOB,url='https://www.disneycareers.com/en/job/los-angeles/production-systems-engineer-field-services/391/103260481248')
        self.assertFalse(assess(other,PROFILE,DRAFT,PDF,CONTACTS)['exact_saved_job_identity_matches'])
    def test_stale_profile_contact_and_job_fail_closed(self):
        r=assess(dict(GOOD_JOB,status='Applied'),PROFILE,{'provenance':{'job_id':398,'profile_sha256':'0'*64}},PDF,
                 [{'key':'email','status':'Needs reconfirmation after profile update'}])
        self.assertFalse(r['saved_job_active'])
        self.assertFalse(r['draft_profile_version_matches'])
        self.assertFalse(r['current_authorized_contacts_present_in_draft'])
        self.assertFalse(r['application_approved'])
    def test_corrupt_pdf_does_not_pass(self):
        r=assess(GOOD_JOB,PROFILE,DRAFT,b'not a PDF',CONTACTS)
        self.assertFalse(r['pdf_text_valid'])
        self.assertFalse(r['pdf_marked_review_only'])

if __name__=='__main__':unittest.main()
