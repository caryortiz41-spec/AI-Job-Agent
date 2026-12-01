import unittest
from unittest.mock import patch
from fastapi.testclient import TestClient
from app.main import app

class AttentionViewTests(unittest.TestCase):
    def test_page_is_read_only(self):
        with TestClient(app) as client:
            response=client.get('/automatic-applications/questions/attention')
        self.assertEqual(response.status_code,200)
        self.assertIn('Needs Your Attention',response.text)
        self.assertNotIn('method="post"',response.text)

    def test_authentication_and_failed_rows(self):
        rows=[{'application_id':9,'company':'Example','title':'Engineer','state':'Awaiting Authentication',
               'questions':1,'authentication':True,'manual':1,'safe_questions':0,
               'last_category':'Safety check stopped preparation','last_at':None,
               'review_url':'/automatic-applications/9'},
              {'application_id':10,'company':'Another','title':'Admin','state':'Failed',
               'questions':0,'authentication':False,'manual':0,'safe_questions':0,
               'last_category':'Browser worker unavailable','last_at':None,
               'review_url':'/automatic-applications/10'}]
        with patch('app.application_attention.overview',return_value=rows):
            with TestClient(app) as client:
                response=client.get('/automatic-applications/questions/attention')
        self.assertIn('User action required',response.text)
        self.assertIn('Browser worker unavailable',response.text)
        self.assertNotIn('method="post"',response.text)

    def test_filter_is_validated(self):
        with TestClient(app) as client:
            response=client.get('/automatic-applications/questions/attention?category=unknown')
        self.assertEqual(response.status_code,400)

    def test_priority_and_filter_categories(self):
        from app.application_attention import classify,FILTERS
        self.assertIn('failed_preparation',FILTERS)
        base={'authentication':False,'state':'Awaiting User Information','safe_questions':1}
        self.assertEqual(classify(base)[0],'missing_answers')
        self.assertEqual(classify(dict(base,state='Failed'))[0],'failed_preparation')
        self.assertEqual(classify(dict(base,authentication=True))[0],'authentication')
        self.assertEqual(classify(dict(base,state='Application Started',safe_questions=0))[0],'manual_review')

    def test_filtered_page_uses_selected_category(self):
        with patch('app.application_attention.overview',return_value=[]) as overview:
            with TestClient(app) as client:
                response=client.get('/automatic-applications/questions/attention?category=authentication')
        self.assertEqual(response.status_code,200)
        overview.assert_called_once()
        self.assertEqual(overview.call_args.kwargs,{})
        self.assertIn('No records match this filter',response.text)

    def test_summary_counts_unique_applications_and_priority(self):
        from app.application_attention import category_counts
        rows=[{'category':'authentication'}, {'category':'authentication'},
              {'category':'failed_preparation'}, {'category':'missing_answers'},
              {'category':'manual_review'}]
        counts=category_counts(rows)
        self.assertEqual(counts,{'all':5,'authentication':2,'missing_answers':1,
                                 'failed_preparation':1,'manual_review':1})
        self.assertEqual(sum(v for k,v in counts.items() if k!='all'),counts['all'])

    def test_summary_links_remain_visible_when_filtered(self):
        with patch('app.application_attention.overview',return_value=[{
            'application_id':9,'company':'Example','title':'Engineer',
            'category':'authentication','priority':1,'priority_label':'Authentication required',
            'state':'Awaiting Authentication','questions':1,'authentication':True,
            'manual':1,'safe_questions':0,'last_category':'Preparation not finished',
            'last_at':None,'review_url':'/automatic-applications/9'}]):
            with TestClient(app) as client:
                response=client.get('/automatic-applications/questions/attention?category=failed_preparation')
        self.assertEqual(response.status_code,200)
        self.assertIn('All: 1',response.text)
        self.assertIn('Authentication: 1',response.text)
        self.assertIn('Failed preparation: 0',response.text)
        self.assertIn('category=authentication',response.text)
        self.assertIn('No records match this filter',response.text)

    def test_main_applications_shows_attention_indicator(self):
        with TestClient(app) as client:
            response=client.get('/automatic-applications')
        self.assertEqual(response.status_code,200)
        self.assertIn('id="application-attention-indicator"',response.text)
        self.assertIn('/automatic-applications/questions/attention?category=authentication',response.text)
        self.assertIn('Read-only local status',response.text)

    def test_home_dashboard_has_compact_application_attention(self):
        with TestClient(app) as client:
            response=client.get('/')
        self.assertEqual(response.status_code,200)
        self.assertIn('id="home-application-attention"',response.text)
        self.assertIn('Application review — local preparation',response.text)
        self.assertIn('category=authentication',response.text)
        self.assertIn('does not indicate employer submission',response.text)

    def test_jobs_page_remains_separate_from_home_indicator(self):
        with TestClient(app) as client:
            response=client.get('/jobs')
        self.assertEqual(response.status_code,200)
        self.assertNotIn('id="home-application-attention"',response.text)

    def test_daily_review_order_limit_and_no_mutation(self):
        from app.application_attention import daily_review
        items=[{'application_id':n,'priority':p} for n,p in
               [(1,5),(2,1),(3,3),(4,1),(5,2),(6,4),(7,5)]]
        original=[dict(row) for row in items]
        self.assertEqual([row['application_id'] for row in daily_review(items,5)],
                         [4,2,5,3,6])
        self.assertEqual(items,original)
        with self.assertRaises(ValueError):daily_review(items,11)

    def test_home_dashboard_daily_review_is_visible(self):
        with TestClient(app) as client:
            response=client.get('/')
        self.assertEqual(response.status_code,200)
        self.assertIn('id="daily-application-review"',response.text)
        self.assertIn('Daily Application Review',response.text)
        self.assertIn('not a scheduled task or employer submission',response.text)

    def test_review_progress_uses_audit_and_current_state(self):
        from sqlalchemy import create_engine,text
        from sqlalchemy.pool import StaticPool
        from app.application_attention import review_progress
        engine=create_engine('sqlite://',connect_args={'check_same_thread':False},poolclass=StaticPool)
        with engine.begin() as db:
            db.execute(text('CREATE TABLE browser_applications(id INTEGER PRIMARY KEY,state TEXT)'))
            db.execute(text('CREATE TABLE browser_application_events(id INTEGER PRIMARY KEY,application_id INTEGER,state TEXT)'))
            db.execute(text("INSERT INTO browser_applications VALUES (1,'Form Completed'),(2,'Awaiting Final Approval'),(3,'Failed'),(4,'Form Completed'),(5,'Awaiting User Information')"))
            db.execute(text("INSERT INTO browser_application_events VALUES (1,1,'Awaiting User Information'),(2,2,'Failed'),(3,3,'Failed'),(4,4,'Matched'),(5,5,'Awaiting User Information')"))
        result=review_progress(engine,[{'application_id':3},{'application_id':5}])
        self.assertEqual(result,{'cleared_locally':2,'outstanding':2,'tracked':4})

    def test_home_review_progress_explains_not_submitted(self):
        with TestClient(app) as client:
            response=client.get('/')
        self.assertEqual(response.status_code,200)
        self.assertIn('id="application-review-progress"',response.text)
        self.assertIn('does not mean an employer accepted or received',response.text)

    def test_progress_history_route_filters_and_is_read_only(self):
        with TestClient(app) as client:
            page=client.get('/automatic-applications/questions/progress-history')
            filtered=client.get('/automatic-applications/questions/progress-history?status=cleared')
            invalid=client.get('/automatic-applications/questions/progress-history?status=invalid')
        self.assertEqual(page.status_code,200)
        self.assertEqual(filtered.status_code,200)
        self.assertEqual(invalid.status_code,400)
        self.assertIn('Review Progress History',page.text)
        self.assertNotIn('method="post"',page.text)
        self.assertIn('not an employer submission log',page.text)

    def test_progress_history_timeline_expands_without_scripting_or_forms(self):
        from unittest.mock import patch
        sample=[{'application_id':7,'company':'Example','title':'Systems Engineer',
                 'status':'Outstanding','state':'Failed','category':'Failed preparation',
                 'first_issue_at':'2026-01-01','last_local_completion_at':None,
                 'review_url':'/automatic-applications/7'}]
        with patch('app.application_attention.overview',return_value=[dict(sample[0],priority_label='Failed preparation')]), \
             patch('app.application_attention.progress_history',return_value=sample), \
             patch('app.application_attention.progress_timeline',return_value={7:[
                 {'at':'2026-01-01','state':'Awaiting User Information'},
                 {'at':'2026-01-02','state':'Failed'}]}), \
             patch('app.application_attention.review_progress',return_value={
                 'cleared_locally':0,'outstanding':1,'tracked':1}):
            with TestClient(app) as client:
                response=client.get('/automatic-applications/questions/progress-history')
        self.assertEqual(response.status_code,200)
        self.assertIn('<details class="review-history-details">',response.text)
        self.assertIn('Show 2 recorded state changes',response.text)
        self.assertLess(response.text.index('<time>2026-01-01</time>'),
                        response.text.index('<time>2026-01-02</time>'))
        self.assertNotIn('method="post"',response.text)

    def test_progress_timeline_chronological_and_private_fields_excluded(self):
        from sqlalchemy import create_engine,text
        from sqlalchemy.pool import StaticPool
        from app.application_attention import progress_timeline
        db=create_engine('sqlite://',connect_args={'check_same_thread':False},poolclass=StaticPool)
        with db.begin() as con:
            con.execute(text('CREATE TABLE browser_application_events(id INTEGER PRIMARY KEY,application_id INTEGER,state TEXT,occurred_at TEXT,code TEXT,private_answer TEXT)'))
            con.execute(text("""INSERT INTO browser_application_events VALUES
                (1,7,'Awaiting User Information','2026-01-02','SECRET_CODE','SECRET_ANSWER'),
                (2,7,'Application Started','2026-01-03','HIDDEN','HIDDEN'),
                (3,7,'Form Completed','2026-01-04','OTHER','OTHER'),
                (4,7,'Failed','2026-01-05','PRIVATE','PRIVATE')"""))
        result=progress_timeline(db,[7,8])
        self.assertEqual([e['state'] for e in result[7]],
            ['Awaiting User Information','Form Completed','Failed'])
        self.assertEqual(result[8],[])
        self.assertNotIn('SECRET_ANSWER',str(result))
        self.assertNotIn('SECRET_CODE',str(result))
        self.assertEqual(len(progress_timeline(db,[7],limit_per_application=2)[7]),2)
        with self.assertRaises(ValueError):progress_timeline(db,[7],limit_per_application=101)

    def test_progress_history_requires_recorded_issue(self):
        from sqlalchemy import create_engine,text
        from sqlalchemy.pool import StaticPool
        from app.application_attention import progress_history
        db_engine=create_engine('sqlite://',connect_args={'check_same_thread':False},poolclass=StaticPool)
        with db_engine.begin() as db:
            db.execute(text('CREATE TABLE browser_applications(id INTEGER PRIMARY KEY,company TEXT,title TEXT,state TEXT)'))
            db.execute(text('CREATE TABLE browser_application_events(id INTEGER PRIMARY KEY,application_id INTEGER,state TEXT,occurred_at TEXT)'))
            db.execute(text("INSERT INTO browser_applications VALUES (1,'A','Dev','Form Completed'),(2,'B','Ops','Form Completed'),(3,'C','IT','Failed')"))
            db.execute(text("INSERT INTO browser_application_events VALUES (1,1,'Awaiting User Information','2026-01-01'),(2,1,'Form Completed','2026-01-02'),(3,2,'Form Completed','2026-01-03'),(4,3,'Failed','2026-01-04')"))
        items=progress_history(db_engine,[{'application_id':3,'priority_label':'Failed preparation','review_url':'/automatic-applications/3'}])
        self.assertEqual({item['application_id'] for item in items},{1,3})
        self.assertEqual(next(item for item in items if item['application_id']==1)['first_issue_at'],'2026-01-01')
        self.assertEqual(next(item for item in items if item['application_id']==1)['last_local_completion_at'],'2026-01-02')
