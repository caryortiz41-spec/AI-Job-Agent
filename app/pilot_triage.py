"""Offline, redacted explanation of controlled-live-pilot blockers.

The triage is advisory, never an approval, and cannot submit to employers.
Raw URLs, applicant values, names, and other external content are omitted.
"""
from __future__ import annotations
import argparse
import json
from collections import Counter

FORM_ACTIONS = {
    'CAPTCHA_OR_AUTHENTICATION': 'Manual browser review: authentication or CAPTCHA cannot be bypassed',
    'UNMAPPED_REQUIRED_FIELDS': 'Review required employer questions and form controls manually',
    'POSTING_UNAVAILABLE': 'Find a current, independently accessible employer posting',
    'UNSUPPORTED_FORM': 'Use an attended/manual application for an unsupported form',
}


def evaluate(compatibility: dict | None) -> dict:
    compatibility = compatibility if isinstance(compatibility, dict) else {}
    rows = compatibility.get('rows')
    if not isinstance(rows, list):
        rows = []
    result = []
    codes = Counter()
    for row in rows:
        if not isinstance(row, dict):
            continue
        job_id = row.get('job_id')
        if not isinstance(job_id, int) or isinstance(job_id, bool) or job_id < 1:
            continue
        actions = []
        score = row.get('preliminary_score')
        if not row.get('preliminary_screen_passed'):
            actions.append('Recheck role qualifications, salary floor, and preliminary eligibility')
        reasons = row.get('preliminary_screen_reasons')
        # These are locally generated explanations; never echo free text from source.
        if isinstance(reasons, list):
            reason_text = ' '.join(str(s).lower() for s in reasons if isinstance(s, str))
            if 'salary' in reason_text:
                actions.append('Verify the listed salary or obtain explicit salary review')
            if any(s in reason_text for s in ('credential', 'degree', 'qualification', 'overlap')):
                actions.append('Review evidence for mandatory qualifications; do not invent credentials')
        form_reason = row.get('form_reason')
        if row.get('form_supported') is not True:
            if form_reason in FORM_ACTIONS:
                codes[form_reason] += 1
                actions.append(FORM_ACTIONS[form_reason])
            else:
                codes['FORM_NOT_VERIFIED'] += 1
                actions.append('Run a fresh read-only employer-form inspection')
        if row.get('qualification_verified') is not True:
            actions.append('Obtain an individually attested qualification review')
        if not actions:
            actions.append('Request individual posting review and explicit pilot authorization')
        result.append({
            'job_id': job_id,
            'preliminary_score': score if type(score) in (int, float) and 0 <= score <= 100 else None,
            'preliminary_screen_passed': row.get('preliminary_screen_passed') is True,
            'form_supported': row.get('form_supported') is True,
            'qualification_verified': row.get('qualification_verified') is True,
            'action_required': list(dict.fromkeys(actions)),
            # No row can authorize a real application merely through triage.
            'live_submission_authorized': False,
        })
    return {
        'mode': 'read_only_local_triage',
        'posting_count': len(result),
        'form_issue_counts': dict(sorted(codes.items())),
        'posting_actions': result,
        'all_submissions_locked': True,
        'note': 'Preliminary scores do not establish eligibility; no employer submission or authorization occurs.',
    }


def main() -> None:
    parser = argparse.ArgumentParser(description='Redacted read-only pilot compatibility triage')
    parser.add_argument('--from-release-json', help='Path to an existing local release report JSON')
    options = parser.parse_args()
    if options.from_release_json:
        from pathlib import Path
        report = json.loads(Path(options.from_release_json).read_text(encoding='utf-8'))
    else:
        from app.release_acceptance import report as release_report
        report = release_report()
    print(json.dumps(evaluate(report.get('current_live_form_compatibility')), indent=2))

if __name__ == '__main__':
    main()
