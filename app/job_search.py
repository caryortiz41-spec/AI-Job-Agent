from app.automation_reliability import retry_get, transient, TEMPORARY, record_feed
from app.job_dismissal import matching_imported_job
import re
import requests
from sqlalchemy import select

from app.database import SessionLocal
from app.models import Job
from bs4 import BeautifulSoup
from app.application_eligibility import load_rules

API_URL = "https://remotive.com/api/remote-jobs"

TARGET_TERMS = (
    'information technology',
    'it manager',
    'it director',
    'it support',
    'it operations',
    'it infrastructure',
    'it service',
    'systems administrator',
    'system administrator',
    'systems engineer',
    'network engineer',
    'network administrator',
    'network manager',
    'technical support',
    'service desk',
    'help desk',
    'desktop support',
    'technical program manager',
    'technical project manager',
    'healthcare it',
    'information systems',
    'cloud infrastructure',
    'infrastructure manager',
    'infrastructure engineer',
    'endpoint manager',
    'sales engineer',
    'solutions engineer',
    'solution engineer',
    'solutions consultant',
    'solution consultant',
    'technical sales',
    'technology sales',
    'software sales',
    'hardware sales',
    'cybersecurity sales',
    'technology account executive',
    'it account executive',
    'software account executive',
    'saas account executive',
    'technology account manager',
    'it account manager',
    'channel account manager',
    'technical account manager',
    'customer success manager',
    'client success manager',
    'client solutions manager',
    'it procurement',
    'technology procurement',
    'vendor manager',
    'it asset manager',
    'technology asset manager',
    'service delivery manager',
    'managed services manager',
    'technical operations manager',
    'enterprise applications manager',
    'business systems manager',
    'application support manager',
    'technical trainer',
    'it training manager',
    'technology adoption specialist',
)

def extract_salary(salary):
    if not salary:
        return None, None

    # Only parse explicit USD amounts. Other formats stay unknown.
    if not ("$" in salary or "USD" in salary.upper()):
        return None, None

    amounts = re.findall(
        r"\$\s*([\d,]+(?:\.\d+)?)\s*([kK]?)",
        salary
    )

    if not amounts:
        return None, None

    values = []
    for amount, suffix in amounts:
        value = float(amount.replace(",", ""))
        if suffix:
            value *= 1000
        values.append(int(value))

    if any(value < 10000 for value in values):
        return None, None

    return min(values), max(values)

def import_jobs():
    minimum_salary = load_rules()["minimum_annual_salary"]
    try:
        response = retry_get(API_URL, params={"limit": 1000}, timeout=35)
        listings = response.json().get("jobs", [])
    except (requests.RequestException, ValueError) as exc:
        record_feed('Remotive', exc)
        raise
    record_feed('Remotive')

    added = 0
    with SessionLocal() as db:
        for item in listings:
            title = (item.get("title") or "").strip()
            title_lower = title.lower()
            url = item.get("url")
            location = item.get("candidate_required_location") or "Not specified"
            location_lower = location.lower()

            if not url or not any(term in title_lower for term in TARGET_TERMS):
                continue

            # Avoid listings explicitly restricted to other countries.
            allowed = (
                "worldwide" in location_lower
                or "anywhere" in location_lower
                or "united states" in location_lower
                or "usa" in location_lower
                or "us only" in location_lower
                or location_lower in ("us", "remote", "not specified")
            )
            if not allowed:
                continue

            salary_min, salary_max = extract_salary(
                item.get("salary")
            )

            # Exclude only when the stated maximum is below $65K.
            # Unknown salaries remain eligible for approval review.
            if salary_max is not None and salary_max < minimum_salary:
                continue

            existing = db.scalar(
                select(Job).where(Job.url == url)
            )
            if existing:
                continue

            from types import SimpleNamespace
            if matching_imported_job(db,SimpleNamespace(title=title,company=item.get('company_name'),location='Remote — '+location,url=url)):
                continue

            db.add(Job(
                title=title,
                company=item.get("company_name"),
                location="Remote — " + location,
                salary_min=salary_min,
                salary_max=salary_max,
                url=url,
                description=BeautifulSoup(item.get("description") or "", "html.parser").get_text(" ", strip=True),
                source="Remotive",
                status="New"
            ))
            added += 1

        db.commit()

    return len(listings), added

if __name__ == "__main__":
    try:
        scanned, added = import_jobs()
        print(f"Remotive listings checked: {scanned}")
        print(f"Relevant new jobs imported: {added}")
        print("Import completed.")
    except requests.RequestException as exc:
        print(f"Could not retrieve listings: {exc}")
        raise SystemExit(TEMPORARY if transient(exc) else 1)
