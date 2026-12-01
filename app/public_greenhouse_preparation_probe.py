"""Read-only preparation smoke test on one explicitly named public Greenhouse URL.

Synthetic values only. The browser loads anonymous GET resources, then goes
offline before staging any test data. No employer writes, no real resumes.
"""
import json
from datetime import datetime,timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from app.application_browser.engine import prepare
from app.controlled_submission import LIVE_RELEASE_AUTHORIZATION

ROOT=Path(__file__).resolve().parents[1]
OUTPUT=ROOT/'data/application_readiness/upstack_synthetic_preparation_latest.json'
URL='https://job-boards.greenhouse.io/upstack/jobs/5441153008'

def public_summary(result):
    safe={'checked_at':datetime.now(timezone.utc).isoformat(),
          'mode':'synthetic_public_preparation_only',
          'live_release_locked':LIVE_RELEASE_AUTHORIZATION is None,
          'employer_submissions_attempted':False,
          'candidate_values_included':False,
          'platform':result.get('platform'),
          'state':result.get('state'),
          'submission_disabled':result.get('submission_disabled'),
          'partial_public_rendering':result.get('partial_public_rendering'),
          'staged_field_names':sorted({r.get('field') for r in result.get('filled',[]) if r.get('field')}),
          'issue_field_names':sorted({r.get('field') for r in result.get('issues',[]) if r.get('field')})}
    safe['success']= (safe['state']=='Manual Application Required'
        and safe['submission_disabled'] is True
        and safe['platform']=='Greenhouse (offline preparation only)'
        and set(('first_name','last_name','email','resume')).issubset(safe['staged_field_names']))
    return safe

def run(output=OUTPUT):
    with TemporaryDirectory(prefix='genesis-greenhouse-test-') as folder:
        resume=Path(folder)/'synthetic-resume.pdf'
        resume.write_bytes(b'%PDF-1.4\n% synthetic test-only, not a real resume\n%%EOF\n')
        source={'sha256':'synthetic-public-probe',
                'fields':{key:{'value':value,'source':'synthetic fixture'}
                   for key,value in {'first_name':'Test','last_name':'Candidate',
                                     'email':'test@example.invalid'}.items()}}
        result=prepare(URL,source,{},resume)
    summary=public_summary(result)
    path=Path(output);path.parent.mkdir(parents=True,exist_ok=True)
    temp=path.with_suffix(path.suffix+'.tmp')
    temp.write_text(json.dumps(summary,indent=2)+'\n')
    temp.replace(path)
    print('UPSTACK synthetic preparation:',summary['state'],
          'staged:',','.join(summary['staged_field_names']),
          'success:',summary['success'],'submissions: 0')
    if not summary['success']:raise RuntimeError('Public preparation did not pass acceptance checks')
    return summary

if __name__=='__main__':run()
