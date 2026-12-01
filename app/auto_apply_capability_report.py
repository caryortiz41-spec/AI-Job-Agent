"""Read-only report of current high-scoring live employer form compatibility.

Reads career-profile work-area terms locally; never places them into an employer form, sets policy or submits.
"""
import json,os,hashlib
from concurrent.futures import ThreadPoolExecutor,as_completed
from datetime import datetime,timezone
from pathlib import Path
from urllib.parse import urlsplit
from sqlalchemy import text
from app.database import engine
from app.application_browser.greenhouse_js_preflight import verify
from app.application_eligibility import load_rules
from app.standing_match_screen import screen as preliminary_screen
from app.ai_matcher import RESUME_PATH

ROOT=Path(__file__).resolve().parents[1]
OUTPUT=ROOT/'data/application_readiness/live_submission_capability_latest.json'

def scan(*,probe=verify,db_engine=engine,max_workers=2):
    rules=load_rules()
    try:profile=RESUME_PATH.read_text(encoding='utf-8')
    except OSError:profile=''
    with db_engine.connect() as db:
        jobs=[dict(r) for r in db.execute(text('''SELECT id,title,company,description,url,match_score,category,
            salary_min,salary_max,location,status FROM jobs WHERE dismissed_at IS NULL
            AND status IN ('New','Interested') AND match_score>=:score
            ORDER BY match_score DESC,id ASC LIMIT 25'''),
            {'score':rules['minimum_match_score']}).mappings()]
    def check(job):
        assessment=preliminary_screen(job,profile,rules)
        host=urlsplit(job.get('url') or '').hostname
        if host not in ('job-boards.greenhouse.io','boards.greenhouse.io'):
            capability={'supported':False,'reason':'UNSUPPORTED_PLATFORM'}
        else:
            try:
                result=probe(job['url'])
                capability={'supported':bool(result['supported']),'reason':str(result['reason'])}
                if result.get('reason')=='UNMAPPED_REQUIRED_FIELDS':
                    count=result.get('unmapped_required_count')
                    if type(count) is int and 0<=count<=100:
                        capability['unmapped_required_count']=count
                        visible=result.get('unmapped_required_visible_count')
                        if type(visible) is int and 0<=visible<=count:
                            capability['unmapped_required_visible_count']=visible
                        identified=result.get('unmapped_required_identified_count')
                        anonymous=result.get('unmapped_required_anonymous_count')
                        if (type(identified) is int and type(anonymous) is int and
                            0<=identified<=count and 0<=anonymous<=count and
                            identified+anonymous==count):
                            capability['unmapped_required_identified_count']=identified
                            capability['unmapped_required_anonymous_count']=anonymous
                        internals=result.get('unmapped_required_select_widget_internal_count')
                        if (type(internals) is int and 0<=internals<=count and
                            type(anonymous) is int and internals<=anonymous):
                            capability['unmapped_required_select_widget_internal_count']=internals
                        counts={key:result.get(key) for key in (
                            'identified_custom_selection_count',
                            'identified_multiline_answer_count',
                            'identified_other_control_count')}
                        if (type(identified) is int and
                            all(type(v) is int and 0<=v<=identified for v in counts.values())
                            and sum(counts.values())==identified):
                            capability.update(counts)
                        kinds=result.get('unmapped_required_controls_by_type')
                        names={'selection_controls','text_controls','file_controls','other_controls'}
                        if (isinstance(kinds,dict) and set(kinds)==names and
                            all(type(v) is int and 0<=v<=100 for v in kinds.values()) and
                            sum(kinds.values())==count):
                            capability['unmapped_required_controls_by_type']=kinds
            except Exception as exc:
                capability={'supported':False,'reason':'READ_ONLY_PROBE_FAILED_'+type(exc).__name__}
        salary=job['salary_min'];max_salary=job['salary_max']
        if salary is None and max_salary is None:
            salary_reason='Salary not listed; user review required'
        elif max_salary is not None and max_salary<rules['minimum_annual_salary']:
            salary_reason='Listed maximum below salary floor'
        elif salary is None or salary<rules['minimum_annual_salary']:
            salary_reason='Salary floor is not confirmed'
        else:salary_reason=None
        return {'job_id':job['id'],'company':job['company'],'title':job['title'],
                'preliminary_score':job['match_score'],
                'posting_url_sha256':hashlib.sha256((job.get('url') or '').encode()).hexdigest(),
                'salary_review':salary_reason,
                'category_review':job['category'] not in rules['approved_categories'],
                'preliminary_screen_passed':assessment['eligible_for_submission_checks'],
                'preliminary_screen_reasons':assessment['reasons'],
                'qualification_verified':False,
                'form_supported':capability['supported'],'form_reason':capability['reason'],
                'unmapped_required_count':capability.get('unmapped_required_count'),
                'unmapped_required_controls_by_type':capability.get('unmapped_required_controls_by_type'),
                'unmapped_required_visible_count':capability.get('unmapped_required_visible_count'),
                'unmapped_required_identified_count':capability.get('unmapped_required_identified_count'),
                'unmapped_required_anonymous_count':capability.get('unmapped_required_anonymous_count'),
                'unmapped_required_select_widget_internal_count':capability.get('unmapped_required_select_widget_internal_count'),
                'identified_custom_selection_count':capability.get('identified_custom_selection_count'),
                'identified_multiline_answer_count':capability.get('identified_multiline_answer_count'),
                'identified_other_control_count':capability.get('identified_other_control_count'),
                'note':'Preliminary screening is not independently verified qualifications. Duplicate, resume, and required-answer checks remain separate.'}
    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        pending=[pool.submit(check,job) for job in jobs]
        rows=[f.result() for f in as_completed(pending)]
    rows.sort(key=lambda r:(-r['preliminary_score'],r['job_id']))
    return {'generated_at':datetime.now(timezone.utc).isoformat(),
            'mode':'anonymous_read_only_browser_get',
            'job_count':len(rows),
            'form_supported_count':sum(bool(r['form_supported']) for r in rows),
            'preliminary_screen_passed_count':sum(bool(r['preliminary_screen_passed']) for r in rows),
            'candidate_values_entered':False,'applications_sent':0,'rows':rows}

