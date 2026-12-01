"""Fail-closed checkpoint for requirement-based scoring.

A provisional score is diagnostic only and must never be
saved as a verified match score.
"""

from app.requirement_validator import validate_requirements
from app.independent_scoring import calculate_match_score
from app.career_evidence_validator import validate_career_evidence
from app.classification_gate import validate_reviewed_classifications


def evaluate_scoring_checkpoint(
    requirements, job_description, career_profile
):
    validation = validate_requirements(
        requirements,
        job_description,
    )

    if not validation["passed"]:
        return {
            "approved": False,
            "provisional_score": None,
            "reason": "Job requirement validation failed.",
            "errors": validation["errors"],
        }

    career_validation = validate_career_evidence(
        requirements,
        career_profile,
    )

    if not career_validation["passed"]:
        return {
            "approved": False,
            "provisional_score": None,
            "reason": "Career evidence validation failed.",
            "errors": career_validation["errors"],
        }

    review_validation = validate_reviewed_classifications(
        requirements
    )

    if not review_validation["passed"]:
        return {
            "approved": False,
            "provisional_score": None,
            "reason": "Classification review failed.",
            "errors": review_validation["errors"],
        }

    scoring_inputs = []

    for index, requirement in enumerate(requirements, start=1):
        classification = requirement.get("classification")

        if classification not in (
            "direct",
            "transferable",
            "not_documented",
        ):
            return {
                "approved": False,
                "provisional_score": None,
                "reason": "Evidence classification is missing or invalid.",
                "errors": [
                    f"Requirement {index}: unverified classification."
                ],
            }

        scoring_inputs.append({
            "category": requirement["category"],
            "classification": classification,
        })

    provisional_score = calculate_match_score(scoring_inputs)

    return {
        "approved": False,
        "provisional_score": provisional_score,
        "reason": (
            "Provisional calculation only. Career evidence "
            "and requirement completeness remain unverified."
        ),
        "errors": [],
    }
