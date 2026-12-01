"""Read-only health snapshot from existing local receipts; no worker activation."""
import json
from pathlib import Path
from app import application_automation
from app.application_attention import overview, category_counts, review_progress
from app.automation_reliability import today, health as notices, failed_assessments

ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = (('search', 'Scheduled job search'), ('resumes', 'Resume preparation'))


def workflow_snapshot(root=ROOT):
    result=[]
    for name,label in WORKFLOWS:
        path=root/'data/automation_reliability'/(name+'.json')
        entry={'name':name,'label':label,'day':None,'status':'No recorded run',
               'runs':0,'stages':[],'last_updated':None,'stale':False}
        if path.exists():
            try:
                data=json.loads(path.read_text())
                if not isinstance(data,dict):raise ValueError('Invalid receipt')
                stages=data.get('stages',{})
                if not isinstance(stages,dict):raise ValueError('Invalid stages')
                entry.update(day=data.get('day'),status=data.get('status') or 'Unknown',
                             runs=data.get('runs',0),last_updated=data.get('updated_at'),
                             stale=data.get('day')!=today(),
                             stages=[{'name':str(k),'status':v.get('status','Unknown'),
                                      'finished_at':v.get('finished_at')}
                                     for k,v in sorted(stages.items()) if isinstance(v,dict)])
            except (OSError, ValueError, TypeError):
                entry['status']='Status unavailable'
        result.append(entry)
    return result


def snapshot(engine=None,root=ROOT):
    engine=engine or application_automation.engine
    pending=overview(engine)
    counts=category_counts(pending)
    progress=review_progress(engine,pending)
    failures=failed_assessments(root)
    from app.resume_rolling_health import rolling_post_repair
    rolling=rolling_post_repair()
    from app.scheduled_resume_history import scheduled_resume_history
    scheduled_runs=scheduled_resume_history(root=root)
    from app.auto_resume import select_resume_candidates
    from app.resume_failure_guard import deferred_review_details
    candidates=select_resume_candidates(limit=50)
    held=deferred_review_details([row['job_id'] for row in candidates])
    deferred=[{'job_id':row['job_id'],'company':row['company'],
               'title':row['title'],**held[row['job_id']]}
              for row in candidates if row['job_id'] in held]
    from app.resume_readiness import readiness
    next_readiness=readiness(candidates=candidates,deferred={key:detail['reason'] for key,detail in held.items()})
    from app.postrun_resume_verification import verify_first_postrepair_run
    postrun=verify_first_postrepair_run(root=root)
    from app.application_pipeline_preflight import pipeline_snapshot
    application_pipeline=pipeline_snapshot(candidate_rows=candidates,db_engine=engine)
    return {'workflows':workflow_snapshot(root),'counts':counts,'progress':progress,
            'assessment_failures':len(failures),'notices':notices(root),
            'deferred_resumes':deferred,'resume_rolling':rolling,
            'scheduled_resume_history':scheduled_runs,'resume_readiness':next_readiness,
            'postrun_verification':postrun,'application_pipeline':application_pipeline,
            'checked_day':today()}
