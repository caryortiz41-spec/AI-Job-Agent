"""Explicit recovery for an individual failed, non-submission search importer.

Never retries employer submissions. Preserves the original failure as historical
evidence and marks the stage complete only after a verified successful rerun.
"""
import json
from datetime import datetime, timezone
from pathlib import Path

from app.automation_reliability import Workflow, scheduled_lock, timestamp

# Restricted to discovery importers: never application submission, matching,
# writing resumes, delivery or stages with other external side effects.
RECOVERABLE = {
    "app.lifepoint_direct_search": "Lifepoint Nashville verified IT postings",
}

def recover(stage, *, runner, workflow_factory=Workflow):
    if stage not in RECOVERABLE:
        raise ValueError("Only explicitly allowlisted job discovery stages may be recovered")
    with scheduled_lock() as acquired:
        if not acquired:
            raise RuntimeError("Another scheduled job workflow is active")
        workflow = workflow_factory("search")
        prior = workflow.state["stages"].get(stage)
        if not prior or prior.get("status") != "attention":
            raise ValueError("Stage has no current-day attention record to recover")
        if workflow.state.get("status") not in ("attention", "retryable"):
            raise ValueError("Workflow is not awaiting recovery")
        code = runner(RECOVERABLE[stage], stage, [])
        if code != 0:
            # Keep the original status and evidence; never claim recovery.
            return {"recovered": False, "exit_code": code}
        original = dict(prior)
        workflow.state["stages"][stage] = {
            "status": "completed", "finished_at": timestamp(),
            "recovered_at": timestamp(),
            "original_failure": original,
            "recovery_method": "explicit verified discovery-only rerun",
        }
        # Preserve all other stage outcomes and do not increment the scheduled
        # daily work count. This is not a full workflow re-execution.
        statuses = {s["status"] for s in workflow.state["stages"].values()}
        workflow.state["status"] = (
            "attention" if "attention" in statuses else
            "retryable" if statuses & {"running", "retryable"} else "completed"
        )
        workflow.state["updated_at"] = timestamp()
        workflow.save()
        return {"recovered": True, "exit_code": 0,
                "workflow_status": workflow.state["status"]}

def main():
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=sorted(RECOVERABLE))
    args = parser.parse_args()
    from daily_job_agent import run_task
    result = recover(args.stage, runner=run_task)
    print(json.dumps(result, sort_keys=True))
    if not result["recovered"]:
        raise SystemExit(result["exit_code"] or 1)

if __name__ == "__main__":
    main()
