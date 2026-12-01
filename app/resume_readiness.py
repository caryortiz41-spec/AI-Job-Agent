"""Read-only preview of the next resume timer run. Does not trigger work."""
from datetime import datetime
from pathlib import Path
import json
import subprocess
from urllib.request import urlopen
from zoneinfo import ZoneInfo
from app.auto_resume import select_resume_candidates
from app.resume_failure_guard import repeated_validation_failures

LOCAL = ZoneInfo('America/New_York')
TIMER = 'ai-job-agent-resumes.timer'
SERVICE = 'ai-job-agent-resumes.service'
SELECTION = Path(__file__).resolve().parents[1] / 'data/automation_reliability/resumes_selection.json'


def _systemd(unit, fields):
    """Get fixed, non-mutating systemd properties; report unavailable on failure."""
    try:
        result = subprocess.run(['systemctl','--user','show',unit,*('--property='+f for f in fields)],
                                capture_output=True,text=True,timeout=3,check=False)
        if result.returncode != 0:
            return {}
        return dict(line.split('=',1) for line in result.stdout.splitlines() if '=' in line)
    except (OSError, subprocess.SubprocessError):
        return {}


def _ollama_status():
    try:
        with urlopen('http://127.0.0.1:11434/api/tags',timeout=2) as response:
            return 'Responding' if response.status == 200 else 'Unverified'
    except (OSError, TimeoutError):
        return 'Not responding'


def selection_health(*, eligible_ids, deferred_ids, path=SELECTION, today=None):
    """Read-only warning about a same-day immutable selection cache.

    Never mutate daily selection or replace old IDs with new ones; that would
    permit additional AI/document attempts within a daily retry window.
    """
    date=today or datetime.now(LOCAL).date().isoformat()
    try:
        if not path.exists():
            return {'status':'Not selected today','ids':[]}
        data=json.loads(path.read_text(encoding='utf-8'))
        if not isinstance(data,dict) or not isinstance(data.get('ids'),list):
            return {'status':'Invalid saved selection','ids':[]}
        if data.get('day')!=date:
            return {'status':'Not selected today','ids':[]}
        ids=data['ids']
        if not all(isinstance(value,int) and not isinstance(value,bool) for value in ids):
            return {'status':'Invalid saved selection','ids':[]}
        if not ids:return {'status':'No candidates selected today','ids':[]}
        blocked=[job_id for job_id in ids if job_id not in eligible_ids or job_id in deferred_ids]
        return {'status':'Contains no-longer-eligible jobs' if blocked else 'Matches current eligibility',
                'ids':ids,'blocked_ids':blocked}
    except (OSError,ValueError):
        return {'status':'Unreadable saved selection','ids':[]}


def readiness(*, candidates=None, deferred=None, timer=None, service=None, ollama=None, selection=None):
    """All previews are provisional: queue-approved tasks may take priority.

    A prior failed service result signals historical attention, not a known
    future permanent blocker. No schedule, receipts, jobs or queue are changed.
    """
    if candidates is None:
        candidates=select_resume_candidates(limit=50)
    if deferred is None:
        deferred=repeated_validation_failures([row['job_id'] for row in candidates])
    if timer is None:
        timer=_systemd(TIMER,('ActiveState','UnitFileState','NextElapseUSecRealtime'))
    if service is None:
        service=_systemd(SERVICE,('ActiveState','Result'))
    if ollama is None:
        ollama=_ollama_status()
    available=[row for row in candidates if row['job_id'] not in deferred]
    # Resume drafting eligibility is not application authorization.
    awaiting_application_approval=sum(row.get('eligibility') == 'needs_approval' for row in available)
    if selection is None:
        selection=selection_health(eligible_ids={r['job_id'] for r in candidates},deferred_ids=set(deferred))
    state=timer.get('ActiveState','Unknown')
    enabled=timer.get('UnitFileState','Unknown')
    next_run=timer.get('NextElapseUSecRealtime') or 'Unavailable'
    notices=[]
    if state != 'active' or enabled not in ('enabled','enabled-runtime'):
        notices.append('Resume timer is not confirmed active and enabled.')
    if not available:
        notices.append('No eligible non-deferred resume candidates currently found.')
    if deferred:
        notices.append(f'{len(deferred)} eligible candidate(s) temporarily deferred for validation review.')
    if service.get('Result') not in (None,'','success'):
        notices.append('Most recent scheduled service result needs review; it does not prove the next run will fail.')
    if ollama != 'Responding':
        notices.append('Local Ollama endpoint is not confirmed responding.')
    if selection['status'] in ('Contains no-longer-eligible jobs','Invalid saved selection','Unreadable saved selection'):
        notices.append("Today's cached resume selection needs review; scheduled retries will not silently replace it.")
    return {'timer_state':state,'timer_enabled':enabled,'next_run':next_run,
            'service_result':service.get('Result','Unknown'), 'ollama':ollama,
            'eligible_count':len(candidates),'ready_count':len(available),
            'application_review_count':awaiting_application_approval,
            'selection_status':selection['status'],
            'deferred_count':len(deferred),
            'next_candidate':{'job_id':available[0]['job_id'],
                              'company':available[0].get('company'),
                              'title':available[0].get('title'),
                              'eligibility':available[0].get('eligibility','Unknown')} if available else None,
            'notices':notices}
