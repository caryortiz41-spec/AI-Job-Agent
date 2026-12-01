"""Supplemental targets never narrow nationwide search or create job claims."""
import unittest
from pathlib import Path
from types import SimpleNamespace
from tempfile import TemporaryDirectory
from app import employer_target_watch as watch
from daily_job_agent import TASKS

class EmployerTargetWatchTests(unittest.TestCase):
    def test_targets_include_memphis_nasa_anesthesia_and_gibson_relocation(self):
        t=watch.load_targets(); names={x['name']:x for x in t}
        for name in ('International Paper','AutoZone Corporate','FedEx',
                     'Graceland / Elvis Presley Enterprises',
                     "St. Jude Children's Research Hospital",'NASA Kennedy Space Center',
                     'Aeris Anesthesia','Gibson Brands'):
            self.assertIn(name,names)
        self.assertIn('Nashville',names['Gibson Brands']['location'])
        self.assertIn('Florida',names['NASA Kennedy Space Center']['location'])
        for employer in ('HCA Healthcare','Vanderbilt University Medical Center','Lifepoint Health','Ascension Saint Thomas','Community Health Systems','HealthStream'):
            self.assertIn(employer,names)
        self.assertIn('nationwide',watch.snapshot(t,[])['scope'].lower())
        self.assertGreaterEqual(len(t),20)

    def test_gaming_platforms_and_studios_prioritized_without_inventing_openings(self):
        targets=watch.load_targets()
        gaming={t['name']:t for t in targets if t.get('industry')=='gaming'}
        self.assertGreaterEqual(len(gaming),35)
        for name in ('Sony Interactive Entertainment / PlayStation','Microsoft Gaming / Xbox',
                     'Nintendo of America','Valve / Steam','Epic Games / Epic Games Store',
                     'Riot Games','Electronic Arts (EA)','Rockstar Games','Blizzard Entertainment'):
            self.assertIn(name,gaming)
        self.assertIn('playstation',watch.employer_aliases('Sony Interactive Entertainment / PlayStation'))
        self.assertNotIn('microsoft',watch.employer_aliases('Microsoft Gaming / Xbox'))
        jobs=[SimpleNamespace(id=31,company='Sony Interactive Entertainment',title='IT Operations Manager',url='https://example.com/31',location='California, USA',match_score=90),
              SimpleNamespace(id=32,company='Microsoft Corporation',title='IT Operations Manager',url='https://example.com/32',location='Washington, USA',match_score=90)]
        result=watch.snapshot([gaming['Sony Interactive Entertainment / PlayStation'],gaming['Microsoft Gaming / Xbox']],jobs)
        self.assertEqual([x['job_id'] for x in result['targets'][0]['saved_relevant_postings']],[31])
        self.assertEqual(result['targets'][1]['saved_relevant_postings'],[])

    def test_battelle_and_ornl_official_targets_are_nationwide_priority(self):
        targets={r['name']:r for r in watch.load_targets()}
        expected={'Battelle':'https://jobs.battelle.org/us/en/technical-careers',
                  'Oak Ridge National Laboratory (ORNL)':'https://www.ornl.gov/careers-at-ornl/'}
        for name,url in expected.items():
            row=targets[name]
            self.assertEqual(row['careers_url'],url)
            self.assertEqual(row['priority'],1)
            self.assertTrue(row['enabled'])
        jobs=[SimpleNamespace(id=501,company='Battelle Memorial Institute',title='IT Infrastructure Manager',url='https://example.com/b',location='Ohio',match_score=80),
              SimpleNamespace(id=502,company='Oak Ridge National Laboratory',title='Systems Engineer',url='https://example.com/o',location='Tennessee',match_score=85)]
        report=watch.snapshot([targets[k] for k in expected],jobs)
        self.assertEqual([row['job_id'] for row in report['targets'][0]['saved_relevant_postings']],[501])
        self.assertEqual([row['job_id'] for row in report['targets'][1]['saved_relevant_postings']],[502])
        self.assertIn('Not verified',report['current_posting_verification'])

    def test_additive_task_order_keeps_all_nationwide_sources(self):
        names=[task[1] for task in TASKS]
        self.assertLess(names.index('app.job_search'),names.index('app.employer_target_watch'))
        self.assertLess(names.index('app.greenhouse_search'),names.index('app.employer_target_watch'))
        self.assertLess(names.index('app.employer_board_search'),names.index('app.employer_target_watch'))
        self.assertLess(names.index('app.employer_target_watch'),names.index('app.lifepoint_direct_search'))
        self.assertLess(names.index('app.lifepoint_direct_search'),names.index('app.job_classifier'))
        self.assertLess(names.index('app.lifepoint_direct_search'),names.index('app.riot_direct_search'))
        self.assertLess(names.index('app.riot_direct_search'),names.index('app.job_classifier'))
        self.assertLess(names.index('app.riot_direct_search'),names.index('app.playstation_direct_search'))
        self.assertLess(names.index('app.playstation_direct_search'),names.index('app.job_classifier'))
        self.assertLess(names.index('app.playstation_direct_search'),names.index('app.nintendo_direct_search'))
        self.assertLess(names.index('app.nintendo_direct_search'),names.index('app.job_classifier'))
        self.assertLess(names.index('app.nintendo_direct_search'),names.index('app.valve_evergreen_watch'))
        self.assertLess(names.index('app.valve_evergreen_watch'),names.index('app.job_classifier'))
        self.assertLess(names.index('app.valve_evergreen_watch'),names.index('app.goodwin_direct_search'))
        self.assertLess(names.index('app.goodwin_direct_search'),names.index('app.job_classifier'))
        self.assertLess(names.index('app.goodwin_direct_search'),names.index('app.nextech_direct_search'))
        self.assertLess(names.index('app.nextech_direct_search'),names.index('app.job_classifier'))
        self.assertLess(names.index('app.nextech_direct_search'),names.index('app.rsfh_direct_search'))
        self.assertLess(names.index('app.rsfh_direct_search'),names.index('app.job_classifier'))
        self.assertIn('app.ai_matcher',names)

    def test_only_saved_relevant_jobs_are_listed_not_inferred_vacancies(self):
        entries=[{'name':'FedEx','location':'Memphis, TN','careers_url':'https://careers.fedex.com/jobs','priority':1}]
        jobs=[SimpleNamespace(id=1,company='FedEx',title='IT Infrastructure Manager',url='https://example.com/1',location='Memphis, TN',match_score=85),
              SimpleNamespace(id=2,company='FedEx',title='Package Handler',url='https://example.com/2',location='Memphis, TN',match_score=None)]
        report=watch.snapshot(entries,jobs)
        self.assertEqual(len(report['targets'][0]['saved_relevant_postings']),1)
        self.assertEqual(report['targets'][0]['saved_relevant_postings'][0]['job_id'],1)
        self.assertIn('not verified',report['current_posting_verification'].lower())

    def test_microsoft_corporate_target_separate_from_xbox(self):
        targets=watch.load_targets()
        names=[x['name'] for x in targets]
        self.assertEqual(names.count('Microsoft'),1)
        self.assertIn('Microsoft Gaming / Xbox',names)
        self.assertIn('microsoft',watch.employer_aliases('Microsoft'))
        self.assertNotIn('microsoft',watch.employer_aliases('Microsoft Gaming / Xbox'))
        corporate=next(x for x in targets if x['name']=='Microsoft')
        self.assertTrue(corporate['enabled'])
        self.assertEqual(corporate['priority'],1)
        self.assertEqual(corporate['careers_url'],'https://careers.microsoft.com/')

    def test_roper_st_francis_healthcare_local_priority(self):
        targets=watch.load_targets()
        roper=[x for x in targets if x['name']=='Roper St. Francis Healthcare']
        self.assertEqual(len(roper),1)
        self.assertTrue(roper[0]['enabled'])
        self.assertEqual(roper[0]['priority'],1)
        self.assertEqual(roper[0]['careers_url'],'https://www.rsfh.com/careers')
        self.assertIn('nordicglobal.com',roper[0]['notes'])
        self.assertIn('rsfh',watch.employer_aliases('Roper St. Francis Healthcare'))

    def test_bad_targets_rejected_without_modifying_rules(self):
        with TemporaryDirectory() as temp:
            file=Path(temp)/'targets.json';file.write_text('{"targets":[{"name":"Example","careers_url":"http://bad.example/jobs"}]}')
            with self.assertRaises(ValueError):watch.load_targets(file)

if __name__=='__main__':unittest.main()
