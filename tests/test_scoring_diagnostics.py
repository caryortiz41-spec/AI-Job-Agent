import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from app.ai_matcher import evaluate, validate_preliminary, preliminary_explanation, failure_reason, main
from app.profile_evidence import build_evidence_catalog


class ScoringDiagnosticsTests(unittest.TestCase):
    profile = 'Managed enterprise infrastructure and a team of eight employees.'
    job = {'id':150, 'title':'Systems Engineer', 'company':'Example', 'description':'Infrastructure work'}

    def result(self, score=0):
        return {'score':score, 'summary':'Weak role fit; no directly aligned specialty documented.',
                'strengths':['[TRANSFERABLE] IT operations | EVIDENCE: '+self.profile],
                'gaps':['[UNVERIFIED] Required specialty not documented']}

    def run_response(self, payload):
        response=Mock()
        response.json.return_value=payload
        return patch('app.ai_matcher.requests.post',return_value=response)

    def test_zero_is_model_value_not_conversion_or_fallback(self):
        with TemporaryDirectory(dir='logs') as directory, patch('app.ai_matcher.BASE_DIR',Path(directory)), self.run_response({'message':{'content':json.dumps(dict(self.result(),strengths=[{'evidence_id':'E001','classification':'TRANSFERABLE','relevance':'Foundational operations, not the specialty.'}]))}}) as post:
            result=evaluate(self.profile,self.job)
            self.assertEqual(result['score'],0)
            self.assertIn('ZERO SCORE CAUTION', preliminary_explanation(result))
            self.assertEqual(post.call_args.kwargs['json']['format']['properties']['score']['type'],'integer')
            self.assertEqual(len(list(Path(directory).rglob('job_150_*.json'))),1)
        for invalid in ({}, dict(self.result(),score=None), dict(self.result(),score='0')):
            with self.assertRaises(ValueError): validate_preliminary(invalid,self.profile)

    def test_exact_evidence_error_and_response_are_retained(self):
        result=self.result(60)
        result['strengths']=['[DIRECT] Skill | EVIDENCE: Invented quotation not present anywhere in the career profile.']
        payload={'message':{'content':json.dumps(result)}}
        with TemporaryDirectory(dir='logs') as directory, patch('app.ai_matcher.BASE_DIR',Path(directory)), self.run_response(payload):
            with self.assertRaisesRegex(ValueError,'strength 1: Expected evidence_id') as error:
                evaluate(self.profile,self.job)
            self.assertIn('local diagnostic:',failure_reason(error.exception))
            saved=list(Path(directory).rglob('job_150_*.json'))[0]
            self.assertEqual(json.loads(saved.read_text())['message'],payload['message'])
            self.assertEqual(json.loads(saved.read_text())['_career_evidence']['catalog'],build_evidence_catalog(self.profile))

    def test_truncated_and_invalid_json_never_produce_scores(self):
        for payload in ({'done_reason':'length','message':{'content':'{"score":0'}},
                        {'message':{'content':'invalid JSON'}}):
            with TemporaryDirectory(dir='logs') as directory, patch('app.ai_matcher.BASE_DIR',Path(directory)), self.run_response(payload):
                with self.assertRaises(ValueError):evaluate(self.profile,self.job)
