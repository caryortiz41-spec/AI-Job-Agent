"""Independent, requirement-based job match calculations.

Input classifications must be verified separately.
This module does not establish whether evidence is genuine.
"""

CREDIT = {
    "direct": 1.0,
    "transferable": 0.5,
    "not_documented": 0.0,
}

WEIGHTS = {
    "required": 0.75,
    "preferred": 0.25,
}


def calculate_match_score(requirements):
    """Calculate a score from preverified requirement classifications."""
    if not isinstance(requirements, list) or not requirements:
        raise ValueError("At least one requirement is required.")

    groups = {"required": [], "preferred": []}

    for item in requirements:
        if not isinstance(item, dict):
            raise ValueError("Each requirement must be a dictionary.")

        category = item.get("category")
        classification = item.get("classification")

        if category not in groups:
            raise ValueError(f"Invalid requirement category: {category}")

        if classification not in CREDIT:
            raise ValueError(
                f"Invalid evidence classification: {classification}"
            )

        groups[category].append(CREDIT[classification])

    if not groups["required"]:
        raise ValueError(
            "Cannot calculate a match score without "
            "verified required qualifications."
        )

    present = {
        category: values
        for category, values in groups.items()
        if values
    }

    total_weight = sum(WEIGHTS[category] for category in present)

    score = sum(
        WEIGHTS[category] *
        (sum(values) / len(values))
        for category, values in present.items()
    ) / total_weight

    return round(score * 100)
