"""Private, source-anchored evidence brief for supervised job review.

All evidence quotations stay in an owner-only LOCAL report. No resume is
modified; no scores are promoted, no applications are sent, and no personal
profile contents belong in Git. Keyword overlaps are not attested skills.
"""
from __future__ import annotations
import argparse
import hashlib
import json
import os
from pathlib import Path
from sqlalchemy import text
from app.profile_evidence import build_evidence_catalog
from app.experience_overlap_review import PATTERNS
from app.qualification_review_brief import explicit_requirements
from app.labeled_qualification_review import labeled_qualifications
from app.pilot_lead_review import summarize

ROOT=Path(__file__).resolve().parents[1]
DEFAULT_DIR=ROOT/'data/application_readiness/private_evidence_briefs'

def build(job, verification, profile, rules, *, max_excerpt=620):
    """Use exact career-profile spans only; expose no inferred qualifications."""
    if not isinstance(profile,str) or not profile.strip():
        raise ValueError('Current career profile required')
    if not isinstance(job.get('description'),str) or not job['description'].strip():
        raise ValueError('Saved posting description required')
    if job.get('dismissed_at') or job.get('status') not in ('New','Interested'):
        raise ValueError('Only active non-dismissed jobs can be reviewed')
    description=job['description']
    catalog=build_evidence_catalog(profile)
    matches=[]
    without_evidence=[]
    for name,pattern in PATTERNS.items():
        if not pattern.search(description):continue
        sources=[]
        for key,entry in catalog.items():
            excerpt=entry['text']
            if len(excerpt)>max_excerpt or not pattern.search(excerpt):continue
            if profile[entry['start']:entry['end']] != excerpt:
                raise ValueError('Evidence catalog changed')
            sources.append({'source_id':key, 'exact_career_profile_excerpt':excerpt,
                            'interpretation':'Keyword overlap only; scope and proficiency unverified'})
            if len(sources)==2:break
        if sources:matches.append({'topic':name,'source_excerpts':sources})
        else:without_evidence.append(name)
    lead=summarize(job,verification,rules)
    return {'mode':'private_read_only_evidence_brief',
            'job_id':job['id'],
            'saved_posting_sha256':hashlib.sha256(description.encode()).hexdigest(),
            'career_profile_sha256':hashlib.sha256(profile.encode()).hexdigest(),
            'saved_title':job.get('title'),
            'saved_company':job.get('company'),
            'posting_url':job.get('url'),
            'preliminary_score_unverified':lead['preliminary_score_unverified'],
            'overlap_topics_with_exact_profile_excerpts':matches,
            'posting_topics_without_short_literal_profile_evidence':without_evidence,
            'explicit_requirement_extraction_count':len(explicit_requirements(description)),
            'labeled_requirement_extraction_count':len(labeled_qualifications(description)),
            'review_actions':lead['review_actions'] + [
                'Read entire current official requisition; extraction counts do not prove absence of requirements',
                'Confirm all proposed resume statements from documented evidence before reuse',
                'Check whether already applied outside the agent'],
            'degree_verified':False,'qualifications_verified':False,
            'saved_score_modified':False,'resume_modified':False,
            'application_authorized':False,'employer_contacted':False}

def save_private(report, output):
    """Create an owner-only local JSON artifact; refuse symlink destinations."""
    path=Path(output)
    path.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
    if path.is_symlink():raise ValueError('Refusing symlink output')
    data=json.dumps(report,indent=2,ensure_ascii=False)+'\n'
    temp=path.with_name(path.name+'.tmp')
    if temp.is_symlink():raise ValueError('Refusing symlink temporary output')
    fd=os.open(temp,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
    try:
        with os.fdopen(fd,'w',encoding='utf-8') as fh:fh.write(data)
        os.replace(temp,path)
        path.chmod(0o600)
    finally:
        if temp.exists():temp.unlink()
    return path

def run(job_id,*,db_engine=None,profile=None,rules=None,output=None):
    if db_engine is None:
        from app.database import engine as db_engine
    if rules is None:
        from app.application_eligibility import load_rules
        rules=load_rules()
    if profile is None:
        from app.ai_matcher import RESUME_PATH
        profile=RESUME_PATH.read_text(encoding='utf-8')
    with db_engine.connect() as db:
        job=db.execute(text('''SELECT id,title,company,description,url,match_score,
            salary_min,salary_max,category,status,dismissed_at
            FROM jobs WHERE id=:id'''),{'id':job_id}).mappings().first()
        record=db.execute(text('''SELECT attempted_score,review_reason,status
            FROM match_verifications WHERE job_id=:id'''),{'id':job_id}).mappings().first()
    if not job or not record or record['status']!='needs_review' or job['match_score'] is not None:
        raise ValueError('Job must have an unverified provisional assessment')
    from app.match_failure_triage import classify
    if classify(record['review_reason'])!='preliminary_unverified':
        raise ValueError('Only preliminary unverified assessment supported')
    report=build(dict(job),dict(record),profile,rules)
    dest=Path(output) if output is not None else DEFAULT_DIR/f'job_{job_id}_evidence_brief.json'
    save_private(report,dest)
    return report,dest

def main():
    parser=argparse.ArgumentParser(description='Build private evidence brief without modifying application records')
    parser.add_argument('--job-id',type=int,required=True)
    args=parser.parse_args()
    report,path=run(args.job_id)
    # Do not print the full private evidence brief to terminal logs.
    print('PRIVATE_EVIDENCE_BRIEF_CREATED',str(path))
    print('TOPICS_WITH_LITERAL_EVIDENCE',len(report['overlap_topics_with_exact_profile_excerpts']))
    print('POSTING_TOPICS_WITHOUT_SHORT_LITERAL_EVIDENCE',len(report['posting_topics_without_short_literal_profile_evidence']))
    print('APPLICATIONS_SENT',0,'SCORE_CHANGED',False)

if __name__=='__main__':main()
