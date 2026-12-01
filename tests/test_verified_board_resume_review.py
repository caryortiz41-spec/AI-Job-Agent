"""Two distinct employer resumes only carry exact profile-backed facts."""
import unittest
from app.verified_board_resume_review import render,ROLES
from app.ai_matcher import RESUME_PATH
from app.resume_source import parse_profile
PROFILE=RESUME_PATH.read_text(encoding='utf8')

class VerifiedBoardResumeReviewTests(unittest.TestCase):
    def fake(self,job_id):
        board=ROLES[job_id]['board']
        if board=='specright':url='https://jobs.ashbyhq.com/specright/fictional-id'
        else:url='https://job-boards.greenhouse.io/kairospower/jobs/123'
        return dict(id=job_id,title=ROLES[job_id]['title'],url=url,description='A test job',status='New',dismissed_at=None)
    def test_source_fact_bullets_are_unmodified_and_separate(self):
        facts=parse_profile(PROFILE)['facts']
        for job_id in (422,433):
            with self.subTest(job=job_id):
                rendered,audit=render(job_id,self.fake(job_id),PROFILE)
                for key in audit['source_fact_ids']:
                    if key in ('F117','F134'):continue
                    self.assertIn('- '+facts[key]['text'],rendered)
                self.assertFalse(audit['application_authorized'])
                self.assertFalse(audit['resume_approved'])
                self.assertFalse(audit['qualifications_verified'])
                self.assertNotIn('questions_for_human_review',rendered)
    def test_wrong_company_role_or_profile_fails_closed(self):
        fake=self.fake(433)
        fake['url']='https://jobs.ashbyhq.com/1mind/example'
        with self.assertRaises(ValueError):render(433,fake,PROFILE)
        fake=self.fake(433)
        fake['title']='IT Director'
        with self.assertRaises(ValueError):render(433,fake,PROFILE)
        fake=self.fake(433)
        with self.assertRaises(ValueError):render(433,fake,PROFILE.replace('Led enterprise IT infrastructure','Led other work'))
    def test_gaps_not_converted_into_credentials(self):
        for job_id in (422,433):
            text,audit=render(job_id,self.fake(job_id),PROFILE)
            self.assertTrue(audit['questions_for_human_review'])
            self.assertNotIn('Certified in',text)
            self.assertFalse(audit['match_score_verified'])

if __name__=='__main__':unittest.main()
