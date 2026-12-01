"""Read-only tests for crash/unknown-outcome application reconciliation."""
import unittest
from tempfile import TemporaryDirectory
from pathlib import Path
from sqlalchemy import create_engine,text
from app import controlled_submission as pilot
from app.application_recovery_check import snapshot

class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.tmp=TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db=create_engine('sqlite:///'+str(Path(self.tmp.name)/'fixture.db'))
        self.addCleanup(self.db.dispose)
        pilot.migrate(self.db)

    def add(self,state,number):
        with self.db.begin() as db:
            db.execute(text("""INSERT INTO pilot_packages
              (id,job_id,posting_key,version,package_json,review_token,created_at)
              VALUES(:id,:job,:key,'version','{}','token','2026-11-21T00:00:00+00:00')"""),
              dict(id=number,job=number,key=f'https://example.invalid/{number}'))
            pilot.event(db,number,'PREPARED')
            pilot.event(db,number,'READY_FOR_REVIEW')
            if state in ('AUTHORIZED','SUBMITTING','UNKNOWN_OUTCOME','SUBMITTED_VERIFIED'):
                pilot.event(db,number,'AUTHORIZED')
            if state in ('SUBMITTING','UNKNOWN_OUTCOME','SUBMITTED_VERIFIED'):
                pilot.event(db,number,'SUBMITTING')
            if state in ('UNKNOWN_OUTCOME','SUBMITTED_VERIFIED'):
                pilot.event(db,number,state)

    def test_empty_is_safe(self):
        report=snapshot(self.db)
        self.assertEqual(report['total_packages'],0)
        self.assertFalse(report['needs_reconciliation'])

    def test_uncertain_inflight_and_verified_are_distinct(self):
        for number,state in enumerate(('AUTHORIZED','SUBMITTING','UNKNOWN_OUTCOME','SUBMITTED_VERIFIED','READY_FOR_REVIEW'),1):
            self.add(state,number)
        before=self.events()
        report=snapshot(self.db)
        self.assertEqual((report['verified'],report['unknown'],report['in_flight']),(1,1,2))
        self.assertEqual({item['package_id'] for item in report['needs_reconciliation']},{1,2,3})
        self.assertEqual(self.events(),before)

    def events(self):
        with self.db.connect() as db:
            return db.execute(text('SELECT count(*) FROM pilot_events')).scalar()

if __name__=='__main__':
    unittest.main()
