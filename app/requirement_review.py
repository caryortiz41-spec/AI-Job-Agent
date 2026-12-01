"""Review job requirements against career-profile evidence.

This module uses the existing evidence reviewer. Its output is
provisional and must not be treated as verified hiring suitability.
"""

from app.evidence_reviewer import review_claim
from app.career_evidence_validator import validate_career_evidence


def review_job_requirements(requirements, career_profile):
    if not isinstance(requirements, list) or not requirements:
        raise ValueError("No job requirements supplied.")

    if not isinstance(career_profile, str) or not career_profile.strip():
        raise ValueError("Career profile is missing.")

    reviewed = []

    for index, requirement in enumerate(requirements, start=1):
        if not isinstance(requirement, dict):
            raise ValueError(f"Requirement {index}: invalid record.")

        record = dict(requirement)
        evidence = record.get("career_evidence")
        description = record.get("description")

        if not isinstance(description, str) or not description.strip():
            raise ValueError(
                f"Requirement {index}: description is missing."
            )

        if evidence is None or evidence == "":
            record["classification"] = "not_documented"
            record["career_evidence"] = None
            record["evidence_review"] = {
                "status": "unverified",
                "reason": "No career-profile evidence supplied.",
            }
        else:
            if (
                not isinstance(evidence, str)
                or len(evidence.strip()) < 10
                or evidence not in career_profile
            ):
                raise ValueError(
                    f"Requirement {index}: invalid career evidence."
                )

            review = review_claim(description, evidence)

            if not isinstance(review, dict):
                raise ValueError(
                    f"Requirement {index}: invalid reviewer response."
                )

            classification = review.get("classification")

            mapping = {
                "SUPPORTED": ("direct", "supported"),
                "TRANSFERABLE": ("transferable", "transferable"),
                "UNSUPPORTED": ("not_documented", "unverified"),
            }

            if classification not in mapping:
                raise ValueError(
                    f"Requirement {index}: unknown reviewer result."
                )

            score_class, review_status = mapping[classification]

            record["classification"] = score_class
            record["evidence_review"] = {
                "status": review_status,
                "reason": str(review.get("reason", "")),
            }

            if score_class == "not_documented":
                record["career_evidence"] = None

        reviewed.append(record)

    validation = validate_career_evidence(
        reviewed, career_profile
    )

    if not validation["passed"]:
        raise ValueError(
            "Career evidence validation failed: " +
            "; ".join(validation["errors"])
        )

    return reviewed
