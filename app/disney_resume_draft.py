"""Private, human-review-only Disney #398 resume from exact profile fact IDs.

No AI claims, job-score writes, employer requests, or applications. Every
professional achievement is copied from its verified source-profile span.
"""
from __future__ import annotations
import argparse
from datetime import datetime,timezone
from pathlib import Path
from io import BytesIO
import hashlib
import re
from app.ai_matcher import RESUME_PATH
from app.resume_source import parse_profile
from app.application_browser.profile import confirmed_contact
from app.pilot_evidence_brief import save_private

ROOT=Path(__file__).resolve().parents[1]
OUTPUT_DIR=ROOT/'data/application_readiness/private_resume_drafts'
JOB_ID=398
# Hand-picked profile facts after reading the Disney requisition. No new prose
# can be promoted into a skill claim without a source fact and scope.
ROLE_FACTS={
    'R01':('F001','F002','F004'),
    'R02':('F005','F007','F011','F012'),
    'R03':('F013','F014'),
    'R04':('F015',),
}
SKILL_FACTS=('F024','F025','F026','F052','F119')
SPECIAL_NOTE_FACT='F018'  # Jamf familiarity, explicitly not hands-on.


def render(profile:str, *, job_id:int=JOB_ID, authorized_answers=None):
    if job_id != JOB_ID:raise ValueError('This curated draft is restricted to reviewed Disney job #398')
    source=parse_profile(profile)
    facts=source['facts']
    by_role={role['id']:role for role in source['roles']}
    used=[]
    def exact(key, kind, scope=None):
        item=facts.get(key)
        if item is None or item['kind']!=kind or (scope is not None and item['scope']!=scope):
            raise ValueError('Missing or incompatible career fact: '+key)
        if profile[item['start']:item['end']]!=item['source']:
            raise ValueError('Career fact source changed: '+key)
        if item['text']!= ' '.join(item['source'].replace('\x7f','').lstrip('- •').split()):
            # Existing parser cleans only the original text; never rephrase facts.
            raise ValueError('Non-extractive career fact: '+key)
        used.append(key)
        return item['text']
    if not by_role or not source.get('name'):
        raise ValueError('Source identity/employment structure requires review')
    location=source.get('location') or ''
    lines=[f"# {source['name'].title()}",
           'IT Infrastructure & Production Systems Support | Resume Draft for Review',
           location]
    # Only profile-bound, explicitly authorized contact answers can appear.
    # Do not store plaintext contacts in provenance or print them in logs.
    contacts=[]
    confirmed_keys=[]
    for key in ('email','phone'):
        value=confirmed_contact(profile,authorized_answers or {},key)
        if value:
            contacts.append(value['value'])
            confirmed_keys.append(key)
    if contacts:
        lines.append(' | '.join(contacts))
    linked=facts.get('F117')
    if linked and linked['kind']=='qualification' and 'LinkedIn profile supplied on updated resume: ' in linked['text']:
        val=re.search(r'https://www\.linkedin\.com/in/[A-Za-z0-9_-]+/?',exact('F117','qualification'))
        if val:lines.append('LinkedIn: '+val.group(0))
    summary=exact('F134','qualification')
    summary_prefix='Current V3 professional summary: '
    if not summary.startswith(summary_prefix):
        raise ValueError('Authoritative profile summary changed')
    lines+=['', '## Professional Summary',summary[len(summary_prefix):],
            '', '## Relevant Technical Experience']
    for key in SKILL_FACTS:
        lines.append('- '+exact(key,'qualification'))
    lines.append('- '+exact(SPECIAL_NOTE_FACT,'qualification'))
    lines+=['','## Professional Experience']
    for role_id,ids in ROLE_FACTS.items():
        role=by_role.get(role_id)
        if not role:raise ValueError('Source role missing: '+role_id)
        dates=role['dates'] if role_id in ('R01','R02','R03') else 'Earlier Career'
        lines+=['', '### '+role['employer'],role['title']+' | '+dates]
        for key in ids:lines.append('- '+exact(key,'experience',role_id))
    lines+=['', '## Additional Relevant Capabilities']
    for key in ('F064','F082','F085','F095'):
        lines.append('- '+exact(key,'qualification'))
    lines+=['', '*PRIVATE REVIEW DRAFT — not approved for employer submission.*']
    content='\n'.join(lines)+'\n'
    return content,{'review_notes':[
        'Production/broadcast-specific workflows: do not claim experience without documented evidence.',
        'macOS support depth and SCCM: confirm actual hands-on scope before making any claim.',
        'Jamf familiarity is not hands-on administration.',
        'Degree-equivalency, current posting availability, shift/on-call expectations and work authorization require separate review.',
        'Confirm displayed email and phone are still the intended job-search contact details.',
        ],'contact_keys_inserted':confirmed_keys,'job_id':job_id,'profile_sha256':hashlib.sha256(profile.encode()).hexdigest(),
                   'source_fact_ids':list(dict.fromkeys(used)),
                   'qualification_verified':False,'resume_approved':False,
                   'application_authorized':False,'applications_submitted':0}


def run(*,profile_path=RESUME_PATH,output_dir=OUTPUT_DIR,authorized_answers=None):
    from pypdf import PdfReader
    from app.pdf_generator import _build
    profile=Path(profile_path).read_text(encoding='utf-8')
    if authorized_answers is None:
        from app.application_automation import answers
        authorized_answers=answers()
    markdown,audit=render(profile,authorized_answers=authorized_answers)
    target=Path(output_dir)
    target.mkdir(parents=True,exist_ok=True,mode=0o700)
    target.chmod(0o700)
    stamp=datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S_%f')
    base=target/f'job_{JOB_ID}_disney_resume_review_{stamp}'
    pdf_bytes=None
    for size,leading in ((10,13),(9.5,12),(9,11.5)):
        pdf_bytes=_build(markdown.splitlines(),size,leading)
        pages=PdfReader(BytesIO(pdf_bytes)).pages
        if len(pages)<=2:break
    if len(pages)>2:
        raise ValueError('Resume exceeds two readable pages; no PDF published')
    if not all((p.extract_text() or '').strip() for p in pages):
        raise ValueError('Resume PDF must contain selectable text')
    # Bind the immutable PDF bytes to the source-only sidecar before making
    # either document available for review. A replaced PDF cannot pass preflight.
    audit['rendered_pdf_sha256']=hashlib.sha256(pdf_bytes).hexdigest()
    audit['rendered_markdown_sha256']=hashlib.sha256(markdown.encode()).hexdigest()
    pdf_path=base.with_suffix('.pdf')
    with pdf_path.open('xb') as fp:fp.write(pdf_bytes)
    pdf_path.chmod(0o600)
    try:
        md=save_private({'markdown':markdown,'provenance':audit},base.with_suffix('.json'))
    except Exception:
        pdf_path.unlink()
        raise
    return {'json':md,'pdf':pdf_path,'pages':len(pages),'source_facts':len(audit['source_fact_ids']),
            'approved':False,'sent':False}

def main():
    argparse.ArgumentParser(description='Create private, source-only Disney resume review draft').parse_args()
    result=run()
    print('PRIVATE_RESUME_DRAFT_JSON',result['json'])
    print('PRIVATE_RESUME_DRAFT_PDF',result['pdf'])
    print('PAGES',result['pages'],'SOURCE_FACTS',result['source_facts'])
    print('APPROVED',result['approved'],'SUBMITTED',result['sent'])

if __name__=='__main__':main()
