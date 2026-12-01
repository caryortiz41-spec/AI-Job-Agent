"""Conservative machine candidate screening under the user's standing consent.

Never attests semantic correctness, awards a verified match, creates a human
review record, claims a credential, or submits an application. The applicant
may choose to apply based on a preliminary score, provided all factual form
responses and separate duplicate/submission gates are independently safe.
"""
import math,re
from app.experience_overlap_review import PATTERNS
from app.profile_evidence import build_evidence_catalog
from app.qualification_review_brief import explicit_requirements
from app.labeled_qualification_review import labeled_qualifications
from app.qualification_evidence_flags import flags
from app.role_review_priority import classify_title

CREDENTIAL= re.compile(r'\b(?:PMP|CISSP|CISM|CCNA|CCNP|CCIE|Security\+|certification|certified|licen[sc]e)\b',re.I)
DEGREE=re.compile(r"\b(?:degree|bachelor|master|associate(?:'s)?|doctorate|PhD)\b",re.I)
MANDATORY=re.compile(r'\b(?:required|must|minimum|mandatory|essential|shall|need to have)\b',re.I)
PREFERRED=re.compile(r'\b(?:preferred|nice to have|bonus|optional|desirable)\b',re.I)

def screen(job,profile,rules):
    """Return decision with factual signals; never 'verified'."""
    reasons=[]
    if not rules.get('automatic_submission_enabled'):
        reasons.append('Standing application consent disabled')
    score=job.get('match_score')
    if (type(score) not in (int,float) or not math.isfinite(score) or
        score<max(75,rules.get('minimum_match_score',75))):
        reasons.append('Score below 75% or absent')
    if job.get('category') not in rules.get('approved_categories',()):
        reasons.append('Unapproved IT category')
    low=job.get('salary_min')
    high=job.get('salary_max')
    floor=max(65000,rules.get('minimum_annual_salary',65000))
    if (not isinstance(low,(int,float)) or not math.isfinite(low) or low<floor or
        (isinstance(high,(int,float)) and high<floor)):
        reasons.append('Salary floor not independently established')
    description=job.get('description') or ''
    if len(description.strip())<150:
        reasons.append('Full job posting unavailable')
    group,_,_=classify_title(job.get('title'))
    if group not in (0,1,2):
        reasons.append('Title not in conservative IT operations / delivery targets')
    evidence=list(build_evidence_catalog(profile).values())
    topics=[name for name,pattern in PATTERNS.items()
            if pattern.search(description) and any(pattern.search(item['text']) for item in evidence)]
    if len(topics)<2:
        reasons.append('Fewer than two literal profile/job work-area overlaps')
    explicit=explicit_requirements(description)
    labeled=labeled_qualifications(description)
    if flags(explicit,labeled):
        reasons.append('Mandatory credential or education requires individual review')
    # Cautious fallback for flattened postings where section extraction may
    # not recognize required degree/certification language.
    for match in re.finditer(r'[^.!?\n]{0,180}',description):
        sentence=match.group().strip()
        if not sentence or not MANDATORY.search(sentence):continue
        if PREFERRED.search(sentence):continue
        if CREDENTIAL.search(sentence) or DEGREE.search(sentence):
            reasons.append('Possible mandatory credential or degree; manual review')
            break
    return {'eligible_for_submission_checks':not reasons,
            'match_verified':False,'human_review_fabricated':False,
            'evidence_topics':topics[:8],
            'reasons':sorted(set(reasons)),
            'explanation':'Standing user consent and conservative preliminary role match, not independent qualification verification'}
