"""Read-only breakdown of incomplete local AI assessments; no automatic retries.

These historical failures have no defensible score. A diagnostic is not a
qualification verification and must never be converted into a saved score.
"""
import hashlib
import json
from pathlib import Path
from sqlalchemy import text
from app.ai_matcher import RESUME_PATH
from app.database import engine

CATEGORIES = {
    'legacy_format': ('Older response format', 'Needs fresh evidence-constrained evaluation'),
    'transport': ('Model connection interruption', 'Check the local model before an explicit retry'),
    'contradiction': ('Contradictory experience claim', 'Requires corrected gap assessment and review'),
    'other': ('Other assessment failure', 'Inspect the local diagnostic before retrying'),
}

def classify(reason):
    reason=reason or ''
    if 'Gaps must be explicitly unverified' in reason:
        return 'legacy_format'
    if any(f'({kind})' in reason for kind in ('ConnectionError','HTTPError','Timeout','ReadTimeout','ConnectTimeout')):
        return 'transport'
    if 'Potential contradiction:' in reason:
        return 'contradiction'
    return 'other'

def diagnostic_provenance(job_id, *, folder=None, profile_path=RESUME_PATH):
    """Read only: identify stale profile evidence without exposing raw AI output."""
    folder=Path(folder) if folder is not None else Path(__file__).resolve().parents[1]/'data/scoring_diagnostics'
    try:
        files=sorted(folder.glob(f'job_{int(job_id)}_*.json'))
        if not files:
            return 'no_saved_diagnostic'
        payload=json.loads(files[-1].read_text(encoding='utf-8'))
        prior=(payload.get('_career_evidence') or {}).get('profile_sha256')
        if not prior:
            return 'unknown_profile_version'
        current=hashlib.sha256(Path(profile_path).read_bytes()).hexdigest()
        return 'current_profile' if prior==current else 'previous_profile_version'
    except (OSError,ValueError,TypeError,AttributeError):
        return 'unreadable_diagnostic'

def snapshot(target=engine):
    with target.connect() as db:
        records=db.execute(text('''SELECT v.job_id, v.review_reason, v.attempts, v.last_checked_at,
                   j.title, j.company, j.status AS job_status
             FROM match_verifications v JOIN jobs j ON j.id=v.job_id
             WHERE v.status='needs_review' AND v.attempted_score IS NULL AND v.attempts>0
             ORDER BY v.job_id''')).mappings().all()
    rows=[]
    for record in records:
        kind=classify(record['review_reason'])
        provenance=diagnostic_provenance(record['job_id']) if kind!='transport' else 'no_saved_diagnostic'
        recommendation=(
            'Archived result used an older career profile; do not reuse its score. Reevaluate from current evidence'
            if provenance=='previous_profile_version' else CATEGORIES[kind][1]
        )
        rows.append({'job_id':record['job_id'],'title':record['title'],'company':record['company'],
                     'category':kind,'category_label':CATEGORIES[kind][0],
                     'diagnostic_provenance':provenance,
                     'recommendation':recommendation,
                     'attempts':record['attempts'],'last_checked_at':record['last_checked_at'],
                     'job_status':record['job_status']})
    return {'count':len(rows), 'counts':{name:sum(r['category']==name for r in rows) for name in CATEGORIES},
            'rows':rows,'read_only':True}

if __name__=='__main__':
    report=snapshot()
    print('Failed assessments:',report['count'],'categories:',report['counts'])
    for row in report['rows']:
        print('#'+str(row['job_id']),row['category_label'],'—',row['company'],row['title'])
