"""Extractive, offline Disney #398 requirement-to-profile review matrix.

A local keyword or cited fact is NOT independent qualification verification.
The saved requisition may be closed; the report never changes application state.
"""
from __future__ import annotations
import argparse
import hashlib
import json
import re
from pathlib import Path
from sqlalchemy import text
from app.ai_matcher import RESUME_PATH
from app.disney_resume_draft import JOB_ID,OUTPUT_DIR
from app.pilot_evidence_brief import save_private
from app.resume_source import parse_profile

# Each label maps to an exact posting phrase/pattern and PRESELECTED profile facts.
# Alternative experience is presented as an OR requirement, not three separate
# required credentials. Missing profile evidence is a question, not a rejection.
ITEMS=(
 ('degree_or_equivalent','education','bachelor.{0,180}?(?:and/or|or) equivalent work experience',('F001','F005'), 'Confirm Disney accepts the documented equivalent work experience'),
 ('it_service_years','minimum','3\\+ years in IT technology service',('F001','F005','F015'), 'Confirm minimum tenure and nature of hands-on IT service experience'),
 ('imaging_deployment','minimum','image creation/build, OS troubleshooting and application deployment',('F119','F092'), 'Confirm exact enterprise imaging and application deployment tooling and scope'),
 ('windows_macos','minimum','Windows and macOS',('F119',), 'Windows supported; clarify hands-on macOS administration depth'),
 ('sharepoint_collaboration','minimum','SharePoint and cloud-based collaboration tools',('F119','F024'), 'Confirm SharePoint and collaboration platform responsibilities'),
 ('device_management_alternatives','minimum','PowerShell, SCCM, or Jamf for device management',('F052','F119','F018'), 'Document PowerShell-specific device work; do not claim SCCM or hands-on Jamf'),
 ('network_telephony','minimum','Network infrastructure \\(wired/wireless\\) and telephony',('F064','F085'), 'Confirm telephony and networking depth, protocols and cabling'),
 ('documentation_customer_service','minimum','Strong documentation, customer service, and communication skills',('F011','F004'), 'Confirm relevant technical documentation and stakeholder support'),
 ('project_management','minimum','Project Management experience',('F089','F092'), 'Confirm deployment and project management involvement'),
 ('broadcast_environment','role_duties','broadcast / media engineering workflows',(), 'No production-broadcast expertise established; discuss transferability'),
 ('schedule','working_conditions','Late night/weekend shifts as needed',(), 'Confirm willingness and availability for shifts based on on-air needs'),
)


# Stable semantic anchors prevent positional fact IDs from silently drifting
# onto unrelated content after a profile edit. All text stays in private reports.
FACT_ANCHORS={
 'F001':'Provided Windows server, storage',
 'F005':'Led enterprise IT infrastructure',
 'F015':'Provided enterprise IT systems administration',
 'F119':'At MUSC, administered Windows 10/11',
 'F092':'Experienced in infrastructure readiness assessments',
 'F024':'Systems & Cloud: Windows Server',
 'F052':'Extensive hands-on experience writing and maintaining PowerShell',
 'F018':'Familiarity with Jamf; not hands-on experience.',
 'F064':'Ubiquiti UniFi wireless networking',
 'F085':'Active Directory and DNS deployment and administration',
 'F011':'Developed support procedures and technical documentation',
 'F004':'Worked with research personnel and technical stakeholders',
 'F089':'Extensive experience coordinating and managing enterprise IT infrastructure projects',
}

def matrix(description,profile):
    if not isinstance(description,str) or not description.strip():raise ValueError('Missing saved posting')
    source=parse_profile(profile)
    facts=source['facts']
    rows=[]
    for code,group,pattern,ids,review in ITEMS:
        hits=list(re.finditer(pattern,description,re.I|re.S))
        if not hits:
            rows.append({'requirement_id':code,'group':group,
                         'posting_phrase_found':False,'saved_posting_excerpt':None,
                         'profile_evidence':[],'status':'source_posting_review_required',
                         'next_review_action':'Re-read complete current employer posting; original wording changed or missing'})
            continue
        hit=hits[0]
        evidence=[]
        for ident in ids:
            entry=facts.get(ident)
            if (entry is None or profile[entry['start']:entry['end']]!=entry['source']
                or ident not in FACT_ANCHORS or FACT_ANCHORS[ident] not in entry['text']):
                raise ValueError('Authoritative source fact changed: '+ident)
            evidence.append({'fact_id':ident,'exact_profile_fact':entry['text'],
                             'source_scope':entry['scope'],'kind':entry['kind']})
        rows.append({'requirement_id':code,'group':group,'posting_phrase_found':True,
                     'saved_posting_excerpt':hit.group(0).strip(),
                     'profile_evidence':evidence,
                     'status':'literal_evidence_for_manual_review' if evidence else 'unresolved_without_documented_evidence',
                     'next_review_action':review})
    return {'mode':'local_private_disney_requirement_review','job_id':JOB_ID,
            'saved_posting_sha256':hashlib.sha256(description.encode()).hexdigest(),
            'career_profile_sha256':hashlib.sha256(profile.encode()).hexdigest(),
            'rows':rows,'literal_evidence_topic_count':sum(bool(r['profile_evidence']) and r['posting_phrase_found'] for r in rows),
            'unresolved_topics':sum(not r['profile_evidence'] or not r['posting_phrase_found'] for r in rows),
            'posting_currently_verified':False,'qualification_verified':False,
            'application_authorized':False,'applications_submitted':0,
            'note':'Evidence is not qualification proof. Current Disney posting availability is unconfirmed; all employer applications remain blocked.'}

def run(*,db_engine=None,profile_path=RESUME_PATH,output=None):
    if db_engine is None:
        from app.database import engine
        db_engine=engine
    profile=Path(profile_path).read_text(encoding='utf8')
    with db_engine.connect() as db:
        row=db.execute(text('SELECT description,status,dismissed_at FROM jobs WHERE id=:id'),{'id':JOB_ID}).mappings().first()
    if not row or row['status'] not in ('New','Interested') or row['dismissed_at'] is not None:
        raise ValueError('Saved Disney lead is not active')
    report=matrix(row['description'],profile)
    target=Path(output) if output is not None else OUTPUT_DIR/'job_398_disney_requirements_review.json'
    save_private(report,target)
    return report,target

def main():
    argparse.ArgumentParser(description='Private Disney source evidence review').parse_args()
    report,path=run()
    print('PRIVATE_REQUIREMENT_MATRIX',path)
    print('REQUIREMENTS',len(report['rows']),'LITERAL_EVIDENCE_TOPICS',report['literal_evidence_topic_count'],
          'UNRESOLVED_TOPICS',report['unresolved_topics'],
          'EMPLOYER_AVAILABILITY_VERIFIED',report['posting_currently_verified'],
          'APPLICATIONS_SENT',report['applications_submitted'])

if __name__=='__main__':main()
