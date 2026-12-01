from app.automation_reliability import retry_get, transient, TEMPORARY, record_feed
from app.job_dismissal import matching_imported_job
"""Public Lever and Ashby employer-board search."""

import argparse
import re
import time
import requests
from bs4 import BeautifulSoup
from sqlalchemy import select

from app.database import SessionLocal
from app.models import Job
from app.greenhouse_search import (
    relevant_title,
    us_eligible,
)
from app.application_eligibility import load_rules
from app.salary_extraction import extract_annual_usd_range

# Candidate board identifiers, NOT assumed valid.
# Each is verified against its public API.
BOARDS = {
    "Lever": [
        "netflix", "figma", "palantir",
        "cloudflare", "discord", "notion",
        "rippling", "scaleai",
    ],
    "Ashby": [
        "linear", "ramp", "deel",
        "retool", "ashby", "clerk",
        "mercury", "openai",
        # Official Ashby board APIs verified live on 2026-12-01.
        "1mind", "specright",
    ],
}

TIMEOUT = 15


def clean(value):
    return BeautifulSoup(
        str(value or ""), "html.parser"
    ).get_text(" ", strip=True)


def board_url(provider, board):
    if provider == "Lever":
        return (
            "https://api.lever.co/v0/postings/"
            + board
        )
    return (
        "https://api.ashbyhq.com/posting-api/"
        "job-board/" + board
    )


def fetch(provider, board):
    url = board_url(provider, board)

    params = (
        {"mode": "json"}
        if provider == "Lever"
        else None
    )

    response = retry_get(
        url,
        params=params,
        timeout=TIMEOUT,
        headers={
            "User-Agent": "PersonalJobSearchAgent/1.0"
        },
    )
    response.raise_for_status()
    payload = response.json()

    if provider == "Lever":
        if not isinstance(payload, list):
            raise ValueError("Unexpected Lever response")
        return payload

    if not isinstance(payload, dict):
        raise ValueError("Unexpected Ashby response")

    listings = payload.get("jobs")
    if not isinstance(listings, list):
        raise ValueError("Missing Ashby jobs array")

    return listings


def normalize(provider, board, item):
    if provider == "Lever":
        categories = item.get("categories") or {}

        location = str(
            categories.get("location") or ""
        )

        locations = categories.get("allLocations")
        if isinstance(locations, list):
            location = " | ".join(
                str(x) for x in locations if x
            ) or location

        return {
            "title": str(item.get("text") or ""),
            "company": board,
            "location": location,
            "url": str(
                item.get("hostedUrl") or ""
            ),
            "description": clean(
                item.get("descriptionPlain")
                or item.get("description")
            ),
            "remote": (
                "remote" in location.lower()
            ),
        }

    location = item.get("location") or ""
    if isinstance(location, dict):
        location = location.get("name") or ""

    secondary = item.get("secondaryLocations")
    if isinstance(secondary, list):
        extra = []
        for entry in secondary:
            if isinstance(entry, dict):
                extra.append(
                    str(entry.get("location") or "")
                )
            elif isinstance(entry, str):
                extra.append(entry)
        location = " | ".join(
            [str(location)] + [
                x for x in extra if x
            ]
        )

    return {
        "title": str(item.get("title") or ""),
        "company": board,
        "location": str(location),
        "url": str(
            item.get("jobUrl")
            or item.get("applyUrl")
            or ""
        ),
        "description": clean(
            item.get("descriptionPlain")
            or item.get("descriptionHtml")
            or item.get("description")
        ),
        "remote": (
            item.get("isRemote") is True
        ),
    }


def eligible(job):
    location = job["location"].strip()

    if us_eligible(location):
        return True

    # Allow explicitly worldwide remote work.
    # Do not infer U.S. eligibility from
    # "remote" alone.
    worldwide = re.search(
        r"\b(worldwide|anywhere|global)\b",
        location,
        re.I,
    )

    excluded = re.search(
        r"\b(excluding|except|outside)\s+"
        r"(?:the\s+)?(?:US|USA|United States)\b",
        location,
        re.I,
    )

    return bool(
        job["remote"]
        and worldwide
        and not excluded
    )


def discover():
    verified = []
    temporary_failure = False
    for provider, boards in BOARDS.items():
        for board in boards:
            try:
                listings = fetch(provider, board)
                record_feed(provider + '/' + board)
                verified.append(
                    (provider, board, listings)
                )
                print(
                    f"VERIFIED {provider}/{board}: "
                    f"{len(listings)} listings",
                    flush=True,
                )
            except (
                requests.RequestException,
                ValueError,
            ) as exc:
                record_feed(provider + '/' + board, exc)
                temporary_failure = temporary_failure or transient(exc)
                print(
                    f"SKIPPED {provider}/{board}: "
                    f"{str(exc)[:100]}",
                    flush=True,
                )
            time.sleep(0.2)

    if not verified and temporary_failure:
        raise SystemExit(TEMPORARY)
    return verified


def run(probe=False):
    verified = discover()
    scanned = 0
    eligible_count = 0
    added = 0

    if not verified:
        print("No verified boards available.")
        raise SystemExit(1)

    if probe:
        for provider, board, listings in verified:
            scanned += len(listings)
            for item in listings:
                job = normalize(
                    provider, board, item
                )
                if (
                    relevant_title(job["title"])
                    and eligible(job)
                ):
                    eligible_count += 1

        print(
            f"PROBE: {scanned} listings; "
            f"{eligible_count} relevant U.S. jobs; "
            f"{len(verified)} verified boards."
        )
        return scanned, eligible_count, 0

    minimum = load_rules()[
        "minimum_annual_salary"
    ]

    # No invented salary estimates. Listings
    # without verified salary information remain
    # eligible for later manual review.
    with SessionLocal() as db:
        for provider, board, listings in verified:
            for item in listings:
                scanned += 1
                job = normalize(
                    provider, board, item
                )

                if not relevant_title(
                    job["title"]
                ):
                    continue

                if not eligible(job):
                    continue

                if not job["url"].startswith(
                    ("https://", "http://")
                ):
                    continue

                eligible_count += 1

                existing = db.scalar(
                    select(Job).where(
                        Job.url == job["url"]
                    )
                )

                salary_min, salary_max = extract_annual_usd_range(job["description"])

                if existing:
                    if (
                        existing.salary_min is None
                        and existing.salary_max is None
                        and salary_min is not None
                        and salary_max is not None
                    ):
                        existing.salary_min = salary_min
                        existing.salary_max = salary_max
                    continue

                # Salary unknown: do not fabricate
                # or assume it meets the minimum.
                from types import SimpleNamespace
                if matching_imported_job(db,SimpleNamespace(**job)):
                    continue

                db.add(Job(
                    title=job["title"],
                    company=job["company"],
                    location=job["location"],
                    url=job["url"],
                    description=job["description"],
                    salary_min=salary_min,
                    salary_max=salary_max,
                    source=provider,
                    status="New",
                ))
                added += 1

            db.commit()

    print(
        f"COMPLETE: {scanned} scanned; "
        f"{eligible_count} relevant U.S. jobs; "
        f"{added} new records; "
        f"minimum salary rule retained: "
        f"${minimum:,}."
    )
    return scanned, eligible_count, added


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--probe", action="store_true"
    )
    args = parser.parse_args()
    run(probe=args.probe)
