"""Validate structured job requirements against source text.

Exact quotations establish traceability, not completeness
or semantic correctness.
"""


def validate_requirements(requirements, job_description):
    errors = []

    if not isinstance(job_description, str) or not job_description.strip():
        errors.append("Job description is missing.")

    if not isinstance(requirements, list) or not requirements:
        return {
            "passed": False,
            "errors": errors + ["No requirements supplied."],
        }

    seen_ids = set()
    seen_evidence = set()
    required_count = 0

    for index, item in enumerate(requirements, start=1):
        prefix = f"Requirement {index}"

        if not isinstance(item, dict):
            errors.append(f"{prefix}: invalid record.")
            continue

        identifier = item.get("id")
        description = item.get("description")
        category = item.get("category")
        quotation = item.get("job_evidence")

        if not isinstance(identifier, str) or not identifier.strip():
            errors.append(f"{prefix}: missing identifier.")
        elif identifier in seen_ids:
            errors.append(f"{prefix}: duplicate identifier.")
        else:
            seen_ids.add(identifier)

        if not isinstance(description, str) or len(description.strip()) < 10:
            errors.append(f"{prefix}: description is too short.")

        if category not in ("required", "preferred"):
            errors.append(f"{prefix}: invalid category.")
        elif category == "required":
            required_count += 1

        if (
            category in ("required", "preferred")
            and isinstance(quotation, str)
        ):
            import re

            evidence_text = quotation.casefold()

            required_signals = (
                r"\brequired\b",
                r"\bmust have\b",
                r"\bmandatory\b",
            )

            preferred_signals = (
                r"\bpreferred\b",
                r"\bnice to have\b",
                r"\bdesirable\b",
            )

            negated_required = bool(re.search(
                r"\b(?:not|required to be|no longer)\s+required\b"
                r"|\b(?:not|never)\s+mandatory\b"
                r"|\b(?:do not|don't)\s+need\b",
                evidence_text,
            ))

            has_required = any(
                re.search(pattern, evidence_text)
                for pattern in required_signals
            ) and not negated_required

            has_preferred = any(
                re.search(pattern, evidence_text)
                for pattern in preferred_signals
            )

            if negated_required:
                errors.append(
                    f"{prefix}: negated requirement needs manual review."
                )
            elif has_required and has_preferred:
                errors.append(
                    f"{prefix}: ambiguous requirement classification."
                )
            elif has_required and category != "required":
                errors.append(
                    f"{prefix}: required evidence classified as preferred."
                )
            elif has_preferred and category != "preferred":
                errors.append(
                    f"{prefix}: preferred evidence classified as required."
                )

        if not isinstance(quotation, str) or len(quotation.strip()) < 10:
            errors.append(f"{prefix}: job evidence is missing or too short.")
        elif (
            not isinstance(job_description, str)
            or quotation not in job_description
        ):
            errors.append(
                f"{prefix}: job evidence is not an exact source quotation."
            )
        else:
            normalized_evidence = " ".join(
                quotation.casefold().split()
            )

            if normalized_evidence in seen_evidence:
                errors.append(
                    f"{prefix}: duplicate job evidence."
                )
            else:
                seen_evidence.add(normalized_evidence)

    if required_count == 0:
        errors.append("No required qualifications supplied.")

    return {
        "passed": len(errors) == 0,
        "errors": errors,
        "requirements_checked": len(requirements),
        "required_count": required_count,
    }
