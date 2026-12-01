"""Conservative exact-city job-to-incentive links never imply program eligibility."""
import unittest
from app.relocation_job_overlaps import overlap

EVANSVILLE={'id':'evansville-jobs','type':'job_seeker'}
INDY={'id':'indy-jobs','type':'job_seeker'}
REMOTE={'id':'evansville-remote','type':'remote_worker'}

class GeographicOverlapTests(unittest.TestCase):
    def test_local_city_matches_explicit_city_and_state_only(self):
        self.assertTrue(overlap({'title':'IT Manager','location':'Evansville, IN'},EVANSVILLE))
        self.assertTrue(overlap({'title':'IT Manager','location':'Indianapolis, Indiana'},INDY))
        self.assertFalse(overlap({'title':'IT Manager','location':'Indiana'},EVANSVILLE))
        self.assertFalse(overlap({'title':'IT Manager','location':'Oak Ridge, TN'},INDY))
        self.assertFalse(overlap({'title':'IT Manager','location':'Evansville, Kentucky'},EVANSVILLE))
    def test_remote_and_unknown_locations_are_never_local_match(self):
        self.assertFalse(overlap({'title':'IT Manager','location':'Fully Remote - Evansville, IN'},EVANSVILLE))
        self.assertFalse(overlap({'title':'IT Manager','location':'US Remote, Indianapolis, IN'},INDY))
        self.assertFalse(overlap({'title':'IT Manager','location':''},EVANSVILLE))
        self.assertFalse(overlap({'title':'','location':'Evansville, IN'},EVANSVILLE))
    def test_remote_worker_programs_never_relabel_job_as_offer(self):
        self.assertFalse(overlap({'title':'IT Manager','location':'Evansville, IN'},REMOTE))
        self.assertFalse(overlap({'title':'IT Manager','location':'Evansville, IN'}, {'id':'kentucky-healthcare','type':'job_seeker'}))
if __name__=='__main__':unittest.main()
