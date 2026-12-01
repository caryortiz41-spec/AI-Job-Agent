"""Daily relocation lead changes are deterministic, local and never submissions."""
import json,unittest
from tempfile import TemporaryDirectory
from pathlib import Path
from app import daily_relocation_matches as daily

REPORT={'source_url':'https://www.makemymove.com/get-paid','catalog_reviewed_on':'2026-11-18',
        'programs':[{'id':'evansville-jobs','name':'Evansville local jobs','url':'https://www.makemymove.com/get-paid/evansville-indiana-jobs',
          'type':'job_seeker','location':'Evansville, Indiana'},
          {'id':'evansville-remote','name':'Evansville remote','url':'https://www.makemymove.com/get-paid/evansville-indiana',
          'type':'remote_worker','location':'Evansville, Indiana'}]}
def entry(job_id):
    return {'id':job_id,'title':'IT Infrastructure Manager','company':'Example','location':'Evansville, IN','match_score':85}

class DailyRelocationMatchesTests(unittest.TestCase):
    def test_first_snapshot_then_addition_and_removal(self):
        with TemporaryDirectory() as tmp:
            output=Path(tmp)/'latest.json';history=Path(tmp)/'changes.jsonl'
            first=daily.run(output,history,REPORT,{'evansville-jobs':[entry(1)],'evansville-remote':[]})
            self.assertEqual(first['total_job_leads'],1)
            self.assertFalse(first['eligibility_confirmed'])
            self.assertFalse(first['job_offers_confirmed'])
            self.assertFalse(history.exists())
            second=daily.run(output,history,REPORT,{'evansville-jobs':[entry(1),entry(2)],'evansville-remote':[]})
            self.assertEqual(second['new_job_lead_ids_by_program'],{'evansville-jobs':[2]})
            third=daily.run(output,history,REPORT,{'evansville-jobs':[entry(2)],'evansville-remote':[]})
            self.assertEqual(third['removed_job_lead_ids_by_program'],{'evansville-jobs':[1]})
            self.assertEqual(len(history.read_text().splitlines()),2)
            for line in history.read_text().splitlines():
                self.assertTrue(json.loads(line)['no_applications'])
            self.assertEqual(json.loads(output.read_text())['submissions_attempted'],0)
    def test_stable_snapshot_does_not_generate_spurious_delta(self):
        with TemporaryDirectory() as tmp:
            output=Path(tmp)/'latest.json';history=Path(tmp)/'changes.jsonl'
            initial={'evansville-jobs':[entry(8)],'evansville-remote':[]}
            daily.run(output,history,REPORT,initial)
            second=daily.run(output,history,REPORT,initial)
            self.assertEqual(second['new_job_lead_ids_by_program'],{})
            self.assertEqual(second['removed_job_lead_ids_by_program'],{})
            self.assertFalse(history.exists())
if __name__=='__main__':unittest.main()
