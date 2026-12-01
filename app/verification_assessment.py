"""Local diagnostic assessment; never authorizes or persists a match score.

Quotation and review-structure checks cannot attest semantic correctness or
completeness. No input field is accepted as independent attestation.
"""

import math
import re

from app.career_evidence_validator import validate_career_evidence
from app.classification_gate import validate_reviewed_classifications
from app.requirement_validator import validate_requirements
from app.scoring_checkpoint import evaluate_scoring_checkpoint


def assess_verification(requirements, job_description, career_profile):
    """Return BLOCKED for detected problems, otherwise require manual review.

    A checkpoint score, when available, is provisional even when checks pass.
    Compound detection is deliberately conservative and is not a semantic audit.
    """
    blockers = [
        "No independently attested semantic review.",
        "No independently attested completeness.",
    ]
    result = {
        "status": "BLOCKED",
        "approved": False,
        "provisional_score": None,
        "blockers": blockers,
    }
    try:
        checks = (
            validate_requirements(requirements, job_description),
            validate_career_evidence(requirements, career_profile),
            validate_reviewed_classifications(requirements),
        )
        failed = False
        for check in checks:
            if not isinstance(check, dict) or type(check.get("passed")) is not bool:
                raise ValueError("Malformed validator result")
            errors = check.get("errors")
            if not isinstance(errors, list) or any(
                not isinstance(error, str) for error in errors
            ):
                raise ValueError("Malformed validator errors")
            if not check["passed"] or errors:
                failed = True
                blockers.extend(errors or ["Validation failed."])

        if isinstance(requirements, list):
            for index, item in enumerate(requirements, 1):
                if not isinstance(item, dict):
                    continue
                if item.get("classification") == "not_documented":
                    failed = True
                    blockers.append(f"Requirement {index}: missing career evidence.")
                for field in ("description", "job_evidence"):
                    value = item.get(field)
                    if isinstance(value, str) and re.search(
                        r"\b(?:and|or)\b|[&;/]|\band/or\b", value, re.IGNORECASE
                    ):
                        failed = True
                        blockers.append(
                            f"Requirement {index}: ambiguous compound requirement "
                            "needs decomposition and manual review."
                        )
                        break

        checkpoint = evaluate_scoring_checkpoint(
            requirements, job_description, career_profile
        )
        if not isinstance(checkpoint, dict):
            raise ValueError("Malformed checkpoint result")
        score = checkpoint.get("provisional_score")
        if score is not None and (
            type(score) not in (int, float)
            or not math.isfinite(score)
            or not 0 <= score <= 100
        ):
            raise ValueError("Malformed provisional score")
        errors = checkpoint.get("errors")
        if not isinstance(errors, list) or any(
            not isinstance(error, str) for error in errors
        ):
            raise ValueError("Malformed checkpoint errors")
        blockers.extend(error for error in errors if error not in blockers)
        if errors or score is None:
            failed = True
            blockers.append("Checkpoint did not provide a usable provisional calculation.")
        result["provisional_score"] = score
        if not failed:
            result["status"] = "MANUAL_REVIEW_REQUIRED"
    except Exception:
        # Existing validators assume some field types (e.g. hashable IDs).
        # Unexpected input or dependency failure must not escape as success.
        result["provisional_score"] = None
        blockers.append("Malformed input or diagnostic check failure; assessment blocked.")
    return result
