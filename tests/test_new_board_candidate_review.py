"""Newly imported public-board review remains evidence-only and fail-closed."""
import unittest
from app.new_board_candidate_review import source_board,report

PROFILE='''## Original General Resume\nTEST APPLICANT\nSAMPLE HEADLINE\nNorth Charleston, SC | Open to relocation\nEXPERIENCE\nIT SUPPORT COMPANY | Systems Engineer | 2020–2024\n- Supported Windows Server and Active Directory administration and technical troubleshooting.\n- Used PowerShell for infrastructure diagnostics and recurring IT maintenance.\n'''

def item(identifier,url,title='IT Manager',description='Windows Server, Active Directory and PowerShell support',low=None,high=None):
    return dict(id=identifier,url=url,title=title,description=description,location='Remote - US',salary_min=low,salary_max=high)

class NewBoardReviewTests(unittest.TestCase):
    def test_only_exact_ats_hosts_and_board_segments(self):
        self.assertEqual(source_board('https://jobs.ashbyhq.com/1mind/abc'),'1mind')
        self.assertEqual(source_board('https://job-boards.greenhouse.io/kairospower/jobs/123'),'kairospower')
        self.assertIsNone(source_board('https://jobs.ashbyhq.com.evil.example/1mind/abc'))
        self.assertIsNone(source_board('https://jobs.ashbyhq.com/1mind-other/abc'))
        self.assertIsNone(source_board('http://jobs.ashbyhq.com/1mind/abc'))

    def test_unknown_salary_remains_unverified_without_ai_scores(self):
        result=report([item(1,'https://jobs.ashbyhq.com/1mind/abc')],PROFILE)
        row=result['jobs'][0]
        self.assertEqual(row['salary_status'],'unknown_or_unconfirmed_requires_review')
        self.assertIsNone(row['preliminary_ai_score'])
        self.assertFalse(row['application_ready'])
        self.assertFalse(row['qualification_verified'])
        self.assertEqual(result['applications_submitted'],0)

    def test_workstream_priority_never_promotes_specialist(self):
        items=[item(2,'https://jobs.ashbyhq.com/specright/abc',title='Accountant'),
               item(1,'https://jobs.ashbyhq.com/1mind/abc',title='IT Manager')]
        result=report(items,PROFILE)
        self.assertEqual([r['job_id'] for r in result['jobs']],[1,2])
        self.assertNotIn('exact_profile_excerpt',str(result))

if __name__=='__main__':unittest.main()
