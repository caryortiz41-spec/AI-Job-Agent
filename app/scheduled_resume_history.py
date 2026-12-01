"""Read-only, conservative summaries of the scheduled resume worker's own logs.

Unlike resume_history, these are scheduled-worker log results, not per-document
attempts. Missing files cannot prove the timer did not run; no scheduler state
is written or retried here.
"""
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo
import re

ROOT = Path(__file__).resolve().parents[1]
TZ = ZoneInfo('America/New_York')
DAYS = 7
LOG_PATTERN = re.compile(r'^(\d{8})_\d{6}_\d+\.log$')
SUMMARY = re.compile(r'Resume preparation finished: (\d+) completed, (\d+) failed\.')
QUEUE = re.compile(r'Queue intake: \d+; prepared attempts: \d+; failures: (\d+)')


def scheduled_resume_history(*, root=ROOT, today=None):
    today = today or datetime.now(TZ).date()
    folder = Path(root) / 'logs/resumes'
    earliest = today - timedelta(days=DAYS - 1)
    logs = {}
    if folder.is_dir():
        for file in folder.iterdir():
            match = LOG_PATTERN.fullmatch(file.name)
            if not match or not file.is_file():
                continue
            try:
                day = datetime.strptime(match.group(1), '%Y%m%d').date()
            except ValueError:
                continue
            if earliest <= day <= today:
                logs.setdefault(day, []).append(file)
    result=[]
    totals=Counter()
    for n in range(DAYS):
        day=earliest+timedelta(days=n)
        files=sorted(logs.get(day, []))
        outcomes=[]
        for file in files:
            try:
                # Logs are bounded; inspect only short summaries, never display raw lines.
                content=file.read_text(encoding='utf-8', errors='replace')[:100000]
                match=SUMMARY.search(content)
                queue=QUEUE.search(content)
                if match:
                    completed, failed = (int(x) for x in match.groups())
                    queue_failed=int(queue.group(1)) if queue else 0
                    state=('Needs attention' if failed or queue_failed else
                           'Completed work' if completed else 'No work needed')
                else:
                    state='Incomplete log'
                outcomes.append(state)
            except OSError:
                outcomes.append('Unavailable log')
        if not files:
            state='No recorded log'
        elif any(value in ('Needs attention','Incomplete log','Unavailable log') for value in outcomes):
            state='Needs attention' if 'Needs attention' in outcomes else 'Unverified'
        elif 'Completed work' in outcomes:
            state='Completed work'
        else:
            state='No work needed'
        totals[state]+=1
        result.append({'day':day.isoformat(), 'status':state,'log_count':len(files)})
    return {'days':result,'completed_work_days':totals['Completed work'],
            'no_work_days':totals['No work needed'],
            'attention_days':totals['Needs attention'],
            'unverified_days':totals['Unverified'],
            'no_log_days':totals['No recorded log']}
