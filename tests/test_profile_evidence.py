import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from app.ai_matcher import (RESUME_PATH, evaluate, validate_preliminary,
                            validate_strength_evidence, preliminary_explanation)
from app.profile_evidence import build_evidence_catalog, resolve_strength_references

FIXTURE = Path(__file__).parent / 'fixtures' / 'real_strength_failures.json'


class ProfileEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.profile = RESUME_PATH.read_text(encoding='utf-8')
        self.catalog = build_evidence_catalog(self.profile)
        self.failures = json.loads(FIXTURE.read_text(encoding='utf-8'))

    def reference(self, fragment, classification='TRANSFERABLE'):
        key = next(key for key, entry in self.catalog.items() if fragment in entry['text'])
        return {'evidence_id':key, 'classification':classification,
                'relevance':'Related documented experience; exact role requirement remains unverified.'}

    def test_reproduces_every_real_invalid_quote_without_silent_salvage(self):
        for job_id, expected in [('150',6),('234',2)]:
            result = self.failures[job_id]
            findings = validate_strength_evidence(result,self.profile)
            self.assertEqual(len(findings),expected)
            self.assertTrue(all(status=='FAIL' and reason=='Quotation not found in profile'
                                for status,_,reason in findings))
            with self.assertRaises(ValueError) as error:validate_preliminary(result,self.profile)
            for index in range(1,expected+1):
                self.assertIn(f'strength {index}:',str(error.exception))
            # The new wire contract rejects legacy free-text evidence, not just bad IDs.
            with self.assertRaises(ValueError) as error:
                resolve_strength_references(result,self.catalog,self.profile)
            for index in range(1,expected+1):self.assertIn(f'strength {index}:',str(error.exception))

    def test_real_valid_fragment_plus_commentary_still_rejected(self):
        # Old job 150 strength 2 begins with real evidence but appends interpretation.
        strength = self.failures['150']['strengths'][1]
        quote = strength.split("EVIDENCE: '",1)[1].split("'",1)[0]
        self.assertIn(quote,self.profile)
        self.assertEqual(validate_strength_evidence({'strengths':[strength]},self.profile)[0][0],'FAIL')

    def test_catalog_is_exact_and_keeps_wrapping_negations_and_project_limits(self):
        self.assertGreater(len(self.catalog),20)
        for entry in self.catalog.values():
            self.assertEqual(self.profile[entry['start']:entry['end']],entry['text'])
        powershell=self.reference('Extensive hands-on experience writing and maintaining')
        quote=self.catalog[powershell['evidence_id']]['text']
        self.assertIn('\n  PowerShell',quote)
        jamf=self.reference('Familiarity with Jamf')
        self.assertIn('not hands-on experience',self.catalog[jamf['evidence_id']]['text'])
        python=self.reference('Developing a Python-based')
        self.assertIn('AI-assisted',self.catalog[python['evidence_id']]['text'])
        self.assertFalse(any('Do not invent degrees' in e['text'] for e in self.catalog.values()))

    def test_selected_evidence_resolves_to_source_not_paraphrase_or_job_quote(self):
        for job_id,fragments in [('150',['Hands-on experience with Conditional Access.',
                                        'Extensive hands-on experience writing and maintaining',
                                        'Developing a Python-based']),
                                 ('234',['Extensive hands-on experience writing and maintaining',
                                         'Hands-on experience with Microsoft Intune.'])]:
            result=dict(self.failures[job_id],strengths=[self.reference(f) for f in fragments])
            resolved=resolve_strength_references(result,self.catalog,self.profile)
            self.assertEqual(validate_preliminary(resolved,self.profile)['score'],result['score'])
            for item,strength in zip(result['strengths'],resolved['strengths']):
                self.assertEqual(strength.split(' | EVIDENCE: ',1)[1],
                                 self.catalog[item['evidence_id']]['text'])
            self.assertIn('AI interpretation of relevance (unverified)',preliminary_explanation(resolved))

    def test_all_unknown_ids_rejected_even_among_valid_references(self):
        refs=[self.reference('Conditional Access'),
              {'evidence_id':'JOB_DESCRIPTION','classification':'DIRECT','relevance':'Wrong source'},
              {'evidence_id':'E999999','classification':'DIRECT','relevance':'Invented ID'}]
        with self.assertRaises(ValueError) as error:
            resolve_strength_references({'strengths':refs},self.catalog,self.profile)
        self.assertIn('strength 2: Unknown',str(error.exception))
        self.assertIn('strength 3: Unknown',str(error.exception))

    def test_cannot_supply_fabricated_quote_or_stale_catalog(self):
        ref=self.reference('Conditional Access')
        with self.assertRaises(ValueError):
            resolve_strength_references({'strengths':[dict(ref,quotation='Fabricated')]},self.catalog,self.profile)
        with self.assertRaisesRegex(ValueError,'source span mismatch'):
            resolve_strength_references({'strengths':[ref]},self.catalog,'Changed profile')

    def test_evaluate_sends_verbatim_profile_and_auditable_catalog(self):
        result=dict(self.failures['150'],strengths=[self.reference('Conditional Access')])
        response=Mock()
        response.json.return_value={'message':{'content':json.dumps(result)}}
        with TemporaryDirectory(dir='logs') as directory, patch('app.ai_matcher.BASE_DIR',Path(directory)), patch('app.ai_matcher.requests.post',return_value=response) as post:
            accepted=evaluate(self.profile,{'id':150,'title':'Systems Engineer','company':'Example',
                                           'description':'Job-only invented qualification'})
            request=post.call_args.kwargs['json']
            self.assertIn('MASTER_CAREER_PROFILE (verbatim):\n'+self.profile,request['messages'][1]['content'])
            schema=request['format']['properties']['strengths']['items']
            self.assertEqual(schema['properties']['evidence_id']['enum'],list(self.catalog))
            diagnostic=next(Path(directory).rglob('job_150_*.json'))
            self.assertEqual(diagnostic.stat().st_mode & 0o777,0o600)
            self.assertIn('scoring_diagnostics',str(diagnostic))
            saved=json.loads(diagnostic.read_text())
            self.assertEqual(saved['_career_evidence']['profile_sha256'],hashlib.sha256(self.profile.encode()).hexdigest())
            self.assertEqual(saved['_career_evidence']['user_prompt'],request['messages'][1]['content'])
            self.assertTrue(all(status=='PASS' for status,_,_ in validate_strength_evidence(accepted,self.profile)))
