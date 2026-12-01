"""Owner-only, source-exact resume drafts and requirement gaps for live ATS leads.

This tool has NO employer network access, does not mutate jobs or scores, and
never authorizes submission. Every claimed achievement comes from an exact
master-career-profile fact, not a model-generated statement.
"""
from __future__ import annotations
import argparse
import hashlib
import io
import json
from datetime import datetime,timezone
from pathlib import Path
from sqlalchemy import text
from app.ai_matcher import RESUME_PATH
from app.resume_source import parse_profile
from app.application_browser.profile import confirmed_contact
from app.pilot_evidence_brief import save_private
from app.new_board_candidate_review import source_board

ROOT=Path(__file__).resolve().parents[1]
DEST=ROOT/'data/application_readiness/private_resume_drafts'
# IDs are local stable job inventory references, not permissions to apply.
ROLES={
 433:dict(board='specright',title='IT Manager',headline='IT Infrastructure & Operations Leader',
    roles={'R01':('F001','F004'),'R02':('F005','F006','F007','F011','F012','F060'),'R03':('F013',)},
    skills=('F024','F025','F026','F052','F085','F089','F095','F097','F100'),
    critical_questions=(
      'Modern macOS MDM: no hands-on administration demonstrated by these selected source facts',
      'SSO/SCIM identity integration: verify hands-on implementation scope, not just Active Directory/Entra ID',
      'SOC 2/ISO 27001 or equivalent audit evidence: clarify controls personally produced and accepted alternatives',
      'Salary not listed: confirm annual base salary meets the $65,000 floor before any application',
    )),
 422:dict(board='kairospower',title='IT Systems Administrator',headline='Senior Systems & Infrastructure Administrator',
    roles={'R01':('F001','F002','F004'),'R02':('F007','F011','F012'),'R03':('F013','F014'),'R04':('F015',)},
    skills=('F024','F025','F052','F076','F084','F085','F092','F097'),
    critical_questions=(
      'AWS EC2/IAM/VPC/Route 53/CloudWatch: direct administrative depth is not demonstrated in selected facts',
      'Linux server work, Terraform, Ansible and Nutanix: verify exact scope before presenting as strengths',
      'California onsite $108,700–$127,900 pay band does not prove remote or Albuquerque pay',
      'Confirm remote-work eligibility, occasional travel, weekends and extended support hours',
    ))
}

# Fact-ID drift fails closed, rather than silently attaching a different fact.
ANCHORS={
 'F001':'Provided Windows server','F002':'Reviewed system event logs',
 'F004':'Worked with research personnel','F005':'Led enterprise IT infrastructure',
 'F006':'Oversaw an approximately $2 million','F007':'Administered Windows and Microsoft',
 'F011':'Developed support procedures','F012':'Collaborated with business leaders',
 'F013':'Supported servers, networks','F014':'Troubleshot infrastructure and systems',
 'F015':'Provided enterprise IT systems administration',
 'F024':'Systems & Cloud: Windows Server','F025':'Infrastructure & Support: Networking',
 'F026':'IT Service Management: Track-It','F052':'Extensive hands-on experience writing',
 'F060':'Supported regulatory audits', 'F076':'Dell EMC and Dell PowerEdge',
 'F084':'Physical-to-virtual and cloud server migrations',
 'F085':'Active Directory and DNS deployment',
 'F089':'Extensive experience coordinating and managing enterprise IT infrastructure',
 'F092':'Experienced in infrastructure readiness assessments',
 'F095':'Managed IT support operations','F097':'Developed technical documentation',
 'F100':'Responsible for enterprise technology equipment',
 'F117':'LinkedIn profile supplied on updated resume',
 'F134':'Current V3 professional summary:'}

