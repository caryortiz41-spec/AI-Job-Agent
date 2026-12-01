import re
import sqlite3
from pathlib import Path

DB = Path(__file__).resolve().parent.parent / "data" / "jobs.db"

def classify(title, description):
    title = (title or "").lower()
    description = (description or "").lower()

    software_signals = [
        "microservices", "service mesh", "kubernetes",
        "distributed systems", "developer infrastructure",
        "software development experience",
        "software engineering teams",
        "internal developer platforms",
        "container orchestration"
    ]

    healthcare_signals = [
        "clinical systems", "healthcare it",
        "hospital information systems",
        "electronic medical records", "ehr", "emr",
        "laboratory information system", "pacs"
    ]

    # Enterprise Microsoft 365 roles are IT engineering, not pre-sales.
    # Architectural infrastructure roles need not contain "systems engineer".
    if re.search(r'\b(?:microsoft\s*365|m365|office\s*365)\b',title) and re.search(r'\b(?:solutions? engineer|engineer|administrator|architect)\b',title):
        return "Enterprise Applications"
    if re.search(r'\b(?:systems?|infrastructure|enterprise|network|data center)\s+architect(?:/engineer)?\b',title):
        return "Infrastructure & Systems"

    # Additional technology career paths
    groups = [
        ("Technology Sales & Solutions", [
            "sales engineer", "solutions engineer", "solution engineer",
            "solutions consultant", "solution consultant",
            "technical sales", "technology sales", "software sales",
            "hardware sales", "infrastructure sales", "cybersecurity sales",
            "technology account executive", "it account executive",
            "software account executive", "saas account executive",
            "technology account manager", "it account manager",
            "channel account manager", "technology business development"
        ]),
        ("Customer Success & Technical Account Management", [
            "technical account manager", "customer success manager",
            "client success manager", "client solutions manager",
            "customer success engineer"
        ]),
        ("Technology Procurement & Vendor Management", [
            "it procurement", "technology procurement", "vendor manager",
            "supplier relationship manager", "it asset manager",
            "technology asset manager", "software asset manager",
            "hardware asset manager"
        ]),
        ("IT Service Delivery", [
            "service delivery manager", "managed services manager",
            "technical operations manager", "it service manager",
            "service operations manager"
        ]),
        ("Enterprise Applications", [
            "enterprise applications manager", "business systems manager",
            "application support manager", "microsoft 365 administrator",
            "m365 administrator", "enterprise systems manager"
        ]),
        ("IT Training & Enablement", [
            "technical trainer", "it trainer", "technology trainer",
            "it training manager", "technology adoption specialist",
            "technical enablement specialist"
        ])
    ]

    for category, keywords in groups:
        if any(keyword in title for keyword in keywords):
            return category

    # Software-focused engineering management
    if re.search(r"engineering manager|manager.*software engineering", title):
        if sum(term in description for term in software_signals) >= 2:
            return "Software Engineering"

    if re.search(
        r"software engineer|backend engineer|frontend engineer"
        r"|full.stack developer|platform engineer",
        title
    ):
        return "Software Engineering"

    if any(term in title for term in
           ["healthcare it", "clinical systems", "health information"]):
        return "Healthcare IT"

    if any(term in title for term in [
        "it manager", "it director", "it operations",
        "infrastructure manager", "information technology manager",
        "service delivery manager", "network manager"
    ]):
        return "IT Management"

    if any(term in title for term in [
        "systems administrator", "system administrator",
        "systems engineer", "network engineer",
        "infrastructure engineer", "network administrator",
        "cloud administrator"
    ]):
        if sum(term in description for term in software_signals) >= 3:
            return "Software Engineering"
        return "Infrastructure & Systems"

    if any(term in title for term in [
        "it support", "technical support", "service desk",
        "help desk", "desktop support", "endpoint",
        "support engineer"
    ]):
        return "IT Support"

    if (any(term in title for term in [
        "technical program manager", "technical project manager",
        "it project manager"
    ]) or re.search(r"\binformation technology\s*\(it\)\s*project manager\b", title)):
        return "Technical Program Management"

    if sum(term in description for term in healthcare_signals) >= 2:
        return "Healthcare IT"

    return "Needs Review"


def main():
    with sqlite3.connect(DB) as db:
        columns = {
            row[1] for row in db.execute("PRAGMA table_info(jobs)")
        }
        if "category" not in columns:
            db.execute("ALTER TABLE jobs ADD COLUMN category TEXT")

        rows = db.execute(
            """
            SELECT id, title, description
            FROM jobs
            WHERE category IS NULL OR TRIM(category) = ''
            """
        ).fetchall()

        for job_id, title, description in rows:
            category = classify(title, description)
            db.execute(
                "UPDATE jobs SET category = ? WHERE id = ?",
                (category, job_id)
            )
            print(f"{category}: {title}")

        db.commit()

    print(f"\nClassified {len(rows)} saved jobs.")


if __name__ == "__main__":
    main()
