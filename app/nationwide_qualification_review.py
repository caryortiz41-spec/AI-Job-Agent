"""Read-only nationwide job triage. No scores, applications, eligibility decisions or employer contact."""
import json
import re
from datetime import datetime,timezone
from pathlib import Path
from sqlalchemy import select
from app.database import SessionLocal
from app.models import Job
from app.qualification_review_brief import explicit_requirements
from app.qualification_section_review import review_clues
from app.labeled_qualification_review import labeled_qualifications
from app.qualification_evidence_flags import flags
from app.experience_overlap_review import overlap
from app.ai_matcher import RESUME_PATH
from app.role_review_priority import classify_title

OUTPUT=Path(__file__).resolve().parents[1]/'data/application_readiness/nationwide_qualification_review_latest.json'
MIN_SALARY=65000
# Review ordering, never a candidate qualification or match score.
TITLE_TIERS=[
 ('Infrastructure / IT leadership', re.compile(r'\b(?:IT|information technology|infrastructure|systems|network|service delivery|enterprise technology|identity)\b.{0,55}\b(?:director|manager|lead|head)\b|\b(?:director|manager|lead|head)\b.{0,55}\b(?:IT|information technology|infrastructure|systems|network|service delivery|technology operations|identity)\b',re.I)),
 ('Systems / networking', re.compile(r'\b(?:systems? administrator|systems? engineer|network engineer|network architect|directory services|IT operations|infrastructure engineer|IT support|field support)\b',re.I)),
 ('Healthcare / technical delivery', re.compile(r'\b(?:healthcare IT|clinical systems|technical program manager|IT project manager|technical delivery|technology program manager)\b',re.I)),
 ('Related technology', re.compile(r'\b(?:cloud|security|enterprise applications|SAP|IT|technical support|platform engineering)\b',re.I)),
]
LOCAL=re.compile(r'\b(?:Charleston|North Charleston|Mount Pleasant|South Carolina)\b',re.I)

def tier(title):
    for i,(label,pattern) in enumerate(TITLE_TIERS):
        if pattern.search(title or ''):return i,label
    return len(TITLE_TIERS),'Other / manual relevance review'

def salary_review(job):
    low,high=job.salary_min,job.salary_max
    if low is None and high is None:return 'salary_not_disclosed'
    if high is not None and high<MIN_SALARY:return 'stated_range_below_minimum_review'
    if low is not None and low>=MIN_SALARY:return 'stated_floor_meets_minimum_verify_basis'
    return 'range_or_basis_needs_review'

def row(job,profile=""):
    description=job.description or ''
    ranking,label,role_reason=classify_title(job.title)
    explicit=explicit_requirements(description)
    labeled=labeled_qualifications(description)
    evidence_flags=flags(explicit,labeled)
    salary=salary_review(job)
    signals=overlap(description,profile)
    # Conservative priority tiers; no claim that salary, credentials or
    # matching are actually verified.
    salary_order={'stated_floor_meets_minimum_verify_basis':0,
                  'range_or_basis_needs_review':1,
                  'salary_not_disclosed':2,
                  'stated_range_below_minimum_review':3}
    return {
        'job_id':job.id,'title':job.title,'company':job.company,'location':job.location,
        'source':job.source,'source_url':job.url,'category_saved':job.category,
        'review_group':label,'role_review_explanation':role_reason,
        'saved_match_score':job.match_score,
        'salary_min_saved':job.salary_min,'salary_max_saved':job.salary_max,
        'salary_review':salary,
        'experience_overlap_signals':signals,
        'experience_overlap_explanation':'Shared literal topics only, not evidence of scope, duration, or qualification',
        'explicit_required_clues':explicit,
        'labeled_qualifications':labeled,
        'qualification_evidence_review_flags':evidence_flags,
        'manual_review_issues':(['Salary confirmation required'] if salary=='salary_not_disclosed' else []) + [f['status'] for f in evidence_flags],
        'other_unverified_clues':review_clues(description),
        'qualifications_verified':False,'application_authorized':False,
        'full_description_available':len(description.strip())>=150,
        'review_url':'/jobs/'+str(job.id),
        # Priority applies to *review*, never to application eligibility.
        # Do not put credential flags ahead of experience and salary, as
        # every flag still requires human interpretation.
        '_sort':(ranking,0 if LOCAL.search(job.location or '') else 1,
                 salary_order[salary],-len(signals),len(evidence_flags),-job.id)
    }

def build(jobs,profile=""):
    items=[row(j,profile) for j in jobs if j.dismissed_at is None and j.status in ('New','Interested')]
    items.sort(key=lambda item:item['_sort'])
    for item in items:item.pop('_sort')
    return {
        'generated_at':datetime.now(timezone.utc).isoformat(),
        'mode':'read_only_human_review','minimum_salary_usd':MIN_SALARY,
        'match_scores_modified':False,'employer_submissions':False,
        'interpretation':'Ordering prioritizes direct operational job titles before specialist titles, then locality, salary certainty and literal experience overlap. This is not a match score or eligibility decision.',
        'active_jobs':len(items),
        'salary_unknown_count':sum(j['salary_review']=='salary_not_disclosed' for j in items),
        'labeled_required_count':sum(any('Required' in q['label'] for q in j['labeled_qualifications']) for j in items),
        'credential_review_count':sum(any(f['type']=='credential_verification' for f in j['qualification_evidence_review_flags']) for j in items),
        'education_review_count':sum(any(f['type']=='education_verification' for f in j['qualification_evidence_review_flags']) for j in items),
        'top_review':items[:35],'jobs':items}

def run(output=OUTPUT,session_factory=SessionLocal):
    with session_factory() as db:
        jobs=list(db.scalars(select(Job)).all())
    profile=RESUME_PATH.read_text(encoding='utf-8') if RESUME_PATH.is_file() else ''
    result=build(jobs,profile)
    path=Path(output)
    path.parent.mkdir(parents=True,exist_ok=True)
    temporary=path.with_suffix('.json.tmp')
    temporary.write_text(json.dumps(result,indent=2,ensure_ascii=False)+'\n')
    temporary.replace(path)
    print(f"Nationwide read-only review: {result['active_jobs']} active jobs; "
          f"{result['salary_unknown_count']} salary unknown; "
          f"{result['labeled_required_count']} with labeled requirements. No applications.")
    return result

if __name__=='__main__':run()
