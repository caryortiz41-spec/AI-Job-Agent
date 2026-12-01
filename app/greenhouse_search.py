from app.automation_reliability import retry_get, transient, TEMPORARY, record_feed
from app.job_dismissal import matching_imported_job
import re
import time
import html
import requests
from bs4 import BeautifulSoup
from sqlalchemy import select

from app.database import SessionLocal
from app.models import Job
from app.job_search import extract_salary

# Verified example board identifiers.
# Add additional employers after confirming their tokens.
BOARDS = {
    "stripe": "Stripe",
    "greenhouse": "Greenhouse",
    "anthropic": "Anthropic",
    "wisetack": "Wisetack",
    "6sense": "6sense",
    "nadiacare": "Nadia Care",
    "industrialelectricmanufacturing": "Industrial Electric Manufacturing",
    "keepersecurity": "Keeper Security",
    "webflow": "Webflow",
    "upstack": "UPSTACK",
    "piaggiofastforward": "Piaggio Fast Forward",
    "coretelligent": "Coretelligent",
    "mrbeastyoutube": "MrBeast",
    "centurycommunitiesinc": "Century Communities",
    "discord": "Discord",
    # Official Greenhouse board APIs verified live on 2026-11-19.
    "elastic": "Elastic",
    "mongodb": "MongoDB",
    "asana": "Asana",
    "intercom": "Intercom",
    "okta": "Okta",
    "gitlab": "GitLab",
    # Official Greenhouse board API returned live postings on 2026-12-01.
    "kairospower": "Kairos Power",
}

ROLE_TERMS = (
    "it support", "it manager", "it director",
    "it operations", "it infrastructure",
    "it service", "it systems", "information technology",
    "information systems", "systems administrator",
    "system administrator", "systems engineer",
    "network engineer", "network administrator",
    "network manager", "network infrastructure",
    "service desk", "help desk", "desktop support",
    "technical support", "support engineer",
    "support operations", "technical program manager",
    "technical project manager", "infrastructure manager",
    "infrastructure engineer", "endpoint management",
    "workplace technology", "corporate technology",
    "healthcare it", "technology operations",
)

US_STATES = (
    "AL AK AZ AR CA CO CT DE FL GA HI ID IL IN IA KS "
    "KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM "
    "NY NC ND OH OK OR PA RI SC SD TN TX UT VT VA "
    "WA WV WI WY DC"
).split()


def relevant_title(title):
    title = title.lower()

    # Word boundaries prevent accidental substring matches.
    # For example, "Credit Operations" must not match "IT Operations".
    patterns = [
        r"\bit\b",
        r"\binformation technology\b",
        r"\binformation systems\b",
        r"\bsystems? administrators?\b",
        r"\bsystems? engineers?\b",
        r"\bnetwork engineers?\b",
        r"\bnetwork administrators?\b",
        r"\bnetwork managers?\b",
        r"\bnetwork infrastructure\b",
        r"\bservice desk\b",
        r"\bhelp desk\b",
        r"\bdesktop support\b",
        r"\btechnical support\b",
        r"\bsupport engineers?\b",
        r"\bsupport operations\b",
        r"\btechnical program managers?\b",
        r"\btechnical project managers?\b",
        r"\binfrastructure\b",
        r"\bendpoint management\b",
        r"\bworkplace technology\b",
        r"\bcorporate technology\b",
        r"\bhealthcare technology\b",
        r"\bsales engineers?\b",
        r"\bsolutions? engineers?\b",
        r"\bsolutions? consultants?\b",
        r"\btechnical sales\b",
        r"\btechnology sales\b",
        r"\bsoftware sales\b",
        r"\bhardware sales\b",
        r"\bcybersecurity sales\b",
        r"\b(?:technology|software|saas|it) account executives?\b",
        r"\b(?:technology|it) account managers?\b",
        r"\bchannel account managers?\b",
        r"\btechnical account managers?\b",
        r"\bcustomer success managers?\b",
        r"\bclient success managers?\b",
        r"\bclient solutions managers?\b",
        r"\bit procurement\b",
        r"\btechnology procurement\b",
        r"\bvendor managers?\b",
        r"\bit asset managers?\b",
        r"\btechnology asset managers?\b",
        r"\bservice delivery managers?\b",
        r"\bmanaged services managers?\b",
        r"\btechnical operations managers?\b",
        r"\benterprise applications managers?\b",
        r"\bbusiness systems managers?\b",
        r"\bapplication support managers?\b",
        r"\btechnical trainers?\b",
        r"\bit training managers?\b",
        r"\btechnology adoption specialists?\b",
    ]

    return any(re.search(pattern, title) for pattern in patterns)


def relevant_board_title(board, title):
    """Tightly scoped Discord security-infrastructure positions beyond generic IT titles."""
    if relevant_title(title):
        return True
    return board == 'discord' and bool(re.search(
        r'\b(?:platform security|security operations|security engineer|enterprise platform)\b',
        title, re.I,
    ))


def board_us_eligible(board, location):
    """Discord publishes explicit West Coast / named-U.S.-state remote eligibility."""
    if us_eligible(location):
        return True
    if board == 'discord':
        return bool(re.fullmatch(
            r'Remote \(US\)|Remote \(West Coast\)|Remote \(California, Washington, and Oregon Only\)',
            location.strip(), re.I,
        ))
    return False


