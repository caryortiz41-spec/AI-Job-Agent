"""Bounded scheduled resume runner. Never sends documents or submits applications."""
import argparse
from datetime import datetime
from pathlib import Path
import sys
from app import automation_reliability as reliability

ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--limit', type=int, default=1)
    args = parser.parse_args()
    if not 1 <= args.limit <= 10:
        parser.error('--limit must be between 1 and 10')
    with reliability.scheduled_lock() as free:
        if not free:
            print('Search or resume preparation is active; resume run deferred, not discarded.')
            raise SystemExit(reliability.TEMPORARY)
        workflow = reliability.Workflow('resumes')
        if workflow.completed:
            print('Today\'s scheduled resumes are already prepared.')
            return
        if not workflow.start():
            raise SystemExit(1)
        def prepare():
            log = ROOT / 'logs/resumes' / (datetime.now().strftime('%Y%m%d_%H%M%S_%f') + '.log')
            return reliability.process([sys.executable, '-B', '-u', '-m', 'app.auto_resume_runner',
                                        '--limit', str(args.limit), '--scheduled'],
                                       cwd=ROOT, log_path=log, timeout=1600)
        workflow.stage('prepare', prepare)
        code = workflow.finish()
        if code:
            print('Resume preparation needs review; existing documents are preserved.' if code == 1 else
                  'Resume preparation deferred; existing documents are preserved.')
            raise SystemExit(code)
        print('Scheduled resume preparation completed; no documents sent.')


if __name__ == '__main__':
    main()
