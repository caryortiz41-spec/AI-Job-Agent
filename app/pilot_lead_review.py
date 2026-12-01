"""Read-only, redacted review of provisional job leads before an attended pilot.

No network access, employer contact, score promotion, credentials, or approvals.
All saved scores remain provisional pending independent human verification.
"""
from __future__ import annotations
import argparse
import json
import math
import re
from urllib.parse import urlsplit
from sqlalchemy import text
from app.match_failure_triage import classify
from app.role_review_priority import classify_title
from app.qualification_review_brief import explicit_requirements
from app.labeled_qualification_review import labeled_qualifications
from app.qualification_evidence_flags import flags

SUPPORTED_HOSTS=frozenset(('boards.greenhouse.io','job-boards.greenhouse.io'))
DEGREE_EQUIVALENCE=re.compile(r"\bbachelor(?:'s|s)?\b.{0,160}?(?:and/or|or)\s+equivalent\s+(?:professional\s+)?work\s+experience\b",re.I|re.S)
ON_CALL=re.compile(r'\b(?:on[ -]call|evenings?\s+and\s+weekends?|late\s+night/weekend\s+shifts?)\b',re.I)
MEDIA_WORKFLOW=re.compile(r'\b(?:broadcast|on.air|live\s+(?:show|production)|media\s+production\s+work\s*flows?)\b',re.I)

def summarize(job, review, rules):
    raw=review.get('attempted_score')
    score=raw if type(raw) in (int,float) and math.isfinite(raw) and 0<=raw<=100 else None
    minimum=max(65000, rules.get('minimum_annual_salary',65000))
    floor=job.get('salary_min')
    salary_confirmed=(type(floor) in (int,float) and math.isfinite(floor) and floor>=minimum)
    title_group=classify_title(job.get('title'))[0]
    host=urlsplit(job.get('url') or '').hostname
    explicit=explicit_requirements(job.get('description') or '')
    labeled=labeled_qualifications(job.get('description') or '')
    review_flags=flags(explicit,labeled)
    description=job.get('description') if isinstance(job.get('description'),str) else ''
    equivalent_option=bool(DEGREE_EQUIVALENCE.search(description))
    on_call=bool(ON_CALL.search(description))
    media=bool(MEDIA_WORKFLOW.search(description))
    actions=[]
    if not isinstance(job.get('description'),str) or len(job['description'].strip())<150:
        actions.append('Full saved job description is unavailable; obtain the current official posting')
    if not salary_confirmed:
        actions.append('Verify the employer salary floor or request an explicit salary exception review')
    if title_group not in (0,1,2):
        actions.append('Verify title and duties match IT operations, infrastructure, or technical delivery')
    if review_flags:
        actions.append('Review named education and credential requirements and accepted alternatives')
    if equivalent_option:
        actions.append('Degree or equivalent work experience appears in saved text; employer must confirm acceptability')
    if media:
        actions.append('Review production or broadcast workflow experience as a separate requirement')
    if on_call:
        actions.append('Confirm on-call, evenings, weekends, or production schedule expectations')
    if score is None or score<max(75,rules.get('minimum_match_score',75)):
        actions.append('No qualifying preliminary score; do not infer eligibility')
    actions.append('Independently validate all mandatory qualifications against current evidence')
    if host not in SUPPORTED_HOSTS:
        actions.append('Posting requires attended/manual application; current Greenhouse form executor is inapplicable')
    else:
        actions.append('Run a fresh anonymous, read-only form compatibility check')
    actions.append('Confirm the current posting and prior-submission status before any individual authorization')
    return {'job_id':job['id'],'preliminary_score_unverified':score,
            'salary_listed_minimum_meets_floor':salary_confirmed,
            'conservative_title_group':title_group,
            'official_platform_supported_for_existing_form_probe':host in SUPPORTED_HOSTS,
            'explicit_required_items_detected':len(explicit),
            'labeled_qualification_items_detected':len(labeled),
            'education_credential_review_flags':len(review_flags),
            'degree_or_equivalent_work_experience_option_detected':equivalent_option,
            'media_or_broadcast_workflow_mentioned':media,
            'on_call_or_nonstandard_schedule_mentioned':on_call,
            'review_actions':actions,
            'saved_match_verified':False,'employer_posting_currently_verified':False,
            'individual_authorization_recorded_by_this_report':False,
            'application_submitted':False}

def run(db_engine=None,rules=None,job_ids=None):
    if db_engine is None:
        from app.database import engine as db_engine
    if rules is None:
        from app.application_eligibility import load_rules
        rules=load_rules()
    with db_engine.connect() as db:
        rows=db.execute(text('''SELECT j.id,j.title,j.description,j.url,j.salary_min,j.salary_max,j.status,
           j.dismissed_at,j.match_score,v.attempted_score,v.review_reason,v.status AS verification_status
           FROM jobs j JOIN match_verifications v ON v.job_id=j.id
           WHERE j.dismissed_at IS NULL AND j.status IN ('New','Interested')
           AND j.match_score IS NULL AND v.status='needs_review' ORDER BY j.id''')).mappings()
        selected=[]
        for item in rows:
            job=dict(item)
            if job_ids is not None and job['id'] not in job_ids:continue
            score=job['attempted_score']
            if (type(score) not in (int,float) or not math.isfinite(score)
                or score<max(75,rules.get('minimum_match_score',75)) or score>100):continue
            if classify(job['review_reason'])!='preliminary_unverified':continue
            selected.append(summarize(job,job,rules))
    return {'mode':'local_read_only_provisional_review','lead_count':len(selected),
            'leads':selected,'scores_verified':False,'applications_submitted':0,
            'authorization_granted':False}

def main():
    parser=argparse.ArgumentParser(description='Safe pre-pilot review of provisionally matched saved jobs')
    parser.add_argument('--job-id',type=int,action='append')
    options=parser.parse_args()
    print(json.dumps(run(job_ids=set(options.job_id) if options.job_id else None),indent=2))

if __name__=='__main__':main()
