"""Read-only, seven-day post-repair attempt reliability for System Health."""
from collections import Counter
from datetime import date, datetime, timedelta
from sqlalchemy import text
from app.database import engine
from app.resume_success_metrics import REPAIR_CUTOFF, GENESIS_TIMEZONE

DAYS = 7


def rolling_post_repair(*, connection=None, today=None, cutoff=REPAIR_CUTOFF):
    """Daily local finished attempts after the repair, never job or timer runs.

    Historical naive completed_at timestamps are Genesis local. Aware stamps are
    converted to Genesis local; undated/invalid attempts cannot be assigned a day.
    Days with both outcomes show 'Mixed'; no-attempt days are not failures.
    """
    today = today or datetime.now(GENESIS_TIMEZONE).date()
    if isinstance(today, datetime):
        today = today.astimezone(GENESIS_TIMEZONE).date() if today.tzinfo else today.date()
    start = today - timedelta(days=DAYS-1)

    def read(db):
        daily = {start+timedelta(days=i):Counter() for i in range(DAYS)}
        unclassified = 0
        for record in db.execute(text("""SELECT status, completed_at FROM resume_history
                         WHERE status IN ('completed','failed')""")).mappings():
            try:
                moment = datetime.fromisoformat(str(record['completed_at']))
                if moment.tzinfo:
                    moment = moment.astimezone(GENESIS_TIMEZONE).replace(tzinfo=None)
            except (TypeError, ValueError):
                unclassified += 1
                continue
            if moment < cutoff:
                continue
            if start <= moment.date() <= today:
                daily[moment.date()][record['status']] += 1
        days=[]
        summary=Counter()
        for day,counts in daily.items():
            passed,failed = counts['completed'],counts['failed']
            status=('Mixed' if passed and failed else 'Successful' if passed else
                    'Failed' if failed else 'No attempts')
            summary[status] += 1
            summary['completed'] += passed
            summary['failed'] += failed
            attempts=passed+failed
            days.append({'day':day.isoformat(),'state':status,'completed':passed,
                         'failed':failed,'attempts':attempts})
        attempts=summary['completed']+summary['failed']
        return {'days':days,'days_with_success':summary['Successful']+summary['Mixed'],
                'days_with_failure':summary['Failed']+summary['Mixed'],
                'successful_days_only':summary['Successful'],
                'failed_days_only':summary['Failed'], 'mixed_days':summary['Mixed'],
                'no_attempt_days':summary['No attempts'],
                'completed':summary['completed'],'failed':summary['failed'],
                'attempts':attempts,
                'rate':round(100*summary['completed']/attempts,1) if attempts else None,
                'cutoff':cutoff.isoformat(timespec='seconds'),
                'unclassified_timestamps':unclassified}
    if connection is not None:
        return read(connection)
    with engine.connect() as db:
        return read(db)
