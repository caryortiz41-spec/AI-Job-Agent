"""Read-only review flags for model-generated qualification gaps.

A model's paraphrase is not evidence that a qualification is mandatory.
Never changes a match score, a verified state, or application authorization.
"""
import json,re
from pathlib import Path
from sqlalchemy import text
from app.database import engine
from app.ai_matcher import RESUME_PATH

OUTPUT=Path(__file__).resolve().parents[1]/'data/application_readiness/ornl_gap_crosscheck_latest.json'
MANDATORY=re.compile(r'\b(?:Basic Qualifications|Minimum Qualifications|Required Qualifications)\s*:',re.I)
PREFERRED=re.compile(r'\b(?:Preferred Qualifications|Desired Qualifications)\s*:',re.I)
GAP=re.compile(r'^\s*-\s*\[UNVERIFIED\]\s*(.+)',re.M)
TERMS={
 'SAP':re.compile(r'\bSAP\b',re.I),
 'Microsoft Graph':re.compile(r'\bMicrosoft Graph\b',re.I),
 'PowerShell':re.compile(r'\bPowerShell\b',re.I),
 'REST APIs':re.compile(r'\bREST\s+APIs?\b',re.I),
 'VMware':re.compile(r'\bVMware\b',re.I),
 'SharePoint':re.compile(r'\bSharePoint\b',re.I),
}

def evidence_lines(term,profile):
    pattern=TERMS[term]
    return [line.strip()[:210] for line in profile.splitlines()
            if pattern.search(line) and line.strip()][:3]

def analyze(description,reason,profile):
    required=MANDATORY.search(description or '')
    preferred=PREFERRED.search(description or '')
    required_text=(description[required.end():preferred.start()] if required and preferred and preferred.start()>required.end()
       else (description[required.end():required.end()+2400] if required else ''))
    preferred_text=(description[preferred.end():preferred.end()+2600] if preferred else '')
    gaps=GAP.findall(reason or '')
    findings=[]
    for gap in gaps:
        references=[term for term,pattern in TERMS.items() if pattern.search(gap)]
        evidence={term:evidence_lines(term,profile) for term in references if evidence_lines(term,profile)}
        preferred_terms=[term for term in references if TERMS[term].search(preferred_text)]
        required_terms=[term for term in references if TERMS[term].search(required_text)]
        reason_flags=[]
        if evidence:reason_flags.append('Profile contains potentially relevant evidence; model absence claim requires manual verification')
        if ('required in preferred qualifications' in gap.casefold() or
            ('required' in gap.casefold() and preferred_terms and not required_terms)):
            reason_flags.append('Model describes preferred section as required; check posting before treating as mandatory')
        if reason_flags:
            findings.append({'model_gap':gap,'review_flags':reason_flags,
                'profile_evidence_lines':evidence,
                'preferred_section_terms':preferred_terms,
                'basic_section_terms':required_terms,
                'decision':'human_review_only'})
    return {'model_gap_count':len(gaps),'flagged_gaps':findings,
            'source_has_basic':bool(required),'source_has_preferred':bool(preferred),
            'qualifications_verified':False,'score_modified':False,'application_authorized':False}

def run(ids=(330,339),output=OUTPUT,target=engine,profile_path=RESUME_PATH):
    profile=Path(profile_path).read_text(encoding='utf-8')
    report=[]
    with target.connect() as db:
        for job_id in ids:
            row=db.execute(text('''SELECT j.id,j.title,j.url,j.description,
                  v.attempted_score,v.status AS verification_status,v.review_reason
                  FROM jobs j LEFT JOIN match_verifications v ON v.job_id=j.id
                  WHERE j.id=:id'''),{'id':job_id}).mappings().first()
            if not row:continue
            findings=analyze(row['description'],row['review_reason'],profile)
            report.append(dict(job_id=job_id,title=row['title'],url=row['url'],
                  preliminary_score=row['attempted_score'],
                  verification_status=row['verification_status'],**findings))
    result={'mode':'read_only_human_review','jobs':report,'submissions':0}
    path=Path(output);path.parent.mkdir(parents=True,exist_ok=True)
    temp=path.with_suffix('.json.tmp')
    temp.write_text(json.dumps(result,indent=2,ensure_ascii=False)+'\n',encoding='utf-8')
    temp.replace(path)
    print('Qualification crosscheck:',len(report),'roles,',
          sum(len(r['flagged_gaps']) for r in report),'possible model gap errors; no scoring or applications')
    return result

if __name__=='__main__':run()