def us_eligible(location):
    location = location.strip()

    if not location:
        return False

    # Explicit U.S. indicators, including remote variants.
    if re.search(
        r"\bunited states\b|\bUSA\b|\bU\.S\.\b"
        r"|\bUS[- ]Remote\b|\bRemote\s*[-–—]\s*US\b|\bRemote\s*\(US\)"
        r"|\bRemote in the US\b",
        location,
        re.I,
    ):
        return True

    # Locations specifying two-letter U.S. state codes.
    for state in US_STATES:
        if re.search(rf",\s*{state}\b", location, re.I):
            return True

    # Common standalone U.S. metro names seen in postings.
    cities = [
        "New York", "Chicago", "Atlanta", "Dallas",
        "Austin", "Houston", "San Antonio", "Phoenix",
        "Tampa", "Orlando", "Miami", "Denver",
        "Las Vegas", "Nashville", "St. Louis",
        "Raleigh", "Charlotte", "Boston",
        "Seattle", "San Francisco", "San Diego",
        "Los Angeles", "Minneapolis", "Philadelphia",
        "Columbus", "Pittsburgh", "Indianapolis",
        "Detroit", "Salt Lake City", "Portland",
        "Washington DC", "Washington, D.C.",
    ]

    return any(
        re.search(rf"(?<!\w){re.escape(city)}(?!\w)", location, re.I)
        for city in cities
    )


def clean_description(content):
    decoded = html.unescape(content or "")
    soup = BeautifulSoup(decoded, "html.parser")
    return soup.get_text(" ", strip=True)

def import_greenhouse():
    total_checked = 0
    added = 0
    successful_boards = 0
    temporary_failure = False

    with SessionLocal() as db:
        for board, employer in BOARDS.items():
            url = (
                "https://boards-api.greenhouse.io/v1/boards/"
                f"{board}/jobs"
            )

            try:
                response = retry_get(
                    url,
                    params={"content": "true"},
                    timeout=35,
                    headers={"User-Agent": "PersonalJobSearchAgent/0.1"},
                )
                response.raise_for_status()
                payload = response.json()
                if not isinstance(payload, dict) or not isinstance(payload.get("jobs"), list):
                    raise ValueError("Greenhouse response missing jobs array")
                listings = payload["jobs"]
                if any(not isinstance(item, dict) for item in listings):
                    raise ValueError("Greenhouse response contains invalid job items")
            except (requests.RequestException, ValueError, TypeError) as exc:
                record_feed('Greenhouse/' + board, exc)
                temporary_failure = temporary_failure or transient(exc)
                print(f"{employer}: request failed ({type(exc).__name__})")
                continue

            record_feed('Greenhouse/' + board)
            successful_boards += 1
            total_checked += len(listings)
            board_added = 0

            for item in listings:
                title = item.get("title") or ""
                location = (
                    (item.get("location") or {}).get("name") or ""
                )
                job_url = item.get("absolute_url")

                if not job_url or not relevant_board_title(board, title):
                    continue

                if not board_us_eligible(board, location):
                    continue

                description = clean_description(
                    item.get("content") or ""
                )

                # Extract only explicit USD salary ranges.
                # Reject hourly, monthly, and ambiguous pay periods.
                salary_min, salary_max = None, None

                salary_pattern = '(?i)\\b(?:salary|compensation|pay range|base pay)\\b[^$]{0,100}\\$\\s*([\\d,]+(?:\\.\\d+)?)\\s*([kK]?)\\s*(?:-|–|—|to)\\s*\\$?\\s*([\\d,]+(?:\\.\\d+)?)\\s*([kK]?)'

                salary_match = re.search(salary_pattern, description)

                if salary_match:
                    context = description[
                        salary_match.start():
                        min(len(description), salary_match.end() + 35)
                    ]

                    excluded_period = re.search(
                        r"(?i)\\b(?:hourly|monthly|per hour|per month"
                        r"|/hour|/hr|/month|/mo)\\b",
                        context,
                    )

                    annual_period = re.search(
                        r"(?i)\b(?:annually|annual|yearly|per year"
                        r"|per annum|a year)\b|/(?:year|yr)\b",
                        context,
                    )

                    annual_before_salary = re.search(
                        r"(?i)\b(?:annual|yearly)\s+"
                        r"(?:base\s+)?(?:salary|compensation|pay)\b",
                        description[
                            max(0, salary_match.start() - 35):
                            salary_match.start() + 20
                        ],
                    )

                    if (
                        not excluded_period
                        and (annual_period or annual_before_salary)
                    ):
                        first, first_suffix, second, second_suffix = (
                            salary_match.groups()
                        )

                        first_value = float(first.replace(",", ""))
                        second_value = float(second.replace(",", ""))

                        if first_suffix:
                            first_value *= 1000
                        if second_suffix:
                            second_value *= 1000

                        if (
                            10000 <= first_value <= second_value
                            <= 1000000
                        ):
                            salary_min = int(first_value)
                            salary_max = int(second_value)

                existing = db.scalar(
                    select(Job).where(Job.url == job_url)
                )
                if existing:
                    continue

                from types import SimpleNamespace
                if matching_imported_job(db,SimpleNamespace(title=title,company=employer,location=location,url=job_url)):
                    continue

                db.add(Job(
                    title=title,
                    company=employer,
                    location=location,
                    salary_min=salary_min,
                    salary_max=salary_max,
                    url=job_url,
                    description=description,
                    source="Greenhouse",
                    status="New",
                ))

                added += 1
                board_added += 1

            db.commit()
            print(
                f"{employer}: {len(listings)} listings checked; "
                f"{board_added} new IT jobs"
            )
            time.sleep(1)

    if not successful_boards:
        print("FAILED: no Greenhouse boards could be retrieved.")
        raise SystemExit(TEMPORARY if temporary_failure else 1)

    print(f"Total listings checked: {total_checked}")
    print(f"Total new jobs imported: {added}")
    print("Greenhouse import completed.")

if __name__ == "__main__":
    import_greenhouse()
