import unittest
from unittest.mock import patch
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from starlette.requests import Request

from app.models import Base, Job
from app.ai_matcher import validate_preliminary, preliminary_explanation, get_jobs
from app.verification_tracking import record_verification
from app.main import dashboard, preliminary_matches


class PreliminaryTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine('sqlite://', connect_args={'check_same_thread': False}, poolclass=StaticPool)
        Base.metadata.create_all(self.engine)
        self.sessions = sessionmaker(bind=self.engine)
        with self.engine.begin() as db:
            db.execute(text('''CREATE TABLE match_verifications (
                job_id INTEGER UNIQUE, status TEXT, attempted_score INTEGER,
                review_reason TEXT, attempts INTEGER, last_checked_at TEXT)'''))
        with self.sessions() as db:
            db.add_all([Job(id=1,title='IT Manager',company='<script>bad</script>',description='x'*200, url='https://example.com/job',match_score=92),
                        Job(id=2,title='Systems Engineer',description='x'*200),
                        Job(id=3,title='IT Director',description='x'*200)])
            db.commit()
        self.profile = 'Managed enterprise infrastructure and a team of eight employees.'
        self.result = {'score':88,'summary':'Relevant documented leadership.',
                       'strengths':['[DIRECT] Leadership | EVIDENCE: '+self.profile],
                       'gaps':['[UNVERIFIED] Required product expertise not documented.']}

    def tearDown(self):
        self.engine.dispose()

    def test_validation_rejects_invented_quotes_and_bad_scores(self):
        self.assertEqual(validate_preliminary(self.result,self.profile)['score'],88)
        for score in (True, '88', 101, 88.5):
            with self.assertRaises(ValueError):
                validate_preliminary(dict(self.result,score=score), self.profile)
        with self.assertRaises(ValueError):
            validate_preliminary(self.result, 'Different profile')

    def test_recording_preserves_scores_and_verified_records_and_skips_failures(self):
        with patch('app.verification_tracking.SessionLocal', self.sessions):
            record_verification(1,'needs_review',88,preliminary_explanation(self.result))
            record_verification(2,'needs_review',review_reason='Failed; manual retry required')
            with self.engine.begin() as db:
                db.execute(text("UPDATE match_verifications SET status='verified' WHERE job_id=1"))
            record_verification(1,'needs_review',10,'overwrite attempt')
        with self.sessions() as db:
            self.assertEqual(db.get(Job,1).match_score,92)
            self.assertEqual(db.execute(text('SELECT status, attempted_score FROM match_verifications WHERE job_id=1')).one(),('verified',88))
        with patch('app.ai_matcher.SessionLocal', self.sessions):
            self.assertEqual([j['id'] for j in get_jobs(10)], [3])

    def test_explicit_retry_preserves_previous_assessment_on_failure(self):
        import requests
        from app.ai_matcher import main
        with patch('app.verification_tracking.SessionLocal', self.sessions):
            record_verification(2,'needs_review',55,'Previous explanation')
            with patch('app.ai_matcher.SessionLocal',self.sessions), patch('sys.argv',['matcher','--limit','1','--job-id','2','--run']), patch('app.ai_matcher.backup_database',return_value='test backup'), patch('app.ai_matcher.evaluate',side_effect=requests.ConnectionError('Unavailable')):
                with self.assertRaises(SystemExit) as exc:main()
                self.assertEqual(exc.exception.code,1)
        with self.sessions() as db:
            self.assertEqual(db.execute(text('SELECT attempted_score, review_reason FROM match_verifications WHERE job_id=2')).one(),(55,'Previous explanation'))

    def test_explicit_retry_cannot_select_saved_score(self):
        from app.ai_matcher import main
        with patch('app.ai_matcher.SessionLocal',self.sessions), patch('sys.argv',['matcher','--job-id','1','--run']), patch('app.ai_matcher.evaluate') as evaluate:
            with self.assertRaises(SystemExit) as exc:main()
            self.assertEqual(exc.exception.code,2)
            evaluate.assert_not_called()

    def test_dashboard_rescore_only_saves_preliminary_assessment(self):
        from app.main import rescore_job
        with patch('app.main.SessionLocal',self.sessions), patch('app.verification_tracking.SessionLocal',self.sessions), patch('app.ai_matcher.evaluate',return_value=self.result), patch('app.backups.backup_database',return_value='test backup') as backup:
            response = rescore_job(2)
            self.assertEqual(response.status_code,303)
            self.assertEqual(response.headers['location'],'/preliminary-matches')
            backup.assert_called_once()
        with self.sessions() as db:
            self.assertIsNone(db.get(Job,2).match_score)
            self.assertEqual(db.execute(text('SELECT status, attempted_score FROM match_verifications WHERE job_id=2')).one(),('needs_review',88))

    def test_dashboard_rescore_blocks_saved_and_verified_scores(self):
        from app.main import rescore_job
        from fastapi import HTTPException
        with self.engine.begin() as db:
            db.execute(text("INSERT INTO match_verifications (job_id,status,attempted_score,attempts) VALUES (2,'verified',90,1)"))
        with patch('app.main.SessionLocal',self.sessions), patch('app.verification_tracking.SessionLocal',self.sessions), patch('app.ai_matcher.evaluate') as evaluate:
            for job_id in (1,2):
                with self.assertRaises(HTTPException) as exc:rescore_job(job_id)
                self.assertEqual(exc.exception.status_code,409)
            evaluate.assert_not_called()

    def test_dashboard_and_preliminary_render_explanations_and_escape_content(self):
        with patch('app.verification_tracking.SessionLocal', self.sessions):
            record_verification(1,'needs_review',88,preliminary_explanation(self.result))
        with patch('app.main.SessionLocal', self.sessions), patch('app.main.inspect_eligible_jobs',return_value=[]):
            request = Request({"type":"http", "method":"GET", "path":"/", "headers":[], "query_string":b""})
            for index,response in enumerate((dashboard(request), dashboard(request,q='Manager',sort='match'), preliminary_matches(request))):
                self.assertEqual(response.status_code,200)
                body = response.body.decode()
                if index==2:
                    self.assertIn('88/100',body)
                    self.assertIn('Relevant documented leadership.',body)
                    self.assertIn('Salary undisclosed',body)
                else:
                    self.assertIn('/preliminary-matches',body)
                self.assertNotIn('<script>bad</script>',body)


if __name__ == '__main__':
    unittest.main()
