"""Select qualified jobs for automatic resume preparation."""

import argparse

from sqlalchemy import select

from app.application_eligibility import evaluate_job, load_rules
from app.application_approvals import get_approval
from app.application_exception_approvals import get_exception_approvals
from app.database import SessionLocal
from app.models import Job
from app.resume_history import latest_completed_resume


def select_resume_candidates(limit=10):
    """Find qualifying jobs that do not already have a completed resume."""
    rules = load_rules()
    candidates = []

    with SessionLocal() as db:
        jobs = db.scalars(
            select(Job)
            .where(Job.match_score >= rules["minimum_match_score"], Job.dismissed_at.is_(None))
            .order_by(Job.match_score.desc(), Job.id.desc())
        ).all()

        for job in jobs:
            if not job.description or len(job.description.strip()) < 150:
                continue

            if latest_completed_resume(job.id):
                continue

            # Never prepare resumes for explicitly rejected jobs.
            approval = get_approval(job.id)
            exceptions = get_exception_approvals(job.id)

            if approval == "rejected":
                continue

            if "rejected" in exceptions.values():
                continue

            # Evaluate location, salary, category, and job status.
            outcome, reason = evaluate_job(
                {
                    "status": job.status,
                    "category": job.category,
                    "match_score": job.match_score,
                    "location": job.location,
                    "salary_min": job.salary_min,
                    "salary_max": job.salary_max,
                },
                rules,
                approval=approval,
                exception_approvals=exceptions,
            )

            if outcome == "skip":
                continue

            candidates.append({
                "job_id": job.id,
                "title": job.title,
                "company": job.company,
                "score": job.match_score,
                "eligibility": outcome,
                "reason": reason,
            })

            if len(candidates) >= limit:
                break

    return candidates


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, default=10)
    args = parser.parse_args()

    if not 1 <= args.limit <= 10:
        parser.error("Limit must be between 1 and 10")

    candidates = select_resume_candidates(args.limit)

    print(f"Resume candidates found: {len(candidates)}")

    for job in candidates:
        print(
            f"#{job['job_id']} | {job['score']:.0f}% | "
            f"{job['company']} | {job['title']} | "
            f"{job['eligibility']} | {job['reason']}"
        )

    print("Preview only. No resumes generated or applications submitted.")


if __name__ == "__main__":
    main()
