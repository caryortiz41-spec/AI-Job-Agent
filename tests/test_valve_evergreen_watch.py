"""Valve evergreen interest pages must never be stored as active job vacancies."""
import unittest
import json
from tempfile import TemporaryDirectory
from pathlib import Path
from unittest.mock import Mock
from app import valve_evergreen_watch as watch


def link(jid, label):return f'<a href="https://www.valvesoftware.com/en/jobs?job_id={jid}">{label}</a>'


class ValveWatchTests(unittest.TestCase):
    def get(self,url,**kwargs):
        r=Mock();r.url=url;r.raise_for_status.return_value=None
        if 'job_id=' not in url:
            r.text=link(16,'Steam Database Administrator')+link(21,'Steam Partner Technical Account Manager')+link(57,'Software Engineering Other')
        else:
            jid=url.split('job_id=')[1]
            name=watch.WATCH_IDS.get(jid,'Different Job')
            r.text=f'<h1>{name}</h1><p class="job_opening_location">We work together in person, in Bellevue, WA, USA</p><div class="job_description_intro">'+('We are always looking for talented people to work with Steam infrastructure and partners. '*6)+'</div>'
        return r

    def test_only_allowed_career_interest_roles(self):
        records=watch.extract_index(link(16,'Steam Database Administrator')+link(21,'Steam Partner Technical Account Manager')+link(57,'Other')+link(16,'Duplicate')+link(16,'Duplicate').replace('www.valvesoftware.com','www.valvesoftware.com.evil.example'))
        self.assertEqual([x['id'] for x in records],['16','21'])

    def test_snapshots_are_evergreen_not_job_records(self):
        with TemporaryDirectory() as tmp:
            path=Path(tmp)/'valve.json'
            a=watch.run(get=self.get,output=path)
            b=json.loads(path.read_text())
            self.assertEqual(len(a['roles']),2)
            self.assertEqual(len(b['roles']),2)
            self.assertTrue(all(not x['is_confirmed_open_vacancy'] for x in a['roles']))
            self.assertIn('not_confirmed',a['classification'])
            self.assertFalse(any('match_score' in x for x in a['roles']))

    def test_off_domain_redirect_rejected(self):
        record=watch.extract_index(link(16,'Steam Database Administrator'))[0]
        def bad(url,**kwargs):
            r=self.get(url,**kwargs)
            r.url='https://valvesoftware.com.evil.example/en/jobs?job_id=16'
            return r
        with self.assertRaises(ValueError):watch.detail(record,get=bad)

if __name__=='__main__':unittest.main()
