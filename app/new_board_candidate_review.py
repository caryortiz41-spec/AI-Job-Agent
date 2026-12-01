"""Read-only review shortlist for recently verified employer ATS boards.

Never evaluates an AI match percentage, awards a verified qualification,
contacts an employer, or authorizes/submits applications. Work-area overlap
counts are literal signals only, not suitability ratings.
"""
from __future__ import annotations
import argparse
import math
from pathlib import Path
from urllib.parse import urlsplit
from sqlalchemy import text
from app.ai_matcher import RESUME_PATH
from app.profile_evidence import build_evidence_catalog
from app.experience_overlap_review import PATTERNS
from app.role_review_priority import classify_title
from app.qualification_review_brief import explicit_requirements
from app.labeled_qualification_review import labeled_qualifications
from app.qualification_evidence_flags import flags
from app.salary_extraction import published_salary_clue

ROOT=Path(__file__).resolve().parents[1]
OUTPUT=ROOT/'data/application_readiness/new_board_candidate_review.json'
SOURCES=(('jobs.ashbyhq.com','1mind'),('jobs.ashbyhq.com','specright'),
         ('job-boards.greenhouse.io','kairospower'),('boards.greenhouse.io','kairospower'))

def source_board(url):
    parts=urlsplit(url if isinstance(url,str) else '')
    if parts.scheme!='https' or parts.username or parts.password:return None
    segments=parts.path.strip('/').split('/')
    if not segments:return None
    for host,board in SOURCES:
        if parts.hostname==host and segments[0].casefold()==board:return board
    return None

def inspect(job,profile_catalog,minimum=65000):
    board=source_board(job.get('url'))
    if board is None:raise ValueError('Job is not from one of the verified source boards')
    description=job.get('description') or ''
    group,label,_=classify_title(job.get('title'))
    overlaps=[name for name,pattern in PATTERNS.items()
              if pattern.search(description) and
              any(pattern.search(entry['text']) for entry in profile_catalog.values())]
    salary_min=job.get('salary_min');salary_max=job.get('salary_max')
    known_min=(type(salary_min) in (int,float) and math.isfinite(salary_min)
               and salary_min>=minimum)
    known_below=(type(salary_max) in (int,float) and math.isfinite(salary_max)
                 and salary_max<minimum)
    if known_min:salary='listed_minimum_meets_floor_requires_live_confirmation'
    elif known_below:salary='listed_maximum_below_floor'
    else:salary='unknown_or_unconfirmed_requires_review'
    clue=published_salary_clue(description)
    qualifications=flags(explicit_requirements(description),labeled_qualifications(description))
    decision=('direct_it_review' if group==0 else
              'infrastructure_review' if group==1 else
              'technical_delivery_review' if group==2 else
              'specialist_or_other_review')
    reasons=['Resume evidence and current posting requirements must be reviewed by a person',
             'Current employer requisition and form availability not independently verified']
    if salary!='listed_minimum_meets_floor_requires_live_confirmation':
        reasons.append('Annual salary floor must be established independently')
    if len(overlaps)<2:reasons.append('Fewer than two documented literal work-area overlaps')
    if group not in (0,1,2):reasons.append('Specialized or non-core IT title; review domain expectations')
    if qualifications:reasons.append('Potential mandatory credential or education: verify accepted alternatives')
    if clue:reasons.append('Posting has unverified pay-range clue; not a confirmed annual salary')
    return {'job_id':job['id'],'employer_board':board,'role_title':job.get('title'),
            'source_hostname':urlsplit(job['url']).hostname,
            'location':job.get('location'),'workstream':decision,
            'literal_work_area_topics':overlaps[:12],
            'literal_overlap_count':len(overlaps),
            'salary_status':salary,'salary_clue_needs_review':bool(clue),
            'possible_education_credential_flags':len(qualifications),
            'preliminary_ai_score':None,
            'employer_posting_currently_verified':False,
            'qualification_verified':False,'application_ready':False,
            'needs_review':reasons}

def report(jobs,profile,minimum=65000):
    catalog=build_evidence_catalog(profile)
    rows=[inspect(job,catalog,minimum) for job in jobs if source_board(job.get('url'))]
    priority={'direct_it_review':0,'infrastructure_review':1,
              'technical_delivery_review':2,'specialist_or_other_review':3}
    rows.sort(key=lambda r:(priority[r['workstream']],-r['literal_overlap_count'],r['job_id']))
    return {'mode':'read_only_saved_ats_candidate_review',
            'job_count':len(rows),'jobs':rows,
            'score_definition':'No percentages; literal overlaps are not qualification proof',
            'privacy':'No profile excerpts or candidate contact answers included',
            'salary_policy':'Unknown compensation requires review before application',
            'qualification_verified':False,'applications_submitted':0}

def run(*,db_engine=None,profile_path=RESUME_PATH,output=OUTPUT):
    if db_engine is None:
        from app.database import engine as db_engine
    profile=Path(profile_path).read_text(encoding='utf-8')
    with db_engine.connect() as db:
        jobs=[dict(r) for r in db.execute(text('''SELECT id,title,company,description,url,location,
             salary_min,salary_max,status,dismissed_at,match_score FROM jobs
             WHERE dismissed_at IS NULL AND status IN ('New','Interested')
             ORDER BY id''')).mappings()]
    data=report(jobs,profile)
    path=Path(output);path.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
    # This report is non-sensitive but keep it private alongside other review data.
    from app.pilot_evidence_brief import save_private
    save_private(data,path)
    return data,path

def main():
    argparse.ArgumentParser(description='Read-only review of newly verified ATS boards').parse_args()
    result,path=run()
    print('REVIEW_SAVED',path.name,'JOBS',result['job_count'])
    for item in result['jobs'][:12]:
        print('JOB',item['job_id'],item['employer_board'],item['workstream'],
              'LITERAL_OVERLAP',item['literal_overlap_count'], 'SALARY',item['salary_status'])
    print('SUBMISSIONS',result['applications_submitted'],'VERIFIED',result['qualification_verified'])

if __name__=='__main__':main()
