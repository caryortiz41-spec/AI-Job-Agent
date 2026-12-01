"""Conservative human-review flags. Never attest missing/held credentials.

Only exact source requirements and verified-profile assertions may support
further review. A missing mention in a resume is NOT proof of absence.
"""
import re

CREDENTIALS=(
 ('PMP', re.compile(r'\b(?:PMP|Project Management Professional)\b',re.I)),
 ('CCNP', re.compile(r'\bCCNP\b',re.I)),
 ('CCIE', re.compile(r'\bCCIE\b',re.I)),
 ('CISSP', re.compile(r'\bCISSP\b',re.I)),
 ('CISM', re.compile(r'\bCISM\b',re.I)),
 ('CCNA', re.compile(r'\bCCNA\b',re.I)),
 ('Security+', re.compile(r'\b(?:CompTIA\s+)?Security\+',re.I)),
)

def flags(explicit, labeled, profile=''):
    """Return review prompts, not pass/fail eligibility or rejection."""
    required=[(x.get('category',''),x.get('posting_quote','')) for x in explicit]
    required.extend((x.get('label',''),x.get('posting_quote',''))
                    for x in labeled if 'Required' in x.get('label',''))
    out=[]
    for category,quote in required:
        if not isinstance(quote,str):continue
        if re.search(r'education|degree',category,re.I):
            # An education equivalency might be elsewhere in flattened text;
            # never conclude a degree is mandatory without reading full listing.
            out.append({'type':'education_verification','posting_quote':quote,
                        'status':'Confirm accepted degree or equivalent experience; no degree attested by this report'})
        if re.search(r'certif',category,re.I):
            mentioned=[name for name,pattern in CREDENTIALS if pattern.search(quote)]
            # Terms like "such as CCNP" are examples, not necessarily
            # all mandatory. Never require every example.
            out.append({'type':'credential_verification','posting_quote':quote,
                        'named_credential_examples':mentioned,
                        'status':'Confirm exact accepted active certifications or alternatives; not verified from profile'})
    return out
