"""Basic accuracy checks for AI-generated resumes."""

import re

FAMILIARITY_ONLY = {
    "Jamf": r"\bJamf\b",
    "Zero Trust": r"\bZero[ -]Trust\b",
}

HANDS_ON_LANGUAGE = re.compile(
    r"\b(?:hands.on|expert|advanced proficiency|"
    r"administered|configured|deployed|implemented|"
    r"managed|engineered)\b",
    re.IGNORECASE,
)


def validate_resume(resume):
    """Return potential qualification overstatements."""
    warnings = []

    for line_number, line in enumerate(
        resume.splitlines(), start=1
    ):
        for technology, pattern in FAMILIARITY_ONLY.items():
            if not re.search(pattern, line, re.IGNORECASE):
                continue

            # Evaluate semicolon-separated clauses independently.
            clauses = re.split(r";|,(?=\s*(?:familiarity|familiar)\b)|(?<=[.!?])\s+", line, flags=re.IGNORECASE)

            overstated = any(
                re.search(pattern, clause, re.IGNORECASE)
                and HANDS_ON_LANGUAGE.search(
                    re.sub(
                        r"\b(?:not|no|without)\s+hands.on\b",
                        "",
                        clause,
                        flags=re.IGNORECASE,
                    )
                )
                for clause in clauses
            )

            if overstated:
                warnings.append({
                    "line": line_number,
                    "technology": technology,
                    "reason": "Familiarity-only skill may be overstated",
                    "text": line.strip(),
                })

    return warnings
