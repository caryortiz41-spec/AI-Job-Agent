from app.job_dismissal import matching_imported_job
"""Additional public job discovery for the AI Job Agent.

Searches Arbeitnow for relevant U.S.-eligible jobs.
Does not score jobs or submit applications.
"""

import time
import requests
from bs4 import BeautifulSoup
from sqlalchemy import select

from app.database import SessionLocal
from app.models import Job
from app.greenhouse_search import relevant_title, us_eligible

API_URL = "https://www.arbeitnow.com/api/job-board-api"
MAX_PAGES = 3


def clean_text(value):
    return BeautifulSoup(
        value or "", "html.parser"
    ).get_text(" ", strip=True)


def eligible_location(item):
    location = str(item.get("location") or "").strip()
    remote = item.get("remote") is True

    if us_eligible(location):
        return True

    normalized = location.lower()

    # Only accept worldwide remote listings when
    # U.S. applicants are not geographically excluded.
    if remote and normalized in (
        "worldwide",
        "anywhere",
        "global",
    ):
        return True

    return False


def import_expanded():
    scanned = 0
    added = 0
    page = 1

    with SessionLocal() as db:
        while page <= MAX_PAGES:
            try:
                response = requests.get(
                    API_URL,
                    params={"page": page},
                    timeout=35,
                    headers={
                        "User-Agent":
                        "PersonalJobSearchAgent/1.0"
                    },
                )
                response.raise_for_status()
                payload = response.json()
                listings = payload.get("data", [])

                if not isinstance(listings, list):
                    raise ValueError(
                        "Unexpected API response format"
                    )

            except (
                requests.RequestException,
                ValueError,
            ) as exc:
                print(
                    f"Arbeitnow page {page} failed: {exc}",
                    flush=True,
                )
                if page == 1:
                    raise RuntimeError(
                        "Arbeitnow import failed"
                    ) from exc
                break

            scanned += len(listings)

            for item in listings:
                title = str(item.get("title") or "")
                url = str(item.get("url") or "")
                company = str(
                    item.get("company_name") or "Unknown"
                )
                location = str(
                    item.get("location") or ""
                )

                if not title or not url:
                    continue

                if not url.startswith(
                    ("https://", "http://")
                ):
                    continue

                if not relevant_title(title):
                    continue

                if not eligible_location(item):
                    continue

                if db.scalar(
                    select(Job).where(Job.url == url)
                ):
                    continue

                description = clean_text(
                    item.get("description")
                )

                from types import SimpleNamespace
                if matching_imported_job(db,SimpleNamespace(title=title,company=company,location=location,url=url)):
                    continue

                db.add(
                    Job(
                        title=title,
                        company=company,
                        location=location,
                        salary_min=None,
                        salary_max=None,
                        url=url,
                        description=description,
                        source="Arbeitnow",
                        status="New",
                    )
                )
                added += 1

            db.commit()

            print(
                f"Arbeitnow page {page}: "
                f"{len(listings)} checked",
                flush=True,
            )

            if not listings:
                break

            page += 1
            if page <= MAX_PAGES:
                time.sleep(1)

    print(
        f"Arbeitnow complete: "
        f"{scanned} checked, {added} added",
        flush=True,
    )

    return scanned, added


if __name__ == "__main__":
    import_expanded()
