"""Read-only saved-job supply diagnostics; no network, approvals or submissions.

A high AI score is not a verified match. Only counts and IDs are emitted;
raw job descriptions, applicant data, company names and URLs stay private.
"""
from __future__ import annotations
import argparse
from collections import Counter
import json
import math
from urllib.parse import urlsplit
from sqlalchemy import text
from app.standing_match_screen import screen

HOSTS=frozenset(('boards.greenhouse.io','job-boards.greenhouse.io'))

def inventory(jobs,profile,rules):
    reasons=Counter()
    platform=Counter()
    active=0
    score_eligible=0
    preliminary=0
    employer_forms=0
    candidates=[]
    floor=max(75,rules.get('minimum_match_score',75))
    for job in jobs:
        if not isinstance(job,dict):continue
        if job.get('dismissed_at') or job.get('status') not in ('New','Interested'):
            continue
        active+=1
        score=job.get('match_score')
        if type(score) not in (int,float) or not math.isfinite(score) or score<floor:
            reasons['BELOW_SCORE_THRESHOLD_OR_UNKNOWN']+=1
            continue
        score_eligible+=1
        result=screen(job,profile,rules)
        for message in result['reasons']:
            if 'Salary floor' in message:reasons['SALARY_REQUIRES_VERIFICATION']+=1
            elif 'credential' in message.lower() or 'degree' in message.lower():reasons['EDUCATION_OR_CREDENTIAL_REVIEW']+=1
            elif 'literal profile/job' in message:reasons['PROFILE_OVERLAP_REVIEW']+=1
            elif 'Title not' in message:reasons['TITLE_CATEGORY_REVIEW']+=1
            elif 'Unapproved IT category' in message:reasons['UNAPPROVED_CATEGORY']+=1
            elif 'Full job posting' in message:reasons['POSTING_DESCRIPTION_MISSING']+=1
            elif 'Standing application consent' in message:reasons['SUBMISSION_POLICY_DISABLED']+=1
            elif 'Score below' in message:reasons['SCORE_VERIFICATION_REQUIRED']+=1
            else:reasons['OTHER_PRELIMINARY_REVIEW']+=1
        if not result['eligible_for_submission_checks']:
            continue
        preliminary+=1
        host=urlsplit(job.get('url') or '').hostname
        platform['SUPPORTED_GREENHOUSE' if host in HOSTS else 'OTHER_OR_UNKNOWN']+=1
        if host in HOSTS:
            employer_forms+=1
            jid=job.get('id')
            if type(jid) is int and jid>0:candidates.append(jid)
    return {'mode':'offline_read_only_saved_job_inventory',
            'active_jobs_checked':active,
            'score_threshold':floor,
            'score_eligible_jobs':score_eligible,
            'preliminary_eligible_jobs':preliminary,
            'supported_host_candidates_for_read_only_inspection':employer_forms,
            'candidate_job_ids':sorted(set(candidates)),
            'preliminary_issue_counts':dict(sorted(reasons.items())),
            'eligible_host_counts':dict(sorted(platform.items())),
            'individual_qualification_review_still_required':True,
            'employer_requests_sent':0,
            'applications_submitted':0,
            'authorization_granted':False}

def run(db_engine=None,profile=None,rules=None):
    from app.database import engine
    from app.application_eligibility import load_rules
    from app.ai_matcher import RESUME_PATH
    target=db_engine if db_engine is not None else engine
    rules=rules if rules is not None else load_rules()
    profile=profile if profile is not None else (RESUME_PATH.read_text(encoding='utf8') if RESUME_PATH.is_file() else '')
    with target.connect() as db:
        rows=[dict(r) for r in db.execute(text('''SELECT id,title,description,url,match_score,category,salary_min,salary_max,
                 location,status,dismissed_at FROM jobs WHERE dismissed_at IS NULL
                 AND status IN ('New','Interested')''')).mappings()]
    return inventory(rows,profile,rules)

def main():
    argparse.ArgumentParser(description='Offline saved-job pilot supply check').parse_args()
    print(json.dumps(run(),indent=2))

if __name__=='__main__':main()
