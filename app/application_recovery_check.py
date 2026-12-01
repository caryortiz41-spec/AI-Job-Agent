"""Read-only recovery triage for authorized application attempts.

Never submits, updates submission evidence, retries or resolves outcomes.
A process killed after AUTHORIZED/SUBMITTING may have reached the employer,
so stale in-flight state always needs human reconciliation.
"""
import json
from datetime import datetime, timezone
from pathlib import Path
from sqlalchemy import inspect, text
from app.database import engine

UNRESOLVED = frozenset(("AUTHORIZED", "SUBMITTING", "UNKNOWN_OUTCOME"))

def snapshot(target=engine):
    if not inspect(target).has_table("pilot_packages") or not inspect(target).has_table("pilot_events"):
        return {"verified": 0, "unknown": 0, "in_flight": 0, "needs_reconciliation": [], "total_packages": 0}
    with target.connect() as db:
        records = db.execute(text("""
            SELECT p.id, p.job_id, p.posting_key, p.created_at,
                   (SELECT e.state FROM pilot_events e WHERE e.package_id=p.id ORDER BY e.id DESC LIMIT 1) AS state,
                   (SELECT e.occurred_at FROM pilot_events e WHERE e.package_id=p.id ORDER BY e.id DESC LIMIT 1) AS last_event_at
              FROM pilot_packages p ORDER BY p.id
        """)).mappings().all()
    verified = sum(r["state"] == "SUBMITTED_VERIFIED" for r in records)
    unknown = sum(r["state"] == "UNKNOWN_OUTCOME" for r in records)
    in_flight = sum(r["state"] in ("AUTHORIZED", "SUBMITTING") for r in records)
    unresolved = [
        {"package_id": r["id"], "job_id": r["job_id"],
         "state": r["state"], "last_event_at": r["last_event_at"],
         "action": "Manually verify employer receipt; do not retry automatically"}
        for r in records if r["state"] in UNRESOLVED
    ]
    return {"verified": verified, "unknown": unknown, "in_flight": in_flight,
            "needs_reconciliation": unresolved, "total_packages": len(records)}

def main():
    report = snapshot()
    print("Application recovery check: verified", report["verified"],
          "unknown", report["unknown"], "in-flight", report["in_flight"],
          "manual reconciliation",len(report["needs_reconciliation"]),
          "no employer contact or automatic retry")
    for item in report["needs_reconciliation"]:
        print(f"  package #{item['package_id']} job #{item['job_id']}: {item['state']} — manual review required")
    # Nonzero exit makes scheduler report attention, not a false completed state.
    if report["needs_reconciliation"]:
        raise SystemExit(1)

if __name__ == "__main__":
    main()
