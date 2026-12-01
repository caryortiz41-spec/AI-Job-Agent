"""Fail-closed gate for independently reviewed classifications.

Review results must originate from a separate evidence-review
process. This module validates their structure and consistency,
but does not itself establish semantic correctness.
"""


def validate_reviewed_classifications(requirements):
    errors = []

    if not isinstance(requirements, list) or not requirements:
        return {
            "passed": False,
            "errors": ["No requirements supplied."],
        }

    for index, requirement in enumerate(requirements, start=1):
        prefix = f"Requirement {index}"

        if not isinstance(requirement, dict):
            errors.append(f"{prefix}: invalid record.")
            continue

        classification = requirement.get("classification")
        review = requirement.get("evidence_review")

        if not isinstance(review, dict):
            errors.append(f"{prefix}: independent review missing.")
            continue

        status = review.get("status")

        if status not in ("supported", "transferable", "unverified"):
            errors.append(f"{prefix}: invalid review status.")
            continue

        expected = {
            "direct": "supported",
            "transferable": "transferable",
            "not_documented": "unverified",
        }.get(classification)

        if expected is None:
            errors.append(f"{prefix}: invalid classification.")
        elif status != expected:
            errors.append(
                f"{prefix}: classification conflicts with review."
            )

    return {
        "passed": len(errors) == 0,
        "errors": errors,
        "requirements_checked": len(requirements),
    }
