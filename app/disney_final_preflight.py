"""Private read-only pre-application quality gate for saved Disney requisition.

Does not contact employers, modify stored jobs, verify experience or authorize
an application. Review flags are never a proof of eligibility.
"""
from __future__ import annotations
import argparse
import hashlib
import json
from pathlib import Path
from urllib.parse import urlsplit
from sqlalchemy import text
from app.ai_matcher import RESUME_PATH
from app.disney_resume_draft import JOB_ID, OUTPUT_DIR
from app.application_pipeline_preflight import contact_answer_health
from app.pilot_evidence_brief import save_private

EXPECTED_HOST='www.disneycareers.com'
EXPECTED_JOB_PATH='/en/job/los-angeles/production-systems-engineer/391/103169129888'


def assess(job, profile, draft, pdf_bytes, contacts, *, current_path=EXPECTED_JOB_PATH):
    from io import BytesIO
    from pypdf import PdfReader
    provenance=draft.get('provenance') if isinstance(draft,dict) else None
    provenance=provenance if isinstance(provenance,dict) else {}
    source=hashlib.sha256(profile.encode()).hexdigest()
    expected_pdf_hash=provenance.get('rendered_pdf_sha256')
    pdf_hash=hashlib.sha256(pdf_bytes).hexdigest()
    pdf_bound_to_source=(isinstance(expected_pdf_hash,str)
                         and len(expected_pdf_hash)==64
                         and expected_pdf_hash==pdf_hash)
    source_md=draft.get('markdown') if isinstance(draft,dict) else None
    markdown_bound_to_source=(isinstance(source_md,str)
                              and provenance.get('rendered_markdown_sha256')==
                              hashlib.sha256(source_md.encode()).hexdigest())
    parsed=urlsplit(job.get('url') or '')
    exact_job=(job.get('id')==JOB_ID and job.get('title')=='Production Systems Engineer'
               and parsed.scheme=='https' and parsed.hostname==EXPECTED_HOST
               and parsed.path==current_path and not parsed.query and not parsed.fragment)
    active=(job.get('status') in ('New','Interested') and job.get('dismissed_at') is None)
    correct_source=provenance.get('job_id')==JOB_ID and provenance.get('profile_sha256')==source
    valid_pdf=False
    pages=0
    pdf_has_review_stamp=False
    try:
        reader=PdfReader(BytesIO(pdf_bytes))
        pages=len(reader.pages)
        texts=[page.extract_text() or '' for page in reader.pages]
        valid_pdf=bool(1<=pages<=2 and all(x.strip() for x in texts)
                       and 'Professional Experience' in '\n'.join(texts))
        pdf_has_review_stamp='PRIVATE REVIEW DRAFT' in '\n'.join(texts)
    except Exception:
        pass
    statuses={r['key']:r['status'] for r in contacts if isinstance(r,dict) and r.get('key') in ('email','phone','linkedin')}
    accepted=('Confirmed in profile','Current saved answer')
    current_contacts=all(statuses.get(k) in accepted for k in ('email','phone','linkedin'))
    inserted=set(provenance.get('contact_keys_inserted') or [])
    correctly_inserted=current_contacts and {'email','phone'}<=inserted
    salary=job.get('salary_min')
    salary_floor_ok=type(salary) in (int,float) and salary>=65000
    warnings=[]
    if not exact_job:warnings.append('Saved Disney job identity or official URL does not match the reviewed requisition')
    if not active:warnings.append('Job is no longer an active saved lead')
    if not correct_source:warnings.append('Resume was built from a different career profile or requisition')
    if not pdf_bound_to_source or not markdown_bound_to_source:
        warnings.append('PDF or Markdown draft is not hash-bound to its original source; regenerate it')
    if not valid_pdf or not pdf_has_review_stamp:warnings.append('Resume PDF requires regeneration or inspection')
    if not correctly_inserted:warnings.append('Email/phone values require regeneration from current authorized answers')
    if not salary_floor_ok:warnings.append('Salary floor not established by saved employer information')
    # Absence of these flags is never sufficient for eligibility or submission.
    warnings.extend([
        'Confirm employer is accepting applications for exact requisition 10154340; public listing is not submission proof',
        'Independently verify media-production workflow, macOS, imaging, and equivalent-experience requirements',
        'Confirm willingness and ability to meet evening, weekend and on-call requirements',
        'Review all resume claims, saved answers, and whether an application already exists',
        'Explicit individual approval and verified employer receipt still required',
    ])
    return {'mode':'private_read_only_disney_preapplication_preflight',
            'job_id':JOB_ID,'requisition':'10154340',
            'exact_saved_job_identity_matches':exact_job,
            'saved_job_active':active,
            'draft_profile_version_matches':correct_source,
            'pdf_hash_matches_private_source_record':pdf_bound_to_source,
            'markdown_hash_matches_private_source_record':markdown_bound_to_source,
            'pdf_text_valid':valid_pdf,'pdf_pages':pages,
            'pdf_marked_review_only':pdf_has_review_stamp,
            'contact_status_by_key':statuses,
            'current_authorized_contacts_present_in_draft':correctly_inserted,
            'listed_salary_floor_meets_65000':salary_floor_ok,
            'qualification_verified':False,
            'live_employer_application_acceptance_verified':False,
            'application_approved':False,'applications_sent':0,
            'next_review_actions':warnings}


