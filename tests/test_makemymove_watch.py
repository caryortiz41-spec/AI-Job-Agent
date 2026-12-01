"""MakeMyMove relocation catalog is link-only, never a jobs or auto-apply source."""
import json,unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from fastapi.testclient import TestClient
from app.makemymove_watch import snapshot,load_catalog
from app.main import app

class RelocationCatalogTests(unittest.TestCase):
    def test_official_links_and_program_categories(self):
        data=load_catalog()
        self.assertGreaterEqual(len(data['programs']),5)
        self.assertEqual({p['type'] for p in data['programs']},{'job_seeker','remote_worker'})
        report=snapshot()
        self.assertEqual(report['job_postings_imported'],0)
        self.assertEqual(report['program_applications_submitted'],0)
        for item in report['programs']:
            self.assertFalse(item['automatic_application_allowed'])
            self.assertIn('Not determined',item['eligibility_status'])
            self.assertIn('noncash',item['value_kind'])
    def test_untrusted_url_or_duplicate_is_rejected(self):
        with TemporaryDirectory() as root:
            original=load_catalog()
            for path in ('http://www.makemymove.com/get-paid/example',
                         'https://evil.example/get-paid/test',
                         'https://www.makemymove.com/login'):
                data=json.loads(json.dumps(original))
                data['programs'][0]['url']=path
                file=Path(root)/'programs.json'
                file.write_text(json.dumps(data))
                with self.subTest(url=path),self.assertRaises(ValueError):
                    load_catalog(file)
            data=json.loads(json.dumps(original))
            data['programs'].append(dict(data['programs'][0]))
            file.write_text(json.dumps(data))
            with self.assertRaisesRegex(ValueError,'Duplicate'):
                load_catalog(file)
    def test_page_does_not_submit_or_claim_cash_guarantees(self):
        with TestClient(app) as client:
            r=client.get('/relocation-programs')
            self.assertEqual(r.status_code,200)
            self.assertIn('Remote-worker incentive programs',r.text)
            self.assertIn('Eligibility not established',r.text)
            self.assertIn('not guaranteed income',r.text)
            self.assertNotIn('type="submit"',r.text)
            self.assertIn('/relocation-programs',r.text)
if __name__=='__main__':unittest.main()
