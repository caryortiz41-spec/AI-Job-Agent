"""Read-only panel populations, exact ID lookup, and accessible navigation."""
import json,subprocess,unittest
from datetime import date,timedelta
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit,parse_qs
from bs4 import BeautifulSoup
from sqlalchemy import text
from starlette.requests import Request
from app import main,card_views,controlled_submission
from app.ui_context import overview
import test_job_queues_phase3c as fixture

ROOT=Path(__file__).resolve().parents[1]

class PanelTests(unittest.TestCase):
    def setUp(self):
        helper=fixture.JobQueueTests();helper.setUp();self.addCleanup(helper.doCleanups)
        self.engine=helper.engine;self.sessions=helper.sessions;self.snapshot=helper.snapshot
        with self.engine.begin() as db:
            for name in ('company','title','updated_at'):db.exec_driver_sql('ALTER TABLE browser_applications ADD COLUMN '+name+' TEXT')
            db.exec_driver_sql("UPDATE browser_applications SET company='Fixture',title='Local form',updated_at='2026-01-01'")
            db.exec_driver_sql('CREATE TABLE browser_application_events(id INTEGER PRIMARY KEY,application_id INTEGER,state TEXT,occurred_at TEXT,code TEXT)')
            db.exec_driver_sql("INSERT INTO browser_application_events VALUES(1,1,'Awaiting Final Approval','2026-01-01','fixture'),(2,1,'Awaiting Final Approval','2026-01-02','fixture'),(3,2,'Awaiting Final Approval','2026-01-01','fixture')")
            db.exec_driver_sql('CREATE TABLE cover_letter_records(id INTEGER PRIMARY KEY,job_id INTEGER,status TEXT,created_at TEXT)')
            db.exec_driver_sql("INSERT INTO cover_letter_records VALUES(1,3,'ready','2026-01-01'),(2,3,'ready','2026-01-02'),(3,3,'requires_correction','2026-01-03')")
            db.exec_driver_sql('CREATE TABLE attorney_report_evidence_ledger(id INTEGER PRIMARY KEY,payload_json TEXT)')
            db.exec_driver_sql("INSERT INTO attorney_report_evidence_ledger VALUES(1,'original evidence')")
            for id,score in [(1,84),(2,95),(3,85),(4,90),(5,95),(6,None),(7,97),(8,99),(9,40)]:
                db.execute(text('UPDATE jobs SET match_score=:score WHERE id=:id'),{'id':id,'score':score})
            for id,days in [(2,-1),(3,0),(7,7),(4,8),(8,-1)]:
                db.execute(text('UPDATE jobs SET follow_up_date=:due WHERE id=:id'),{'id':id,'due':(date.today()+timedelta(days=days)).isoformat()})
            db.exec_driver_sql("INSERT INTO jobs(id,title,company,status,url,dismissal_revision) VALUES(249,'Applied historical job','Fixture','Applied','https://example.invalid/249',0)")
        real_overview=patch.object(main,'dashboard_overview',overview);real_overview.start();self.addCleanup(real_overview.stop)
    def request(self,path='/jobs'):
        return Request({'type':'http','method':'GET','scheme':'http','path':urlsplit(path).path,'query_string':urlsplit(path).query.encode(),'headers':[(b'host',b'localhost')],'server':('localhost',80)})
    def page(self,url='/jobs',**kwargs):
        params={key:values[-1] for key,values in parse_qs(urlsplit(url).query).items()}
        for key in ('page','page_size','min_salary','min_match'):
            if key in params:params[key]=int(params[key])
        if 'remote' in params:params['remote']=params['remote']=='true'
        params.update(kwargs)
        return main.dashboard(self.request(url),**params)
    def test_home_cards_match_historical_records_without_changing_definitions(self):
        r=self.page('/');cards=BeautifulSoup(r.body,'html.parser').select('.summary-card')
        self.assertEqual(len(cards),4)
        for card in cards:
            self.assertEqual(card.name,'a');self.assertEqual(card.select('a,button,input,select,textarea'),[])
            href=card['href'];count=int(card.strong.get_text())
            if href.startswith('/jobs'):self.assertEqual(self.page(href).context['filtered'],count)
            else:
                view=parse_qs(urlsplit(href).query)['view'][0]
                with self.engine.connect() as db:self.assertEqual(len(card_views.records(db,view)),count)
        self.assertEqual([int(c.strong.get_text()) for c in cards[:3]],[10,2,2])
    def test_every_jobs_panel_destination_matches_its_count(self):
        for kwargs in ({},{'queue':'all'},{'q':'Manager 1'},{'queue':'dismissed'},{'queue':'all','min_match':95}):
            r=self.page(**kwargs);cards=BeautifulSoup(r.body,'html.parser').select('a.metric-card')
            self.assertEqual(len(cards),8)
            for card in cards:
                self.assertEqual(card.select('a,button,input,select,textarea'),[])
                dest=self.page(card['href']);self.assertEqual(dest.status_code,200)
                self.assertEqual(dest.context['filtered'],int(card.strong.get_text()),card['href'])
    def test_saved_score_filter_and_pagination_keep_active_exclusions(self):
        r=self.page('/jobs',min_match=85,page_size=1)
        self.assertEqual(r.context['filtered'],2)
        ids=set()
        for page in (1,2):ids.update(j.id for j in self.page('/jobs',min_match=85,page_size=1,page=page).context['jobs'])
        self.assertEqual(ids,{3,7});self.assertNotIn(249,ids);self.assertNotIn(8,ids)
        self.assertEqual(parse_qs(urlsplit(r.context['next_page_url']).query)['min_match'],['85'])
    def test_global_application_summary_replaces_reminders(self):
        r=self.page('/jobs',q='matches nothing');soup=BeautifulSoup(r.body,'html.parser')
        self.assertIsNone(soup.select_one('#followup-center'))
        cards=soup.select('a.lifecycle-card');self.assertEqual(len(cards),5)
        for card in cards:self.assertEqual(self.page(card['href']).context['filtered'],int(card.strong.get_text()))
    def test_marked_applied_panel_includes_dismissed_manual_reports(self):
        with self.engine.begin() as db:db.exec_driver_sql("UPDATE jobs SET status='Applied' WHERE id=8")
        card=BeautifulSoup(self.page().body,'html.parser').select('a.metric-card')[2]
        self.assertEqual(int(card.strong.get_text()),3)
        self.assertEqual({j.id for j in self.page(card['href']).context['jobs']},{2,8,249})
    def test_exact_id_lookup_across_all_queues_and_open_action(self):
        for id in (1,8,249):
            r=main.lookup_job(self.request('/jobs/lookup'),str(id));soup=BeautifulSoup(r.body,'html.parser')
            self.assertEqual(r.status_code,200);self.assertIsNotNone(soup.select_one(f'a[href="/jobs/{id}"]'))
            self.assertIn('Open Job #'+str(id),soup.get_text())
        form=BeautifulSoup(self.page().body,'html.parser').select_one('form[action="/jobs/lookup"]')
        self.assertEqual(form['method'],'get');self.assertEqual(form.select_one('label')['for'],'lookup-job-id')
        self.assertEqual(form.select_one('input')['name'],'job_id')
    def test_invalid_and_missing_ids_are_explicit_and_safe(self):
        for value in ('','0','-1','249.0','2e2','abc','1 OR 1=1','9'*30,'<script>bad</script>'):
            r=main.lookup_job(self.request('/jobs/lookup'),value);soup=BeautifulSoup(r.body,'html.parser')
            self.assertEqual(r.status_code,400);self.assertIn('positive whole number',soup.select_one('[role=alert]').get_text());self.assertNotIn('<script>bad</script>',r.body.decode())
        r=main.lookup_job(self.request('/jobs/lookup'),'999999')
        self.assertEqual(r.status_code,404);self.assertIn('No saved job found for Job ID 999999',r.body.decode())
    def test_lookup_static_route_precedes_numeric_details_route(self):
        paths=[getattr(r,'path','') for r in main.app.routes]
        self.assertLess(paths.index('/jobs/lookup'),paths.index('/jobs/{job_id}'))
    def test_tabs_keep_urls_selected_state_and_all_filters(self):
        r=self.page('/jobs',queue='applied',min_match=85,q='Manager',sort='match')
        soup=BeautifulSoup(r.body,'html.parser');nav=soup.select_one('nav.job-queue-tabs')
        self.assertEqual(len(nav.select('a')),5);selected=nav.select_one('a[aria-current=page]')
        self.assertEqual(parse_qs(urlsplit(selected['href']).query)['queue'],['applied'])
        for a in nav.select('a'):
            p=parse_qs(urlsplit(a['href']).query);self.assertEqual(p['min_match'],['85']);self.assertEqual(p['q'],['Manager']);self.assertEqual(p['sort'],['match'])
    def test_navigation_preserves_every_record_attorney_evidence_and_live_lock(self):
        before=self.snapshot()
        for url in ('/','/jobs','/jobs?queue=applied','/jobs?scope=all','/jobs?min_match=85','/jobs?scope=all&followup=overdue'):
            r=self.page(url)
            for a in BeautifulSoup(r.body,'html.parser').select('a.metric-card'):
                self.page(a['href'])
        for id in ('249','8','missing'):main.lookup_job(self.request('/jobs/lookup'),id)
        self.assertEqual(before,self.snapshot());self.assertIsNone(controlled_submission.LIVE_RELEASE_AUTHORIZATION)
    def test_space_activation_without_interfering_with_native_enter_or_settings(self):
        node=ROOT/'.venv/lib/python3.12/site-packages/playwright/driver/node'
        script=r'''
const fs=require('fs'), vm=require('vm'), assert=require('assert');
const handlers={};let clicked=0,prevented=0;
const card={click:()=>clicked++};card.closest=()=>card;
const document={addEventListener:(k,fn)=>handlers[k]=fn,getElementById:()=>null};
vm.runInNewContext(fs.readFileSync(process.argv[1],'utf8'),{document});
function press(key,extra={}){handlers.keydown(Object.assign({key,target:card,preventDefault:()=>prevented++},extra));}
press(' ');assert.equal(clicked,1);assert.equal(prevented,1);
press(' ',{repeat:true});assert.equal(clicked,1);assert.equal(prevented,2);
press('Enter');assert.equal(clicked,1);assert.equal(prevented,2);
press(' ',{ctrlKey:true});assert.equal(clicked,1);assert.equal(prevented,2);
press(' ',{target:{closest:()=>null}});assert.equal(clicked,1);
console.log('Space activates once; Enter/modifiers/non-card controls retain native behavior');
'''
        r=subprocess.run([str(node),'-e',script,str(ROOT/'app/static/site.js')],capture_output=True,text=True,timeout=10)
        self.assertEqual(r.returncode,0,r.stderr)

class PanelBrowserTests(unittest.TestCase):
    def setUp(self):
        import test_dashboard_phase2c as fixture
        fixture.BrowserNavigationTests.setUp(self)
    def test_jobs_card_hover_focus_enter_space_and_selected_tabs(self):
        import test_dashboard_phase2c as fixture
        for key in ('Enter','Space'):
            page=fixture.BrowserNavigationTests.open(self,'/jobs',375)
            card=page.locator('a.metric-card').nth(1);href=card.get_attribute('href')
            card.hover();self.assertEqual(card.evaluate('e=>getComputedStyle(e).cursor'),'pointer')
            card.focus();self.assertNotEqual(card.evaluate('e=>getComputedStyle(e).outlineStyle'),'none')
            page.keyboard.press(key);page.wait_for_url('http://ui.fixture'+href)
            self.assertIn('min_match=85',page.url);self.assertEqual(page.locator('nav.job-queue-tabs a[aria-current=page]').count(),1)
            self.assertEqual(page.locator('.dashboard-banner').count(),1)
            page.locator('#settings-toggle').click();self.assertTrue(page.locator('#settings-menu').is_visible());page.close()
