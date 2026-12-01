"""Safe review leads neither promote preliminary AI scores nor contact employers."""
import unittest
from sqlalchemy import create_engine,text
from app.pilot_lead_review import summarize,run
from tests.test_standing_match_screen import JOB,RULES

class PilotLeadReviewTests(unittest.TestCase):
    def test_supported_and_external_hosts_never_authorize(self):
        internal=dict(JOB,url='https://job-boards.greenhouse.io/fixture/jobs/42',salary_min=90000)
        external=dict(internal,url='https://www.disneycareers.com/job/42')
        review={'attempted_score':81}
        result=summarize(internal,review,RULES)
        self.assertTrue(result['official_platform_supported_for_existing_form_probe'])
        self.assertFalse(result['saved_match_verified'])
        self.assertFalse(result['application_submitted'])
        self.assertFalse(summarize(external,review,RULES)['official_platform_supported_for_existing_form_probe'])
        self.assertNotIn('disneycareers',str(summarize(external,review,RULES)))

    def test_degree_equivalent_and_media_schedule_are_review_not_auto_eligibility(self):
        description=(JOB['description']+' Minimum Qualifications: Bachelor\'s degree in Computer Science, '
                     'and/or equivalent work experience. Broadcast media production workflow required. '
                     'Must be on call evenings and weekends.')
        item=summarize(dict(JOB,description=description,url='https://www.disneycareers.com/job/42'),
                       {'attempted_score':75},RULES)
        self.assertTrue(item['degree_or_equivalent_work_experience_option_detected'])
        self.assertTrue(item['media_or_broadcast_workflow_mentioned'])
        self.assertTrue(item['on_call_or_nonstandard_schedule_mentioned'])
        self.assertFalse(item['saved_match_verified'])
        self.assertFalse(item['application_submitted'])
        self.assertTrue(any('employer must confirm' in x for x in item['review_actions']))

    def test_unqualified_degree_alone_does_not_count_as_equivalence(self):
        item=summarize(dict(JOB,description=JOB['description']+' Bachelor degree required.'),
                       {'attempted_score':75},RULES)
        self.assertFalse(item['degree_or_equivalent_work_experience_option_detected'])

    def test_unknown_salary_cannot_pass_floor(self):
        item=summarize(dict(JOB,salary_min=None,salary_max=200000,url='https://example.invalid'),{'attempted_score':78},RULES)
        self.assertFalse(item['salary_listed_minimum_meets_floor'])
        self.assertTrue(any('salary' in x.lower() for x in item['review_actions']))

    def test_only_provisional_eligible_rows_selected_with_no_writes(self):
        db=create_engine('sqlite:///:memory:')
        try:
            with db.begin() as c:
                c.exec_driver_sql('''CREATE TABLE jobs(id INTEGER PRIMARY KEY,title TEXT,description TEXT,url TEXT,salary_min INTEGER,salary_max INTEGER,status TEXT,dismissed_at TEXT,match_score REAL)''')
                c.exec_driver_sql('''CREATE TABLE match_verifications(job_id INTEGER,attempted_score REAL,review_reason TEXT,status TEXT)''')
                for job_id in (11,12,13):
                    c.execute(text('''INSERT INTO jobs VALUES(:id,'IT Manager',:description,'https://example.invalid/role',90000,120000,'New',NULL,NULL)'''),{'id':job_id,'description':JOB['description']})
                c.execute(text('INSERT INTO match_verifications VALUES(11,82,:reason,\'needs_review\')'),{'reason':'PRELIMINARY — unverified AI assessment. Exact profile quotations checked'})
                c.execute(text('INSERT INTO match_verifications VALUES(12,95,:reason,\'needs_review\')'),{'reason':'Evidence audit failed. Unsupported quote'})
                c.execute(text('INSERT INTO match_verifications VALUES(13,70,:reason,\'needs_review\')'),{'reason':'PRELIMINARY — unverified AI assessment. Exact profile quotations checked'})
            result=run(db_engine=db,rules=RULES)
            self.assertEqual([x['job_id'] for x in result['leads']],[11])
            self.assertEqual(result['applications_submitted'],0)
            with db.connect() as c:self.assertIsNone(c.execute(text('SELECT match_score FROM jobs WHERE id=11')).scalar())
        finally:db.dispose()

if __name__=='__main__':unittest.main()
