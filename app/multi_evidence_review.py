"""Conservative review of retrieved career evidence."""

from app.evidence_reviewer import review_claim


def review_multiple_passages(requirement, career_profile):
    if not isinstance(requirement, dict):
        raise ValueError("Invalid requirement.")

    description = requirement.get("description")
    passages = requirement.get("career_evidence_passages")
    requirement_id = requirement.get("id", "UNKNOWN")

    if not isinstance(description, str) or not description.strip():
        raise ValueError("Missing requirement description.")

    if not isinstance(career_profile, str) or not career_profile.strip():
        raise ValueError("Missing career profile.")

    if not isinstance(passages, list) or len(passages) > 3:
        raise ValueError("Invalid evidence passage list.")

    reviews = []

    for passage in passages:
        if (
            not isinstance(passage, str)
            or len(passage.strip()) < 10
            or passage not in career_profile
        ):
            raise ValueError(
                f"{requirement_id}: invalid source quotation."
            )

        result = review_claim(description, passage)
        classification = (
            result.get("classification")
            if isinstance(result, dict) else None
        )

        if classification not in (
            "SUPPORTED", "TRANSFERABLE", "UNSUPPORTED"
        ):
            raise ValueError("Invalid reviewer classification.")

        reviews.append({
            "evidence": passage,
            "classification": classification,
            "reason": str(result.get("reason", "")),
        })

    # A single supported passage must not establish a compound
    # requirement when other reviewed passages contradict or fail
    # to establish the complete claim.
    classifications = [
        review["classification"] for review in reviews
    ]

    if (
        classifications
        and all(value == "SUPPORTED" for value in classifications)
    ):
        classification = "direct"
    elif any(
        value in ("SUPPORTED", "TRANSFERABLE")
        for value in classifications
    ):
        classification = "transferable"
    else:
        classification = "not_documented"

    accepted = [
        r for r in reviews
        if r["classification"] in ("SUPPORTED", "TRANSFERABLE")
    ]

    return {
        **requirement,
        "classification": classification,
        "career_evidence": accepted[0]["evidence"] if accepted else None,
        "evidence_review": {
            "status": {
                "direct": "supported",
                "transferable": "transferable",
                "not_documented": "unverified",
            }[classification],
            "reason": "; ".join(
                r["reason"] for r in accepted if r["reason"]
            ) or "No supplied passage established the requirement.",
        },
        "passage_reviews": reviews,
    }
