"""Read-only, source-exact evidence summaries for saved job opportunities.

This is a preparation aid, not independent qualification verification.
Never updates a job score, records match approval or contacts an employer.
"""
import hashlib,json,re
from datetime import datetime,timezone
from pathlib import Path
from sqlalchemy import text
from app.database import engine
from app.application_eligibility import load_rules
from app.ai_matcher import RESUME_PATH
from app.profile_evidence import build_evidence_catalog
from app.experience_overlap_review import PATTERNS
from app.qualification_review_brief import explicit_requirements
from app.labeled_qualification_review import labeled_qualifications
from app.qualification_evidence_flags import flags

ROOT=Path(__file__).resolve().parents[1]
OUTPUT=ROOT/'data/application_readiness/qualification_evidence_digest_latest.json'
MAX_EXCERPT=850

def digest(job,profile,rules=None):
    rules=rules or load_rules()
    description=job.get('description') or ''
    if not isinstance(description,str) or not isinstance(profile,str):
        raise ValueError('Job description and career profile must be text')
    catalog=build_evidence_catalog(profile)
    overlaps=[]
    for name,pattern in PATTERNS.items():
        if not pattern.search(description):continue
        for key,entry in catalog.items():
            excerpt=entry['text']
            if len(excerpt)>MAX_EXCERPT or not pattern.search(excerpt):continue
            if profile[entry['start']:entry['end']]!=excerpt:
                raise ValueError('Career source text changed')
            overlaps.append({'topic':name,'source_id':key,'exact_profile_excerpt':excerpt,
                             'note':'Literal overlap, not proof of required depth, years, or proficiency'})
            break
    explicit=explicit_requirements(description)
    labeled=labeled_qualifications(description)
    issues=flags(explicit,labeled)
    minimum=rules['minimum_annual_salary']
    low,high=job.get('salary_min'),job.get('salary_max')
    if low is None and high is None:
        from app.salary_extraction import published_salary_clue
        clue=published_salary_clue(description)
        salary=('Posting contains '+clue['exact_posting_quote']+'; pay period / location needs confirmation before automatic applying'
                if clue else 'Salary not listed; confirm before automatic applying')
    elif high is not None and high<minimum:salary='Salary range below your minimum'
    elif low is None or low<minimum:salary='Listed range does not confirm your minimum'
    else:salary='Saved salary floor meets preference; verify against current posting'
    score=job.get('match_score')
    category=job.get('category')
    warnings=[]
    if score is None or score<rules['minimum_match_score']:
        warnings.append('Preliminary match score below your minimum or missing')
    if category not in rules['approved_categories']:
        warnings.append('Role category requires review')
    if len(description.strip())<150:
        warnings.append('Complete job description is unavailable')
    warnings.extend(x['status'] for x in issues)
    return {'job_id':job['id'],'title':job.get('title'),'company':job.get('company'),
            'saved_score':score,'salary_check':salary,
            'source_digest':hashlib.sha256(description.encode()).hexdigest(),
            'profile_digest':hashlib.sha256(profile.encode()).hexdigest(),
            'work_experience_leads':overlaps[:8],
            'explicit_requirements':explicit[:12],
            'labeled_qualifications':labeled[:12],
            'warnings':warnings,
            'qualification_verified':False,
            'application_authorized_by_this_report':False,
            'interpretation':'Matches are source-exact clues only. The entire posting and any qualifications not captured by patterns still require verification.'}

def build(jobs,profile,rules=None):
    return {'generated_at':datetime.now(timezone.utc).isoformat(),
            'mode':'read_only_evidence_triage','applications_sent':0,
            'scores_modified':False,'reviewed_count':len(jobs),
            'jobs':[digest(job,profile,rules=rules) for job in jobs]}

def run(output=OUTPUT,db_engine=engine,profile_path=RESUME_PATH):
    rules=load_rules()
    profile=Path(profile_path).read_text(encoding='utf-8')
    with db_engine.connect() as db:
        jobs=[dict(r) for r in db.execute(text("""SELECT id,title,company,description,
            salary_min,salary_max,match_score,category FROM jobs
            WHERE dismissed_at IS NULL AND status IN ('New','Interested')
            AND match_score>=:score ORDER BY match_score DESC,id DESC LIMIT 25"""),
            {'score':rules['minimum_match_score']}).mappings()]
    data=build(jobs,profile,rules)
    output=Path(output);output.parent.mkdir(parents=True,exist_ok=True)
    temporary=output.with_suffix('.json.tmp')
    temporary.write_text(json.dumps(data,indent=2,ensure_ascii=False)+'\n',encoding='utf-8')
    temporary.chmod(0o600)
    temporary.replace(output)
    output.chmod(0o600)
    print('Read-only evidence dossiers:',len(jobs),
          'jobs; zero approvals, score changes or applications')
    return data

if __name__=='__main__':run()
