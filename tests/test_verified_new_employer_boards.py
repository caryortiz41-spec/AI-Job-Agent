"""Exact official ATS boards and explicit U.S.-remote location parsing."""
import unittest
from app.greenhouse_search import BOARDS as GREENHOUSE,us_eligible,board_us_eligible
from app.employer_board_search import BOARDS as EMPLOYER,normalize,eligible

class VerifiedNewEmployerBoardsTests(unittest.TestCase):
    def test_confirmed_public_board_ids_are_registered(self):
        self.assertEqual(GREENHOUSE['kairospower'],'Kairos Power')
        self.assertIn('1mind',EMPLOYER['Ashby'])
        self.assertIn('specright',EMPLOYER['Ashby'])
        self.assertIn('openai',EMPLOYER['Ashby'])

    def test_explicit_remote_us_delimiters_allowed(self):
        for value in ('Remote - US','Remote – US','Remote (US)','Remote-US','US-Remote',
                      'Remote - United States','United States'):
            with self.subTest(location=value):self.assertTrue(us_eligible(value))
        for value in ('Remote','Remote - EU','Remote - UK','Remote - Canada',
                      'Global Remote (excluding US)','Remote (Australia)'):
            with self.subTest(location=value):self.assertFalse(us_eligible(value))

    def test_ashby_normalized_remote_us_is_eligible_without_claiming_salary(self):
        row=normalize('Ashby','1mind',{'title':'IT Manager','location':'Remote - US',
            'isRemote':True,'jobUrl':'https://jobs.ashbyhq.com/1mind/example',
            'descriptionPlain':'Enterprise systems and endpoint support'})
        self.assertTrue(eligible(row))
        self.assertTrue(board_us_eligible('kairospower','Alameda, CA or Albuquerque, NM, or Remote'))
        self.assertNotIn('salary_min',row)

if __name__=='__main__':unittest.main()
