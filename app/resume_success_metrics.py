"""Read-only attempt-based resume reliability metrics; no generation or delivery."""
from collections import Counter
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo
from sqlalchemy import text
from app.database import engine

DAYS = 14
# Deployment checkpoint grounded in the timestamp of the correction on Genesis.
REPAIR_CUTOFF = datetime(2026, 11, 15, 20, 56, 9)
GENESIS_TIMEZONE = ZoneInfo('America/New_York')


def repair_comparison(*, connection=None, cutoff=REPAIR_CUTOFF):
    """Count successful vs failed local resume attempts on each side of deployment.

    Historical completed_at values are local naive timestamps; offset-aware values
    are converted to Genesis local time. Missing/invalid dates are unclassified.
    Attempts are not unique jobs and results do not establish causation.
    """
    def read(db):
        groups = {'before': Counter(), 'after': Counter()}
        unknown = 0
        rows = db.execute(text("""SELECT status, completed_at FROM resume_history
            WHERE status IN ('completed', 'failed')""")).mappings()
        for item in rows:
            try:
                stamp = datetime.fromisoformat(str(item['completed_at']))
                if stamp.tzinfo is not None:
                    stamp = stamp.astimezone(GENESIS_TIMEZONE).replace(tzinfo=None)
            except (ValueError, TypeError):
                unknown += 1
                continue
            group = 'before' if stamp < cutoff else 'after'
            groups[group][item['status']] += 1
        def summary(counter):
            passed, failed = counter['completed'], counter['failed']
            total = passed + failed
            return {'completed':passed, 'failed':failed, 'attempts':total,
                    'rate':round(passed * 100 / total, 1) if total else None}
        return {'cutoff':cutoff.isoformat(timespec='seconds'),
                'before':summary(groups['before']),'after':summary(groups['after']),
                'unclassified':unknown}
    if connection is not None:
        return read(connection)
    with engine.connect() as db:
        return read(db)



def classify_failure(reason):
    """Stable broad categories, never expose private model output or diagnostics."""
    text_reason = (reason or '').lower()
    if 'duplicate resume source selections' in text_reason:
        return 'Duplicate evidence selections'
    if 'resume plan rejected:' in text_reason:
        return 'Other resume-plan validation'
    if any(word in text_reason for word in ('timeout','connection','unavailable','busy')):
        return 'Model or connection interruption'
    if any(word in text_reason for word in ('pdf', 'document', 'file', 'permission')):
        return 'Document generation or files'
    return 'Other recorded failure'


def success_metrics(*, connection=None, today=None):
    """Count recorded completed/failed attempts (not unique jobs or scheduled days).

    Only a valid local completion date is assigned to a day. Invalid/missing dates
    remain in all-time totals, but not the daily trend.
    """
    today = today or date.today()
    if isinstance(today, datetime):
        today = today.date()
    start = today - timedelta(days=DAYS - 1)

    def read(db):
        rows = db.execute(text("""SELECT status, completed_at, error_message
            FROM resume_history WHERE status IN ('completed','failed')""")).mappings()
        counts = Counter()
        daily = {start + timedelta(days=i): Counter() for i in range(DAYS)}
        reasons = Counter()
        undated = 0
        for entry in rows:
            status = entry['status']
            counts[status] += 1
            if status == 'failed':
                reasons[classify_failure(entry['error_message'])] += 1
            stamp = entry['completed_at']
            try:
                day = datetime.fromisoformat(str(stamp)).date() if stamp else None
            except ValueError:
                day = None
            if day is None:
                undated += 1
            elif start <= day <= today:
                daily[day][status] += 1
        total = counts['completed'] + counts['failed']
        trend = []
        for day, row in daily.items():
            attempted = row['completed'] + row['failed']
            trend.append({'day':day.isoformat(),'completed':row['completed'],
                          'failed':row['failed'],'attempts':attempted,
                          'rate':round(row['completed'] * 100 / attempted, 1) if attempted else None})
        recent_completed = sum(row['completed'] for row in daily.values())
        recent_failed = sum(row['failed'] for row in daily.values())
        recent_total = recent_completed + recent_failed
        return {'completed':counts['completed'], 'failed':counts['failed'], 'attempts':total,
                'rate':round(counts['completed'] * 100 / total, 1) if total else None,
                'recent_completed':recent_completed,'recent_failed':recent_failed,
                'recent_attempts':recent_total,
                'recent_rate':round(recent_completed * 100 / recent_total, 1) if recent_total else None,
                'recent_days':DAYS,'trend':trend,
                'failure_reasons':[{'reason':reason,'count':count} for reason,count in reasons.most_common()],
                'undated':undated}
    if connection is not None:
        return read(connection)
    with engine.connect() as db:
        return read(db)
