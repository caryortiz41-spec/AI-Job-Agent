"""Only two official matching sources may archive an otherwise active job."""
import unittest
from sqlalchemy import create_engine,text
from tempfile import TemporaryDirectory
from pathlib import Path
from app.greenhouse_stale_reconcile import posting_identity,run,archive_confirmed

class FakeResponse:
    def __init__(self,data=None,url='',status=200):
        self.data=data;self.url=url;self.status_code=status
    def raise_for_status(self):
        if self.status_code>=400:raise ValueError('HTTP error')
    def json(self):return self.data

class StaleReconciliationTests(unittest.TestCase):
    def setUp(self):
        self.tmp=TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.db=create_engine('sqlite:///'+str(Path(self.tmp.name)/'test.db'))
        self.addCleanup(self.db.dispose)
        with self.db.begin() as db:
            db.exec_driver_sql('''CREATE TABLE jobs(
                id INTEGER PRIMARY KEY,company TEXT,title TEXT,description TEXT,
                url TEXT,status TEXT,source TEXT,dismissed_at TEXT,match_score REAL,category TEXT)''')
            for id,slug,remote,status in [
              (1,'testboard',101,'New'),
              (2,'testboard',102,'New'),
              (3,'otherboard',301,'Interested'),
              (4,'testboard',104,'Applied')]:
                db.execute(text('''INSERT INTO jobs VALUES(:id,'Example','IT Manager','description',
                    :url,:status,'Greenhouse',NULL,87,'IT Management')'''),
                    {'id':id,'status':status,
                     'url':f'https://job-boards.greenhouse.io/{slug}/jobs/{remote}'})
        self.api_calls=[]
        self.post_calls=[]
    def api(self,url,**kwargs):
        self.api_calls.append(url)
        if 'testboard' in url:
            return FakeResponse({'jobs':[{'id':102}]})
        return FakeResponse({'jobs':[{'id':999}]})
    def post(self,url,**kwargs):
        self.post_calls.append(url)
        if url.endswith('/101'):
            return FakeResponse(url='https://job-boards.greenhouse.io/testboard?error=true')
        if url.endswith('/301'):
            return FakeResponse(url='https://job-boards.greenhouse.io/otherboard/jobs/301')
        raise AssertionError('Active IDs must not be probed')
    def test_scan_two_sources_only_and_one_api_read_per_board(self):
        r=run(target=self.db,api_get=self.api,posting_get=self.post,output=None)
        self.assertEqual((r['checked'],r['confirmed_removed'],r['archived']),(3,1,0))
        self.assertEqual(len(self.api_calls),2)
        self.assertEqual(len(self.post_calls),2)
    def test_confirmed_only_is_expired_with_append_only_evidence(self):
        r=run(target=self.db,api_get=self.api,posting_get=self.post,archive=True,output=None)
        self.assertEqual(r['archived'],1)
        with self.db.connect() as db:
            rows=db.execute(text('SELECT id,status FROM jobs ORDER BY id')).all()
            self.assertEqual(rows,[(1,'Expired'),(2,'New'),(3,'Interested'),(4,'Applied')])
            audit=db.execute(text('SELECT job_id,previous_status FROM greenhouse_stale_events')).all()
            self.assertEqual(audit,[(1,'New')])
        self.assertEqual(archive_confirmed(r,target=self.db),0)
    def test_changed_url_cannot_be_archived_using_stale_evidence(self):
        r=run(target=self.db,api_get=self.api,posting_get=self.post,output=None)
        with self.db.begin() as db:
            db.execute(text("UPDATE jobs SET url=url||'?changed=1' WHERE id=1"))
        self.assertEqual(archive_confirmed(r,target=self.db),0)
    def test_active_queue_application_is_not_expired(self):
        with self.db.begin() as db:
            db.exec_driver_sql('CREATE TABLE application_queue(job_id INTEGER,state TEXT)')
            db.execute(text("INSERT INTO application_queue VALUES(1,'preparing')"))
        r=run(target=self.db,api_get=self.api,posting_get=self.post,archive=True,output=None)
        self.assertEqual(r['archived'],0)
        with self.db.connect() as db:
            self.assertEqual(db.execute(text('SELECT status FROM jobs WHERE id=1')).scalar(),'New')
    def test_prior_pilot_authorization_is_not_archived(self):
        with self.db.begin() as db:
            db.exec_driver_sql('CREATE TABLE pilot_packages(id INTEGER PRIMARY KEY,job_id INTEGER)')
            db.exec_driver_sql('CREATE TABLE pilot_events(package_id INTEGER,state TEXT)')
            db.execute(text('INSERT INTO pilot_packages VALUES(3,1)'))
            db.execute(text("INSERT INTO pilot_events VALUES(3,'AUTHORIZED')"))
        r=run(target=self.db,api_get=self.api,posting_get=self.post,archive=True,output=None)
        self.assertEqual(r['archived'],0)
    def test_manual_application_started_is_not_archived(self):
        with self.db.begin() as db:
            db.exec_driver_sql('CREATE TABLE manual_application_events(job_id INTEGER,event_type TEXT)')
            db.execute(text("INSERT INTO manual_application_events VALUES(1,'APPLICATION_STARTED')"))
        r=run(target=self.db,api_get=self.api,posting_get=self.post,archive=True,output=None)
        self.assertEqual(r['archived'],0)
    def test_bad_host_or_bad_path_is_never_inspected(self):
        for url in ('http://job-boards.greenhouse.io/testboard/jobs/101',
                    'https://attacker.example/testboard/jobs/101',
                    'https://job-boards.greenhouse.io/testboard',
                    'https://job-boards.greenhouse.io/testboard/jobs/notanid'):
            self.assertIsNone(posting_identity(url))
if __name__=='__main__':unittest.main()
