"""Validate career-profile evidence for scoring inputs.

Exact quotations provide traceability, not semantic proof.
"""


def validate_career_evidence(requirements, career_profile):
    errors = []

    if not isinstance(career_profile, str) or not career_profile.strip():
        errors.append("Career profile is missing.")

    if not isinstance(requirements, list) or not requirements:
        return {
            "passed": False,
            "errors": errors + ["No requirements supplied."],
        }

    for index, requirement in enumerate(requirements, start=1):
        prefix = f"Requirement {index}"

        if not isinstance(requirement, dict):
            errors.append(f"{prefix}: invalid requirement record.")
            continue

        classification = requirement.get("classification")
        evidence = requirement.get("career_evidence")

        if classification not in (
            "direct",
            "transferable",
            "not_documented",
        ):
            errors.append(
                f"{prefix}: invalid evidence classification."
            )
            continue

        if classification in ("direct", "transferable"):
            if not isinstance(evidence, str) or len(evidence.strip()) < 10:
                errors.append(
                    f"{prefix}: career evidence is missing or too short."
                )
            elif (
                not isinstance(career_profile, str)
                or evidence not in career_profile
            ):
                errors.append(
                    f"{prefix}: career evidence is not an exact quotation."
                )

        elif evidence not in (None, ""):
            errors.append(
                f"{prefix}: undocumented classification "
                f"must not include supporting evidence."
            )

    return {
        "passed": len(errors) == 0,
        "errors": errors,
        "requirements_checked": len(requirements),
    }
