"""Jobs context compatibility and real ASGI/TestClient GET regression coverage."""
import unittest
from urllib.parse import urlsplit,parse_qs
from bs4 import BeautifulSoup
from fastapi.testclient import TestClient
from jinja2 import StrictUndefined
from sqlalchemy import text
from app import main,controlled_submission
import test_dashboard_panels_phase3c1 as panel_fixture


def setup_fixture(test):
    helper=panel_fixture.PanelTests();helper.setUp();test.addCleanup(helper.doCleanups)
    test.fixture=helper;test.engine=helper.engine
    # Realistic mixture: an overdue Applied job, no today/upcoming follow-ups,
    # completed preparations, dismissed records, and multiple active pages.
    with test.engine.begin() as db:db.exec_driver_sql('UPDATE jobs SET follow_up_date=NULL WHERE id IN (3,7)')


class JobsTemplateContextTests(unittest.TestCase):
    def setUp(self):setup_fixture(self)
    def test_current_route_supplies_every_new_template_url_and_filter(self):
        response=self.fixture.page('/jobs');context=response.context
        for key in ('result_url','high_score_url','followup_urls','min_match','followup'):
            self.assertIn(key,context)
        self.assertEqual(set(context['followup_urls']),{'overdue','today','upcoming'})
        for key,url in context['followup_urls'].items():
            query=parse_qs(urlsplit(url).query);self.assertEqual(query['scope'],['all']);self.assertEqual(query['followup'],[key])
        html=main.templates.env.overlay(undefined=StrictUndefined).get_template('jobs.html').render(context)
        self.assertEqual(len(BeautifulSoup(html,'html.parser').select('a.metric-card')),8)
    def test_older_route_context_renders_without_undefined_or_empty_card_links(self):
        context=dict(self.fixture.page('/jobs').context)
        for key in ('result_url','high_score_url','followup_urls','min_match','followup','lifecycle_summary','lifecycle_urls','lifecycle_settings','lifecycle_filter','lifecycle_options','lifecycles'):context.pop(key)
        html=main.templates.env.overlay(undefined=StrictUndefined).get_template('jobs.html').render(context)
        soup=BeautifulSoup(html,'html.parser')
        self.assertNotIn('Application Follow-Up Center',soup.get_text())
        self.assertEqual(len(soup.select('.stats .stat')),3)
        self.assertEqual(len(soup.select('a.metric-card')),1) # Existing Applied filter still works.
        self.assertFalse(soup.select('a.metric-card[href=""]'))
        self.assertEqual(soup.select_one('input[name=min_match]')['value'],'0')
    def test_removed_followup_mapping_is_not_used_by_the_current_template(self):
        context=dict(self.fixture.page('/jobs').context)
        context['followup_urls']={'overdue':context['followup_urls']['overdue']}
        html=main.templates.env.overlay(undefined=StrictUndefined).get_template('jobs.html').render(context)
        soup=BeautifulSoup(html,'html.parser')
        self.assertEqual(len(soup.select('.stats .stat')),3);self.assertEqual(len(soup.select('a.metric-card')),8)
        self.assertFalse(soup.select('a.metric-card[href=""]'))


class JobsHttpGetTests(unittest.TestCase):
    def setUp(self):
        setup_fixture(self)
        self.client=TestClient(main.app,raise_server_exceptions=True)
        self.addCleanup(self.client.close)
    def test_default_jobs_and_all_five_queues_render_over_http(self):
        for path in ['/jobs']+['/jobs?queue='+q for q in ('active','applied','ready','dismissed','all')]:
            with self.subTest(path=path):
                r=self.client.get(path);self.assertEqual(r.status_code,200)
                soup=BeautifulSoup(r.text,'html.parser');cards=soup.select('a.metric-card')
                self.assertEqual(len(cards),8);self.assertTrue(all(c.get('href') for c in cards))
                self.assertEqual([int(c.strong.get_text()) for c in cards[3:]],[3,0,0,0,0])
                self.assertEqual(set(r.context['followup_urls']),{'overdue','today','upcoming'})
        empty=self.client.get('/jobs?category=No+Such+Category')
        self.assertEqual(empty.status_code,200);self.assertEqual(empty.context['filtered'],0)
    def test_http_pagination_card_filters_and_id_lookup(self):
        first=self.client.get('/jobs?page_size=2');self.assertEqual(first.status_code,200)
        self.assertEqual(first.context['filtered'],5);self.assertEqual(len(first.context['jobs']),2)
        second=self.client.get(first.context['next_page_url']);self.assertEqual(second.status_code,200)
        self.assertEqual(second.context['page'],2)
        all_ids=set()
        for page in (1,2,3):
            r=self.client.get(f'/jobs?page_size=2&page={page}')
            self.assertEqual(r.status_code,200);all_ids.update(j.id for j in r.context['jobs'])
        self.assertEqual(all_ids,{1,3,6,7,9});self.assertNotIn(249,all_ids)
        for card in BeautifulSoup(first.text,'html.parser').select('a.metric-card'):
            r=self.client.get(card['href']);self.assertEqual(r.status_code,200)
            self.assertEqual(r.context['filtered'],int(card.strong.get_text()))
        lookup=self.client.get('/jobs/lookup?job_id=249')
        self.assertEqual(lookup.status_code,200);self.assertIn('Open Job #249',lookup.text)
        self.assertEqual(self.client.get('/jobs/lookup?job_id=999999').status_code,404)
    def test_http_navigation_preserves_database_attorney_evidence_and_live_lock(self):
        before=self.fixture.snapshot()
        for path in ('/jobs','/jobs?queue=all','/jobs?queue=applied','/jobs?scope=all&followup=overdue','/jobs?min_match=85','/jobs/lookup?job_id=249'):
            self.assertEqual(self.client.get(path).status_code,200)
        self.assertEqual(before,self.fixture.snapshot())
        self.assertIsNone(controlled_submission.LIVE_RELEASE_AUTHORIZATION)
