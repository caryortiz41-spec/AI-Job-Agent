"""Conservative, read-only qualification triage with exact source quotations.

No inferred credentials, verified matches, score updates, applications or employer
contact. Missing extracted items never means the posting has no requirements.
"""
import re
from pathlib import Path
from app.profile_evidence import build_evidence_catalog
from app.qualification_section_review import review_clues
from app.labeled_qualification_review import labeled_qualifications

START=re.compile(r'\b(?:Basic Qualifications|Minimum Qualifications|Minimum Requirements|Required Qualifications|Qualifications Required|Required Experience and Education)\b',re.I)
END=re.compile(r'\b(?:Skills|Benefits|What we offer|Equal Opportunity Employer|Equal Employment Opportunity|Preferred Qualifications|Preferred Requirements)\b',re.I)

# All patterns explicitly state that the listed requirement is mandatory.
CHECKS=(
    ('Required education',r"(?:Associate(?:'s|s)?|Bachelor(?:'s|s)?|Master(?:'s|s)?|Doctoral)\s+Degree\s*\(required\)"),
    ('Required education',r"(?:Associate(?:'s|s)?|Bachelor(?:'s|s)?|Master(?:'s|s)?|Doctoral)\s+Degree\s+(?:is\s+)?required\b"),
    ('Required certification',r'(?:Project Management Professional(?:\s*[-–]\s*Project Management Institute)?|PMP|CISSP|CISM|CCNA|CompTIA Security\+)\s*\(required\)'),
    ('Required certification',r'(?:PMP|CISSP|CISM|CCNA|CompTIA Security\+)\s+certification\s+(?:is\s+)?required\b'),
    ('Required experience',r'\b\d+\s*[-–]\s*\d+\s+years?[’\']?\s+experience\s+in\s+[^()]{8,110}\(required\)'),
    ('Required experience',r'\b(?:minimum of|at least)\s+\d+\s+years?\s+(?:of\s+)?(?:relevant\s+)?(?:project management|IT|information technology|systems administration|network engineering)\s+experience\b'),
    ('Required experience',r'\b\d+\+?\s+years?\s+of\s+(?:project management|IT|information technology|systems administration|network engineering)\s+experience\s+(?:is\s+)?required\b'),
)


def explicit_requirements(description):
    if not isinstance(description,str) or not description.strip():return []
    heading=START.search(description)
    if not heading:return []
    section=description[heading.end():heading.end()+3500]
    end=END.search(section)
    if end:section=section[:end.start()]
    found=[];spans=set()
    for category,pattern in CHECKS:
        for hit in re.finditer(pattern,section,re.I):
            # Even within qualifications, a preferred/optional context must not
            # be silently promoted to an explicit mandatory requirement.
            preceding=section[max(0,hit.start()-45):hit.start()]
            if re.search(r'\b(?:preferred|optional|desired|nice to have)\s*[:,-]?\s*$',preceding,re.I):continue
            key=(hit.start(),hit.end())
            if key in spans:continue
            spans.add(key)
            found.append((hit.start(),{'category':category,'posting_quote':hit.group(0).strip(),
                'review_status':'Human evidence verification required'}))
    return [value for _,value in sorted(found,key=lambda pair:pair[0])]


def potential_evidence(requirement,profile):
    """Return source-exact project-work excerpts only; not credential attestations.

    Credential presence in prose, especially a lapsed credential, cannot
    establish an active credential or educational award.
    """
    if requirement['category']!='Required experience' or not isinstance(profile,str):return []
    quote=requirement['posting_quote'].lower()
    if not re.search(r'project\s+(?:coordination|management)|project\s+manager',quote):return []
    catalog=build_evidence_catalog(profile)
    evidence=[]
    for key,entry in catalog.items():
        body=entry['text']
        if len(body)>500 or not re.search(r'\b(?:projects?|project management|project coordination)\b',body,re.I):continue
        if not re.search(r'\b(?:coordinat\w*|manag\w*|deliver\w*|led)\b',body,re.I):continue
        if re.search(r'\b(?:not current certifications|expired|do not invent|do not represent)\b',body,re.I):continue
        if profile[entry['start']:entry['end']]!=body:continue
        evidence.append({'source_id':key,'exact_profile_excerpt':body,
            'interpretation':'Potentially related project work; role, scope and required years need manual verification'})
        if len(evidence)==3:break
    return evidence


def brief(job,profile=None):
    """Read-only diagnostic. Never validates a qualification or saves a score."""
    if profile is None:
        from app.ai_matcher import RESUME_PATH
        profile=RESUME_PATH.read_text(encoding='utf-8') if RESUME_PATH.is_file() else ''
    reqs=explicit_requirements(job.description)
    for req in reqs:
        req['potential_profile_evidence']=potential_evidence(req,profile)
        req['evidence_status']='Not independently verified'
    return {'job_id':job.id,'title':job.title,'company':job.company,
            'location':job.location,'salary_known':job.salary_min is not None or job.salary_max is not None,
            'saved_match_score':job.match_score,'requirements':reqs,
            'additional_review_clues':review_clues(job.description),
            'labeled_qualifications':labeled_qualifications(job.description),
            'status':'MANUAL_QUALIFICATION_REVIEW',
            'extraction_limit':'Only certain explicitly mandatory minimum requirements are detected. Review the complete posting and confirm any credential or degree directly.',
            'source_url':job.url}