def run(*,db_engine=None,profile_path=RESUME_PATH,draft_dir=OUTPUT_DIR,output=None,
        contacts=None):
    if db_engine is None:
        from app.database import engine
        db_engine=engine
    profile=Path(profile_path).read_text(encoding='utf8')
    with db_engine.connect() as c:
        job=c.execute(text('''SELECT id,title,url,status,dismissed_at,salary_min,description
            FROM jobs WHERE id=:id'''),{'id':JOB_ID}).mappings().first()
    if not job:raise ValueError('Disney job not found in saved jobs')
    folder=Path(draft_dir)
    drafts=sorted(folder.glob('job_398_disney_resume_review_*.json'))
    if not drafts:raise ValueError('No private resume draft on disk')
    json_path=drafts[-1]
    pdf_path=json_path.with_suffix('.pdf')
    if json_path.is_symlink() or pdf_path.is_symlink():raise ValueError('Refusing symlink input')
    draft=json.loads(json_path.read_text(encoding='utf8'))
    if contacts is None:contacts=contact_answer_health()
    result=assess(dict(job),profile,draft,pdf_path.read_bytes(),contacts)
    from app.disney_requirement_matrix import matrix
    requirements=matrix(job['description'],profile)
    result['saved_posting_requirements_count']=len(requirements['rows'])
    result['source_evidence_review_topics']=requirements['literal_evidence_topic_count']
    result['requirement_topics_without_literal_evidence']=requirements['unresolved_topics']
    result['requirement_matrix_sha256']=hashlib.sha256(json.dumps(requirements,sort_keys=True,ensure_ascii=False).encode()).hexdigest()
    result['next_review_actions'].append('Review the private requirement matrix; keyword evidence is not qualification verification')
    result['resume_sha256']=hashlib.sha256(pdf_path.read_bytes()).hexdigest()
    report_path=Path(output) if output else folder/'job_398_disney_preapplication_review.json'
    save_private(result,report_path)
    return result,report_path

def main():
    argparse.ArgumentParser(description='Read-only private Disney pre-application review').parse_args()
    result,path=run()
    print('REVIEW_REPORT',path)
    print('JOB_IDENTITY',result['exact_saved_job_identity_matches'],
          'PROFILE_MATCH',result['draft_profile_version_matches'],
          'PDF_VALID',result['pdf_text_valid'],
          'PDF_SOURCE_BOUND',result['pdf_hash_matches_private_source_record'],
          'CONTACTS_CURRENT',result['current_authorized_contacts_present_in_draft'])
    print('REMAINING_REVIEW_ACTIONS',len(result['next_review_actions']),
          'APPLICATIONS_SUBMITTED',result['applications_sent'])

if __name__=='__main__':main()
