"""Card destinations use the same population as the dashboard; local fixtures only."""
from pathlib import Path
from unittest.mock import patch
import unittest,sqlite3,json
from bs4 import BeautifulSoup
from sqlalchemy import text
from app import main,application_automation as a,application_autonomy as au,cover_letters as cl
from app.ui_context import overview
from app.card_views import records
import test_dashboard_phase2c as fixture

class CardNavigationTests(unittest.TestCase):
    setUp=fixture.DashboardLayoutTests.setUp
    page=fixture.DashboardLayoutTests.page
    plan=fixture.DashboardLayoutTests.plan
    publish=fixture.DashboardLayoutTests.publish
    def data(self):
        with self.sessions() as db:return overview(db)
    def ids(self,url,attribute):return [int(r[attribute]) for r in self.page(url).select('['+attribute+']')]
    def complete(self,job=1,state='Awaiting Final Approval'):
        id=a.create(job)
        with self.engine.begin() as db:
            db.execute(text('UPDATE browser_applications SET state=:state WHERE id=:id'),dict(id=id,state=state))
            for _ in range(2):a.append_event(db,id,'Awaiting Final Approval','LOCAL_FORM_COMPLETED_NOT_SUBMITTED')
        return id
    def test_all_four_cards_are_native_links_without_nested_controls(self):
        soup=self.page('/');cards=soup.select('.summary-cards>.summary-card');self.assertEqual(len(cards),4)
        self.assertEqual([r['href'] for r in cards],['/jobs?scope=all','/automatic-applications?view=prepared#preparation-history','/automatic-applications?view=covers#cover-letters','/automatic-applications?view=attention#attention'])
        for card in cards:
            self.assertEqual(card.name,'a');self.assertFalse(card.select('a,button,input'));self.assertEqual(card.select_one('.card-arrow')['aria-hidden'],'true');self.assertEqual(self.client.get(card['href'].split('#')[0]).status_code,200)
    def test_jobs_destination_contains_all_saved_including_dismissed_and_closed(self):
        with self.engine.begin() as db:
            db.exec_driver_sql("UPDATE jobs SET dismissed_at='2026-10-29' WHERE id=2");db.exec_driver_sql("UPDATE jobs SET status='Applied' WHERE id=3")
        self.assertEqual(len(self.ids('/jobs?scope=all','data-job-id')),self.data()['jobs_found'])
        soup=self.page('/jobs?scope=all');self.assertTrue(soup.select_one('[data-job-id="2"]').select_one('form[action="/jobs/2/restore"]'));self.assertFalse(soup.select('details.dismissed-jobs'))
        self.assertNotIn(2,self.ids('/jobs','data-job-id'));self.assertIsNotNone(self.page('/jobs').select_one('details.dismissed-jobs'))
    def test_all_jobs_scope_filters_sorts_and_refreshes_without_duplicates(self):
        with self.engine.begin() as db:db.exec_driver_sql("UPDATE jobs SET dismissed_at='yesterday',title='Unique dismissed manager' WHERE id=2")
        url='/jobs?scope=all&q=Unique&sort=match';self.assertEqual(self.ids(url,'data-job-id'),[2]);self.assertEqual(self.ids(url,'data-job-id'),[2])
        soup=self.page(url);self.assertEqual(soup.select_one('input[name="scope"]')['value'],'all');self.assertIsNotNone(soup.select_one('a[href="/jobs/2"]'))
    def test_prepared_is_distinct_milestone_population_not_current_state(self):
        first=self.complete(1,'Manual Application Required');second=a.create(2)
        with self.engine.begin() as db:db.execute(text("UPDATE jobs SET dismissed_at='today' WHERE id=1"))
        self.assertEqual(self.data()['prepared'],1);self.assertEqual(self.ids('/automatic-applications?view=prepared','data-preparation-id'),[first]);self.assertNotIn(second,self.ids('/automatic-applications?view=prepared','data-preparation-id'))
    def test_zero_prepared_explains_no_completed_local_forms_and_links_history(self):
        soup=self.page('/automatic-applications?view=prepared');self.assertIn('No local application preparations have been completed yet',soup.get_text());self.assertIn('not submitted applications',soup.get_text());self.assertIsNotNone(soup.select_one('a[href="/automatic-applications?view=history#preparation-history"]'))
    def test_history_keeps_incomplete_preparations_accessible(self):
        first=self.complete(1);second=a.create(2)
        soup=self.page('/automatic-applications?view=history');self.assertIsNotNone(soup.select_one(f'a[href="/automatic-applications/{first}"]'));self.assertIsNotNone(soup.select_one(f'a[href="/automatic-applications/{second}"]'))
    def test_missing_legacy_summary_retains_truthful_completion_evidence(self):
        with self.engine.begin() as db:a.append_event(db,999,'Awaiting Final Approval','fixture')
        self.assertEqual(self.ids('/automatic-applications?view=prepared','data-preparation-id'),[999]);self.assertIn('summary unavailable',self.page('/automatic-applications?view=prepared').get_text())
    def test_ready_cover_versions_match_counter_while_drafts_stay_in_history(self):
        first=self.publish();second=self.publish();draft=cl.edit(second,cl.get(second)['content']+' User draft text.')
        self.assertEqual(set(self.ids('/automatic-applications?view=covers','data-cover-id')),{first,second});self.assertEqual(self.data()['covers'],2)
        self.assertIn(draft,self.ids('/automatic-applications?view=cover-history','data-cover-id'))
        soup=self.page('/automatic-applications?view=covers')
        for id in [first,second]:
            for tail in ['', '/pdf','/docx']:self.assertIsNotNone(soup.select_one(f'a[href="/application-autonomy/covers/{id}{tail}"]'))
    def test_empty_covers_and_attention_states_are_friendly(self):
        self.assertIn('No ready cover letters',self.page('/automatic-applications?view=covers').get_text());self.assertIn('No open jobs currently need preparation attention',self.page('/automatic-applications?view=attention').get_text())
    def failed_task(self,job,kind='cover',when='2026-01-01T00:00:00+00:00'):
        with self.engine.begin() as db:
            db.execute(text("INSERT INTO application_autonomy_tasks(day,kind,job_id,source_hash,status,created_at,finished_at,code) VALUES('2026-01-01',:kind,:job,:source,'failed',:at,:at,'fixture')"),dict(kind=kind,job=job,source='fixture-'+str(job)+kind,at=when))
    def test_attention_excludes_resolved_cover_failures_dismissed_and_closed(self):
        self.failed_task(1);self.failed_task(2);self.failed_task(3);self.failed_task(4);self.publish()
        with self.engine.begin() as db:db.exec_driver_sql("UPDATE jobs SET dismissed_at='today' WHERE id=2");db.exec_driver_sql("UPDATE jobs SET status='Expired' WHERE id=3")
        self.assertEqual(self.ids('/automatic-applications?view=attention','data-attention-job-id'),[4]);self.assertEqual(self.data()['attention_count'],1)
    def test_resolved_historical_preparation_failure_is_not_current_attention(self):
        self.failed_task(1,'preparation');self.complete(1)
        self.assertEqual(self.data()['attention_count'],0);self.assertEqual(self.ids('/automatic-applications?view=attention','data-attention-job-id'),[])
    def test_attention_lists_unique_jobs_and_has_direct_corrective_links(self):
        self.failed_task(1);self.failed_task(1,'inspection');id=a.create(1)
        with self.engine.begin() as db:db.execute(text("UPDATE browser_applications SET state='Awaiting User Information' WHERE id=:id"),{'id':id})
        soup=self.page('/automatic-applications?view=attention');self.assertEqual(len(soup.select('[data-attention-job-id]')),self.data()['attention_count']);self.assertEqual(self.data()['attention_count'],1)
        self.assertIsNotNone(soup.select_one('a[href="/jobs/1"]'));self.assertIsNotNone(soup.select_one(f'a[href="/automatic-applications/{id}"]'))
    def test_attention_is_not_truncated_to_dashboard_preview(self):
        with self.sessions() as db:
            from app.models import Job
            for id in range(7,11):db.add(Job(id=id,title='Historical role',company='Fixture',url=f'https://example.test/{id}',status='New'))
            db.commit()
        for id in range(1,11):self.failed_task(id)
        data=self.data();self.assertEqual(len(data['attention']),6);self.assertEqual(data['attention_count'],10);self.assertEqual(len(self.ids('/automatic-applications?view=attention','data-attention-job-id')),10)
    def test_cover_and_preparation_card_views_do_not_have_old_display_limits(self):
        # Count populations are independent of recent-history display limits.
        self.complete(1)
        with self.engine.begin() as db:
            for id in range(10,215):a.append_event(db,id,'Awaiting Final Approval','fixture')
        self.assertEqual(len(self.ids('/automatic-applications?view=prepared','data-preparation-id')),206)
        id=self.publish();row=cl.get(id)
        with self.engine.begin() as db:
            for index in range(101):
                columns=[key for key in row if key!='id'];values=dict(row,version_token='older-'+str(index));fields=','.join(columns);params=','.join(':'+key for key in columns)
                db.execute(text('INSERT INTO cover_letter_records('+fields+') VALUES('+params+')'),values)
        self.assertEqual(len(self.ids('/automatic-applications?view=covers','data-cover-id')),102)
    def test_corrective_forms_select_requested_job_or_safe_empty_option(self):
        self.failed_task(2);soup=self.page('/automatic-applications?job_id=2')
        for endpoint in ['/automatic-applications/prepare','/application-autonomy/covers/generate']:
            selected=soup.select_one('form[action="'+endpoint+'"] select[name="job_id"] option[selected]');self.assertEqual(selected['value'],'2')
        soup=self.page('/automatic-applications?job_id=999')
        for endpoint in ['/automatic-applications/prepare','/application-autonomy/covers/generate']:
            self.assertEqual(soup.select_one('form[action="'+endpoint+'"] select[name="job_id"] option[selected]')['value'],'')
    def test_refreshes_and_card_gets_do_not_change_database_or_settings(self):
        self.complete(1);self.publish();self.failed_task(2)
        def snapshot():
            with sqlite3.connect(self.root/'db.sqlite') as db:return {table:db.execute('select * from "'+table+'"').fetchall() for table, in db.execute("select name from sqlite_master where type='table'")}
        before=snapshot()
        for _ in range(2):
            for url in ['/','/jobs?scope=all','/automatic-applications?view=prepared','/automatic-applications?view=covers','/automatic-applications?view=attention','/automatic-applications?view=history']:self.page(url)
        self.assertEqual(before,snapshot())
    def test_unknown_view_fails_safely_without_actions(self):
        self.assertEqual(self.client.get('/automatic-applications?view=submit').status_code,400)
        with patch.object(a,'launch') as launch:self.page('/automatic-applications?view=prepared');launch.assert_not_called()