def save(result,path=OUTPUT):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    temp=path.with_suffix(path.suffix+'.tmp')
    temp.write_text(json.dumps(result,indent=2)+'\n')
    os.replace(temp,path)
    return result

def latest(path=OUTPUT):
    try:
        saved=json.loads(Path(path).read_text())
        if saved.get('mode')=='anonymous_read_only_browser_get':return saved
    except (OSError,ValueError,TypeError):pass
    return None

def posting_alerts(jobs,path=OUTPUT,now=None):
    """Only alert on a fresh, exact-URL-bound failed read-only employer check."""
    from datetime import timedelta
    saved=latest(path)
    if not saved:return {}
    try:
        observed=datetime.fromisoformat(saved['generated_at'])
        at=now or datetime.now(timezone.utc)
        if observed.tzinfo is None or not timedelta(0)<=at-observed<=timedelta(hours=36):
            return {}
    except (KeyError,ValueError,TypeError):return {}
    expected={int(job['id']):hashlib.sha256((job.get('url') or '').encode()).hexdigest()
              for job in jobs}
    return {r['job_id']:'Employer posting may no longer be available'
        for r in saved.get('rows',[])
        if r.get('job_id') in expected
        and r.get('posting_url_sha256')==expected[r['job_id']]
        and r.get('form_reason') in ('POSTING_REDIRECTED_OR_REMOVED','POSTING_UNAVAILABLE')}

if __name__=='__main__':
    r=save(scan())
    print('READ_ONLY_COMPATIBILITY_JOBS',r['job_count'],
          'SUPPORTED_LIVE_FORMS',r['form_supported_count'],
          'APPLICATIONS_SENT',r['applications_sent'])
