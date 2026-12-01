"""Synthetic receipt recovery; production workflow never touched by tests."""
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from app import automation_reliability as reliability
from app import workflow_stage_recovery as recovery

class StageRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.tmp=TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        (self.root/'data/automation_reliability').mkdir(parents=True)
        p=patch.object(reliability,'ROOT',self.root)
        p.start()
        self.addCleanup(p.stop)
        self.path=self.root/'data/automation_reliability/search.json'
        self.path.write_text(json.dumps({
            "day":reliability.today(),"runs":1,"status":"attention",
            "stages":{"app.lifepoint_direct_search":{"status":"attention","finished_at":"old"},
                      "other":{"status":"completed","finished_at":"original"}}}))
    def test_success_retains_failure_history_without_replaying_other_stages(self):
        calls=[]
        def run(name,stage,args):
            calls.append((name,stage,args))
            return 0
        result=recovery.recover('app.lifepoint_direct_search',runner=run)
        self.assertTrue(result['recovered'])
        state=json.loads(self.path.read_text())
        self.assertEqual(state['status'],'completed')
        self.assertEqual(state['runs'],1)
        self.assertEqual(state['stages']['other']['finished_at'],'original')
        self.assertEqual(state['stages']['app.lifepoint_direct_search']['original_failure']['status'],'attention')
        self.assertEqual(len(calls),1)

    def test_failed_retry_does_not_change_receipt(self):
        before=self.path.read_bytes()
        result=recovery.recover('app.lifepoint_direct_search',runner=lambda *args:1)
        self.assertFalse(result['recovered'])
        self.assertEqual(self.path.read_bytes(),before)

    def test_other_stages_and_stale_state_refused_without_running(self):
        calls=[]
        with self.assertRaisesRegex(ValueError,'allowlisted'):
            recovery.recover('app.verified_auto_apply',runner=lambda *x:calls.append(x))
        state=json.loads(self.path.read_text())
        state['stages']['app.lifepoint_direct_search']['status']='completed'
        self.path.write_text(json.dumps(state))
        with self.assertRaisesRegex(ValueError,'current-day attention'):
            recovery.recover('app.lifepoint_direct_search',runner=lambda *x:calls.append(x))
        self.assertEqual(calls,[])

if __name__=='__main__':
    unittest.main()