class CardBrowserTests(unittest.TestCase):
    setUp=fixture.BrowserNavigationTests.setUp
    open=fixture.BrowserNavigationTests.open
    def test_cards_keyboard_navigation_and_gear_at_desktop_and_mobile_sizes(self):
        for width,columns in [(375,2),(1280,4)]:
            page=self.open('/',width);page.locator('#advanced-dashboard > summary').click();cards=page.locator('.summary-cards>a.summary-card');self.assertEqual(cards.count(),4)
            self.assertEqual(page.locator('.summary-cards').evaluate('e=>getComputedStyle(e).gridTemplateColumns.split(" ").length'),columns)
            for index in range(4):
                page.goto('http://ui.fixture/');page.locator('#advanced-dashboard > summary').click();card=page.locator('.summary-card').nth(index);card.focus();self.assertEqual(card.evaluate('e=>e===document.activeElement'),True);self.assertNotEqual(card.evaluate('e=>getComputedStyle(e).outlineStyle'),'none');expected='http://ui.fixture'+card.get_attribute('href');page.keyboard.press('Enter');page.wait_for_url(expected);page.wait_for_load_state();self.assertNotEqual(page.url,'http://ui.fixture/');self.assertTrue(page.evaluate('document.documentElement.scrollWidth<=innerWidth+1'));self.assertEqual(page.locator('.dashboard-banner').count(),1)
            page.locator('#settings-toggle').click();self.assertTrue(page.locator('#settings-menu').is_visible());page.keyboard.press('Escape');self.assertFalse(page.locator('#settings-menu').is_visible());page.close()
    def test_entire_card_is_mouse_and_touch_click_target(self):
        page=self.open();page.locator('#advanced-dashboard > summary').click();card=page.locator('.summary-card').first;card.scroll_into_view_if_needed();box=card.bounding_box();page.mouse.click(box['x']+box['width']-8,box['y']+box['height']-8);page.wait_for_url('http://ui.fixture/jobs?scope=all');self.assertIn('/jobs?scope=all',page.url)
        context=self.browser.new_context(has_touch=True,viewport={'width':375,'height':900})
        # Use the same controlled fixture transport without external traffic.
        def route(r):
            from urllib.parse import urlsplit
            if r.request.method!='GET' or not r.request.url.startswith('http://ui.fixture/'):r.abort();return
            u=urlsplit(r.request.url);response=self.client.get(u.path+('?' +u.query if u.query else ''));r.fulfill(status=response.status_code,content_type=response.headers.get('content-type','text/html'),body=response.content)
        context.route('**/*',route);mobile=context.new_page();mobile.goto('http://ui.fixture/');mobile.locator('#advanced-dashboard > summary').tap();mobile.locator('.summary-card').nth(1).tap();mobile.wait_for_url('http://ui.fixture/automatic-applications?view=prepared#preparation-history');self.assertIn('view=prepared',mobile.url);context.close()
