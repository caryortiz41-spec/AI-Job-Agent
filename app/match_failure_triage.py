"""Read-only breakdown of incomplete local AI assessments; no automatic retries.

These historical failures have no defensible score. A diagnostic is not a
qualification verification and must never be converted into a saved score.
"""
import hashlib
import json
import math
from collections import Counter
from pathlib import Path
from sqlalchemy import text
from app.ai_matcher import RESUME_PATH
from app.database import engine

CATEGORIES = {
    'preliminary_unverified': ('Preliminary AI assessment awaiting verification', 'Review source evidence, gaps and mandatory qualifications; never promote the preliminary score automatically'),
    'evidence_audit_failed': ('Evidence audit failed', 'Review unsupported or contradictory evidence; never reuse preliminary score as verified'),
    'verification_incomplete': ('Full score or gap verification incomplete', 'Manual review required before any score may be treated as verified'),
    'legacy_format': ('Older response format', 'Needs fresh evidence-constrained evaluation'),
    'transport': ('Model connection interruption', 'Check the local model before an explicit retry'),
    'contradiction': ('Contradictory experience claim', 'Requires corrected gap assessment and review'),
    'other': ('Other assessment failure', 'Inspect the local diagnostic before retrying'),
}

def classify(reason):
    reason=reason or ''
    if reason.startswith('PRELIMINARY — unverified AI assessment.'):
        return 'preliminary_unverified'
    if reason.startswith('Evidence audit failed.'):
        return 'evidence_audit_failed'
    if reason.startswith('Initial evidence and gap checks passed, but'):
        return 'verification_incomplete'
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
                   v.attempted_score, j.title, j.company, j.status AS job_status,
                   j.match_score, j.dismissed_at, j.salary_min, j.salary_max
             FROM match_verifications v JOIN jobs j ON j.id=v.job_id
             WHERE v.status='needs_review' AND v.attempts>0
             ORDER BY v.job_id''')).mappings().all()
    rows=[]
    priority=[]
    for record in records:
        raw_score=record['attempted_score']
        provisional_score=(raw_score if type(raw_score) in (int,float) and
                           math.isfinite(raw_score) and 0 <= raw_score <= 100 else None)
        kind=classify(record['review_reason'])
        active=(record['dismissed_at'] is None and record['job_status'] in ('New','Interested')
                and record['match_score'] is None)
        if active and kind=='preliminary_unverified' and provisional_score is not None and provisional_score>=75:
            floor_min=record['salary_min']
            priority.append({'job_id':record['job_id'], 'provisional_score':provisional_score,
                 'salary_floor_supported_by_listed_minimum':
                    type(floor_min) in (int,float) and math.isfinite(floor_min) and floor_min>=65000,
                 'manual_evidence_review_required':True,
                 'verified_match':False, 'submission_authorized':False})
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
                     'job_status':record['job_status'], 'active_unscored':active,
                     'has_preliminary_score':provisional_score is not None,
                     'verified_match':False, 'submission_authorized':False})
    priority.sort(key=lambda row:(-row['provisional_score'], row['job_id']))
    return {'count':len(rows),
            'counts':dict(Counter(row['category'] for row in rows)),
            'active_unscored_review_count':sum(row['active_unscored'] for row in rows),
            'active_high_preliminary_review_count':len(priority),
            'high_preliminary_review_candidates':priority,
            'preliminary_scores_are_unverified':True,
            'submissions_authorized':0,
            'rows':rows,'read_only':True}

if __name__=='__main__':
    report=snapshot()
    print('Pending evidence reviews:',report['count'],'categories:',report['counts'])
    print('Active high preliminary scores requiring manual evidence review:',
          report['active_high_preliminary_review_count'])
    # Never print private employer/job names, source text or applicant details.
    for row in report['high_preliminary_review_candidates']:
        print('Job #'+str(row['job_id']), 'preliminary score',row['provisional_score'],
              'verified: no; salary evidence:',
              'listed minimum at least $65k' if row['salary_floor_supported_by_listed_minimum']
              else 'requires separate review')