def render(job_id,job,profile,answers=None):
    if job_id not in ROLES:raise ValueError('Unsupported supervised review job')
    cfg=ROLES[job_id]
    if (job.get('id')!=job_id or job.get('title')!=cfg['title']
        or source_board(job.get('url'))!=cfg['board']
        or job.get('status') not in ('New','Interested') or job.get('dismissed_at') is not None):
        raise ValueError('Saved job identity, state, or board changed')
    source=parse_profile(profile);facts=source['facts'];by_role={r['id']:r for r in source['roles']}
    used=[]
    def exact(key,kind,scope=None):
        fact=facts.get(key)
        if (not fact or fact['kind']!=kind or (scope is not None and fact['scope']!=scope)
            or ANCHORS.get(key) not in (fact['text'] if fact else '')
            or profile[fact['start']:fact['end']]!=fact['source']):
            raise ValueError('Fact or scope changed: '+key)
        used.append(key)
        return fact['text']
    summary=exact('F134','qualification')
    header='Current V3 professional summary: '
    if not summary.startswith(header):raise ValueError('Summary provenance changed')
    lines=['# '+source['name'].title(),cfg['headline']+' | Resume Review Draft',source['location']]
    contacts=[];contact_keys=[]
    for key in ('email','phone'):
        item=confirmed_contact(profile,answers or {},key)
        if item:contacts.append(item['value']);contact_keys.append(key)
    if contacts:lines.append(' | '.join(contacts))
    linked=exact('F117','qualification')
    import re
    url=re.search(r'https://www\.linkedin\.com/in/[A-Za-z0-9_-]+/?',linked)
    if url:lines.append('LinkedIn: '+url.group(0))
    lines+=['','## Professional Summary',summary[len(header):],
            '','## Relevant Infrastructure & IT Skills']
    for k in cfg['skills']:lines.append('- '+exact(k,'qualification'))
    lines+=['','## Professional Experience']
    for role_id,keys in cfg['roles'].items():
        role=by_role.get(role_id)
        if not role:raise ValueError('Career role ID changed: '+role_id)
        dates=role['dates'] if role_id in ('R01','R02','R03') else 'Earlier Career'
        lines+=['','### '+role['employer'],role['title']+' | '+dates]
        for k in keys:lines.append('- '+exact(k,'experience',role_id))
    lines+=['','*PRIVATE REVIEW DRAFT — not approved for employer submission.*']
    return '\n'.join(lines)+'\n',{
        'job_id':job_id,'job_url_sha256':hashlib.sha256(job['url'].encode()).hexdigest(),
        'description_sha256':hashlib.sha256((job.get('description') or '').encode()).hexdigest(),
        'profile_sha256':hashlib.sha256(profile.encode()).hexdigest(),
        'source_fact_ids':list(dict.fromkeys(used)),'contact_keys_inserted':contact_keys,
        'questions_for_human_review':list(cfg['critical_questions'])+[
          'Confirm full current official job requirements and posting availability',
          'Review final wording, employment dates, contact details and prior-application history',
          'Confirm any credential, degree, or employer-specific declaration independently'],
        'match_score_verified':False,'resume_approved':False,
        'qualifications_verified':False,'application_authorized':False,'applications_submitted':0}

def run(job_ids=(433,422),*,db_engine=None,profile_path=RESUME_PATH,output_dir=DEST,answers=None):
    from pypdf import PdfReader
    from app.pdf_generator import _build
    if db_engine is None:
        from app.database import engine as db_engine
    profile=Path(profile_path).read_text(encoding='utf8')
    if answers is None:
        from app.application_automation import answers as load_answers
        answers=load_answers()
    target=Path(output_dir);target.mkdir(parents=True,exist_ok=True,mode=0o700)
    target.chmod(0o700)
    results=[]
    with db_engine.connect() as db:
        rows={r['id']:dict(r) for r in db.execute(text('''SELECT id,title,url,description,status,dismissed_at
                    FROM jobs WHERE id IN (422,433)''')).mappings()}
    for job_id in job_ids:
        if job_id not in rows:raise ValueError('Saved job unavailable: '+str(job_id))
        markdown,provenance=render(job_id,rows[job_id],profile,answers=answers)
        for font,lead in ((10,13),(9.5,12),(9,11.5)):
            pdf=_build(markdown.splitlines(),font,lead)
            reader=PdfReader(io.BytesIO(pdf))
            if len(reader.pages)<=2:break
        if len(reader.pages)>2 or not all((p.extract_text() or '').strip() for p in reader.pages):
            raise ValueError('PDF is not a readable two-page draft')
        provenance['pdf_sha256']=hashlib.sha256(pdf).hexdigest()
        provenance['markdown_sha256']=hashlib.sha256(markdown.encode()).hexdigest()
        tag=datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S_%f')
        base=target/f'job_{job_id}_verified_board_resume_review_{tag}'
        pdf_path=base.with_suffix('.pdf')
        with pdf_path.open('xb') as out:out.write(pdf)
        pdf_path.chmod(0o600)
        try:json_path=save_private({'markdown':markdown,'provenance':provenance},base.with_suffix('.json'))
        except Exception:
            pdf_path.unlink();raise
        results.append({'job_id':job_id,'pdf_path':str(pdf_path),'private_source_path':str(json_path),
                        'pages':len(reader.pages),'source_facts':len(provenance['source_fact_ids']),
                        'approved':False,'submitted':False})
    return results

def main():
    parser=argparse.ArgumentParser(description='Create owner-only evidence-bound resume review drafts')
    parser.add_argument('--job-id',type=int,choices=(422,433),action='append')
    args=parser.parse_args()
    for result in run(tuple(args.job_id) if args.job_id else (433,422)):
        print('PRIVATE_RESUME',result['job_id'],result['pdf_path'], 'PAGES',result['pages'],
              'SOURCE_FACTS',result['source_facts'],'SENT',result['submitted'])

if __name__=='__main__':main()
