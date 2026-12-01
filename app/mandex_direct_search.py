"""Read-only importer for verified MANDEX Deltek job postings."""
import re
from types import SimpleNamespace
from urllib.parse import urlsplit, urljoin
import requests
from bs4 import BeautifulSoup
from sqlalchemy import select
from app.database import SessionLocal
from app.models import Job
from app.job_dismissal import matching_imported_job
from app.greenhouse_search import relevant_title
from app.salary_extraction import extract_annual_usd_range

HOST = "mandex.hua.hrsmart.com"
BASE = "https://" + HOST
INDEX = BASE + "/hr/ats/JobSearch/viewAll"
DETAIL = re.compile(r"/hr/ats/Posting/view/(\d+)")
HEADERS = {"User-Agent": "PersonalJobSearchAgent/1.0"}
MAX_CARDS = 100


def verified_html(url, get=requests.get):
    parts = urlsplit(url)
    if parts.scheme != "https" or parts.hostname != HOST or parts.port not in (None, 443) or parts.username or parts.password:
        raise ValueError("MANDEX host mismatch")
    response = get(url, timeout=20, headers=HEADERS)
    response.raise_for_status()
    final = urlsplit(response.url)
    if final.scheme != "https" or final.hostname != HOST or final.path != parts.path:
        raise ValueError("MANDEX unexpected redirect")
    return response.text


def listing_cards(html):
    soup = BeautifulSoup(html, "html.parser")
    table = soup.select_one("table#jobSearchResultsGrid_table")
    if table is None:
        raise ValueError("MANDEX job listing table missing")
    cards = []
    seen = set()
    for row in table.select("tr"):
        cells = row.find_all("td", recursive=False)
        if len(cells) < 5:
            continue
        req = cells[0].get_text(" ", strip=True)
        anchor = cells[1].select_one("a[href]")
        if not anchor or not req.isdigit():
            continue
        path = urlsplit(anchor["href"])
        match = DETAIL.fullmatch(path.path)
        if path.scheme or path.netloc or path.query or not match or match.group(1) != req:
            continue
        title = anchor.get_text(" ", strip=True)
        loc = cells[2].get_text(" ", strip=True)
        if not (relevant_title(title) or re.search(r"\b(?:WLAN|wireless LAN|wireless network)\b", title, re.I)) or not re.search(r"\b(?:US|USA|United States)\b", loc, re.I):
            continue
        if req in seen:
            continue
        seen.add(req)
        cards.append({"req": req, "title": title, "location": loc, "company": "MANDEX",
                      "url": BASE + path.path})
        if len(cards) >= MAX_CARDS:
            break
    return cards


def detail_body(card, get=requests.get):
    parts = urlsplit(card["url"])
    match = DETAIL.fullmatch(parts.path)
    if not match or match.group(1) != card["req"]:
        raise ValueError("MANDEX invalid job detail URL")
    soup = BeautifulSoup(verified_html(card["url"], get), "html.parser")
    heading = soup.select_one("h2")
    desc = soup.select_one("#job_details_ats_requisition_description")
    if heading is None or desc is None:
        raise ValueError("MANDEX detail missing title or description")
    heading_text = heading.get_text(" ", strip=True)
    if not heading_text.startswith(card["title"] + " - (" + card["req"] + ")"):
        raise ValueError("MANDEX detail title mismatch")
    body = desc.get_text(" ", strip=True)
    if len(body) < 250:
        raise ValueError("MANDEX job description too short")
    return body[:18000]


def import_jobs(*, get=requests.get, session_factory=SessionLocal):
    cards = listing_cards(verified_html(INDEX, get))
    added = skipped = 0
    with session_factory() as db:
        for card in cards:
            if db.scalar(select(Job.id).where(Job.url == card["url"])) is not None or matching_imported_job(db, SimpleNamespace(**card)):
                skipped += 1
                continue
            try:
                description = detail_body(card, get)
            except (requests.RequestException, ValueError) as exc:
                print("MANDEX detail not verified:", type(exc).__name__, flush=True)
                skipped += 1
                continue
            low, high = extract_annual_usd_range(description)
            db.add(Job(title=card["title"], company=card["company"], location=card["location"],
                       url=card["url"], description=description, source="MANDEX official careers",
                       salary_min=low, salary_max=high, status="New"))
            added += 1
        db.commit()
    print(f"MANDEX verified relevant US jobs: {len(cards)}; added {added}; skipped {skipped}; no applications.", flush=True)
    return len(cards), added


if __name__ == "__main__":
    try:
        import_jobs()
    except requests.RequestException as exc:
        print("MANDEX temporary connection error:", type(exc).__name__, flush=True)
        raise SystemExit(75)
    except ValueError as exc:
        print("MANDEX structure needs review:", str(exc)[:160], flush=True)
        raise SystemExit(1)
