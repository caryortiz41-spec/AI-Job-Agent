import json
import sqlite3
from pathlib import Path
from app.location_eligibility import evaluate_location

ROOT = Path(__file__).resolve().parent.parent
RULES_PATH = ROOT / "data/application_rules.json"
DATABASE_PATH = ROOT / "data/jobs.db"


def load_rules():
    return json.loads(RULES_PATH.read_text(encoding="utf-8"))


def evaluate_job(
    job, rules, already_submitted=False,
    approval=None, exception_approvals=None, verified_match=False, standing_preliminary_consent=False
):
    exceptions = exception_approvals or {}

    status = (job["status"] or "").strip().lower()
    category = (job["category"] or "").strip()
    score = job["match_score"]

    if job.get('dismissed_at'):
        return "skip", "Opportunity was explicitly dismissed"
    if already_submitted or status in ("applied", "interviewing", "offer"):
        return "skip", "Already applied or further along"
    if status not in ('new','interested'):
        return "skip", "Job is not active for applications"

    if approval == "rejected":
        return "skip", "Application explicitly rejected"

    if score is None or score < rules["minimum_match_score"]:
        return "skip", "Match score below minimum"

    if category=='Needs Review' or category not in rules["approved_categories"]:
        return "skip", "Category not approved for automatic applications"

    location_outcome, location_reason = evaluate_location(
        job["location"]
    )

    if location_outcome == "skip":
        return "skip", location_reason

    salary_min = job["salary_min"]
    salary_max = job["salary_max"]
    minimum = rules["minimum_annual_salary"]

    if salary_max is not None and salary_max < minimum:
        return "skip", "Salary below minimum"

    # Only jobs passing objective filters enter a human-review queue.
    # A preliminary AI score is never considered verified on its own.
    if approval != "approved" and not standing_preliminary_consent:
        return "needs_approval", "Explicit application approval required"
    if not verified_match and not standing_preliminary_consent:
        return "needs_approval", "Verified match approval is not yet recorded"
    if not rules.get('automatic_submission_enabled',False):
        return "needs_approval", "Automatic employer submission is disabled"

    required = []

    if location_outcome == "needs_approval":
        required.append(("location", location_reason))

    if salary_min is None and salary_max is None:
        required.append(("salary", "Salary not listed"))
    elif salary_min is None:
        required.append(("salary", "Salary minimum not confirmed"))
    elif salary_min < minimum:
        required.append(("salary", "Salary range crosses minimum"))

    for exception_type, reason in required:
        if exceptions.get(exception_type) == "rejected":
            return "skip", (
                f"{exception_type.capitalize()} exception explicitly rejected"
            )

    for exception_type, reason in required:
        if exceptions.get(exception_type) != "approved":
            return "needs_approval", reason

    if standing_preliminary_consent and not verified_match:
        return "auto_apply", "User-authorized conservative preliminary match; credentials not independently verified"
    return "auto_apply", "Meets configured eligibility requirements"


def inspect_eligible_jobs():
    rules = load_rules()

    with sqlite3.connect(DATABASE_PATH) as db:
        db.row_factory = sqlite3.Row

        jobs = db.execute("SELECT id,title,company,description,location,url,status,category,match_score,salary_min,salary_max,dismissed_at FROM jobs").fetchall()

        submitted = {
            row[0]
            for row in db.execute("""
                SELECT DISTINCT job_id
                FROM application_history
                WHERE status IN ('submitted', 'processing', 'pending', 'uncertain')
            """)
        }

    with sqlite3.connect(DATABASE_PATH) as db:
        approvals = dict(db.execute("""
            SELECT job_id, decision
            FROM application_approvals
        """).fetchall())

    with sqlite3.connect(DATABASE_PATH) as db:
        exception_rows = db.execute("""
            SELECT job_id, exception_type, decision
            FROM application_exception_approvals
        """).fetchall()

    exceptions_by_job = {}

    for job_id, exception_type, decision in exception_rows:
        exceptions_by_job.setdefault(job_id, {})[
            exception_type
        ] = decision

    from app.explicit_match_verification import reviewed
    with sqlite3.connect(DATABASE_PATH) as db:
        try:
            reviews={}
            for job_id,source_sha256,decision in db.execute(
                "SELECT job_id,source_sha256,decision FROM auto_apply_match_reviews ORDER BY id"):
                reviews[job_id]={'source_sha256':source_sha256,'decision':decision}
        except sqlite3.OperationalError:
            reviews={}
    from app.standing_match_screen import screen as standing_screen
    from app.ai_matcher import RESUME_PATH
    try:profile=RESUME_PATH.read_text(encoding='utf-8')
    except OSError:profile=''
    results = []

    for job in jobs:
        prior_review=reviews.get(job['id'])
        bound=reviewed(dict(job),prior_review)
        # An explicitly rejected posting remains excluded even when standing
        # consent permits automatic screening of other opportunities.
        prior_rejected=bool(prior_review and prior_review.get('decision')=='rejected')
        automatic=False
        if (rules.get('automatic_submission_enabled') and not prior_rejected and profile and
            job['match_score'] is not None and job['match_score']>=rules['minimum_match_score'] and
            job['status'] in ('New','Interested') and not job['dismissed_at']):
            automatic=standing_screen(dict(job),profile,rules)['eligible_for_submission_checks']
        outcome, reason = evaluate_job(
            dict(job),
            rules,
            already_submitted=job["id"] in submitted,
            approval=('rejected' if prior_rejected or approvals.get(job['id'])=='rejected' else
                      'approved' if bound else approvals.get(job['id'])),
            exception_approvals=exceptions_by_job.get(
                job["id"], {}
            ),
            verified_match=bound,
            standing_preliminary_consent=automatic
        )

        results.append({
            "job_id": job["id"],
            "title": job["title"],
            "company": job["company"],
            "match_score": job["match_score"],
            "outcome": outcome,
            "reason": reason
        })

    return results
