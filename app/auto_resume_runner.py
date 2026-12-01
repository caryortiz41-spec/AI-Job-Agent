"""Prepare one tailored resume per run without submitting applications."""

import argparse

from app.auto_resume import select_resume_candidates
from app.resume_history import latest_completed_resume
from app import resume_tasks


def prepare_resumes(limit=1, *, scheduled=False):
    if not 1 <= limit <= 10:
        raise ValueError("Resume preparation limit must be between 1 and 10")

    from app.application_queue import migrate, auto_enqueue, prepare_authorized
    migrate()
    queued = auto_enqueue()
    queue_result = prepare_authorized(limit)
    print(f"Queue intake: {queued}; prepared attempts: {queue_result['processed']}; failures: {queue_result['failed']}", flush=True)
    if queue_result['skipped']:
        print("Queue/model worker busy; no overlapping preparation started.", flush=True)
        if scheduled:
            raise SystemExit(75)
        return True
    if queue_result['processed'] >= limit:
        return queue_result['failed'] == 0
    limit -= queue_result['processed']
    # Wider discovery only; daily document-generation limits remain unchanged.
    candidates = select_resume_candidates(limit=50 if scheduled else 10)
    if scheduled and candidates:
        from app.resume_failure_guard import repeated_validation_failures
        deferred_jobs = repeated_validation_failures([item['job_id'] for item in candidates])
        for item in candidates:
            if item['job_id'] in deferred_jobs:
                print(f"Deferred job #{item['job_id']}: repeated resume-plan validation failure; review recorded history or retry manually.", flush=True)
        candidates = [item for item in candidates if item['job_id'] not in deferred_jobs]
    if scheduled:
        from app.automation_reliability import daily_selection
        from app.database import SessionLocal
        from app.models import Job
        allowed = {row['job_id'] for row in candidates}
        ids = daily_selection('resumes', lambda: [row['job_id'] for row in candidates[:limit]])
        with SessionLocal() as db:
            candidates = [{'job_id': job.id, 'company': job.company, 'title': job.title, 'score': job.match_score}
                          for id in ids if id in allowed and (job := db.get(Job, id)) is not None and not job.dismissed_at
                          and job.status in ('New', 'Interested')]

    prepared = 0
    failed = queue_result["failed"]
    attempted = 0
    deferred = 0

    for candidate in candidates:
        if attempted >= limit:
            break

        job_id = candidate["job_id"]

        if latest_completed_resume(job_id):
            print(f"Skipping job #{job_id}: resume already exists")
            continue

        print(
            f"Preparing job #{job_id}: "
            f"{candidate['company']} | {candidate['title']} "
            f"({candidate['score']:.0f}%)",
            flush=True,
        )

        attempted += 1
        if scheduled:
            resume_tasks._generate(job_id, reuse_existing=True)
        else:
            resume_tasks._generate(job_id)

        with resume_tasks._lock:
            result = resume_tasks._tasks.get(job_id, {}).copy()

        if result.get("status") == "completed":
            prepared += 1
            print(f"Completed resume for job #{job_id}", flush=True)
        elif result.get("status") == "skipped":
            print(f"Skipped dismissed or changed job #{job_id}", flush=True)
        elif scheduled and result.get('retryable'):
            deferred += 1
        else:
            failed += 1
            print(
                f"Failed job #{job_id}: "
                f"{result.get('error', 'Unknown error')}",
                flush=True,
            )

    print(
        f"Resume preparation finished: "
        f"{prepared} completed, {failed} failed."
    )
    print("No applications submitted.")

    if scheduled and deferred:
        raise SystemExit(75)
    return failed == 0


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, default=1)
    parser.add_argument("--scheduled", action="store_true")
    args = parser.parse_args()

    success = prepare_resumes(args.limit, scheduled=args.scheduled)
    try:
        from app.application_autonomy import launch
        if not launch():
            print("Local automation worker was not started; existing work is preserved.", flush=True)
    except Exception:
        print("Local automation worker unavailable; resume history preserved.",flush=True)
    if not success:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
