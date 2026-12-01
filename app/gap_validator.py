"""Validate the structure of AI-generated qualification gaps."""

def normalize_gap_labels(result):
    """Canonicalize only the two explicitly supported leading gap labels.

    No gap content or evidence is inferred. Unrecognized/malformed labels are
    left unchanged so the existing validators reject them.
    """
    if not isinstance(result, dict):
        return result
    gaps = result.get("gaps")
    if not isinstance(gaps, list):
        return result

    normalized = []
    for gap in gaps:
        if not isinstance(gap, str):
            normalized.append(gap)
            continue

        candidate = gap.lstrip()
        marker = None
        for accepted in ("[UNVERIFIED]", "UNVERIFIED:"):
            if candidate.startswith(accepted):
                suffix = candidate[len(accepted):]
                # Require a clear token boundary. E.g. reject
                # "UNVERIFIED:qualification" as malformed.
                if not suffix or suffix[0].isspace():
                    marker = accepted
                break

        if marker is None:
            normalized.append(gap)
            continue

        claim = candidate[len(marker):].strip()
        normalized.append("[UNVERIFIED] " + claim)

    return dict(result, gaps=normalized)


def validate_gap_structure(result):
    """Reject malformed or unverifiable gap descriptions."""
    result = normalize_gap_labels(result)
    errors = []

    gaps = result.get("gaps") if isinstance(result, dict) else None

    if not isinstance(gaps, list):
        return {
            "passed": False,
            "errors": ["Gaps must be a list."],
            "gaps_checked": 0,
        }

    for index, gap in enumerate(gaps, 1):
        if not isinstance(gap, str):
            errors.append(f"Gap {index}: Must be text.")
            continue

        if not gap.startswith("[UNVERIFIED] "):
            errors.append(
                f"Gap {index}: Missing [UNVERIFIED] classification."
            )
            continue

        claim = gap.removeprefix("[UNVERIFIED] ").strip()

        if len(claim) < 15:
            errors.append(
                f"Gap {index}: Requirement description too short."
            )

    return {
        "passed": len(errors) == 0,
        "errors": errors,
        "gaps_checked": len(gaps),
    }


def check_explicit_skill_contradictions(result, profile):
    """Flag narrow, explicit contradictions about general skill experience.

    Specialized duties, certifications, and proficiency claims require
    separate verification and are not treated as contradictions here.
    """
    import re

    skills = {
        "powershell": r"\bpowershell\b",
        "linux mint": r"\blinux mint\b",
        "sql server management studio": (
            r"\bsql server management studio\b|\bssms\b"
        ),
        "visual studio": r"\bvisual studio\b",
        "microsoft 365": r"\bmicrosoft 365\b|\bm365\b",
    }

    specialized_terms = (
        "certification",
        "certified",
        "desired state configuration",
        "dsc",
        "always on",
        "availability group",
        "expert",
        "advanced",
        "specialized",
        "architect",
        "migration",
        "high availability",
    )

    missing_claim_patterns = (
        r"\bno\b.*\bexperience\b.*\bdocumented\b",
        r"\bexperience\b.*\bnot documented\b",
        r"\bno experience\b",
        r"\blacks experience\b",
        r"\bmissing experience\b",
    )

    errors = []
    profile_text = profile.casefold()

    for gap in result.get("gaps", []):
        if not isinstance(gap, str):
            continue

        # A model may explain a gap with a SECOND sentence that accurately
        # names documented profile skills. Do not attribute the first
        # sentence's missing-experience claim to those later examples.
        # Conversely, skill + missing-experience in the same sentence remains
        # a hard contradiction and must be rejected.
        for sentence in re.split(r'(?<=[.!?])\s+', gap.casefold()):
            if any(term in sentence for term in specialized_terms):
                continue
            if not any(re.search(pattern, sentence) for pattern in missing_claim_patterns):
                continue
            for skill, pattern in skills.items():
                if re.search(pattern, sentence) and re.search(pattern, profile_text):
                    errors.append(
                        f"Potential contradiction: {skill} is documented "
                        f"in the career profile, but the gap claims "
                        f"general experience is missing."
                    )

    return {
        "passed": len(errors) == 0,
        "errors": errors,
        "contradictions": len(errors),
    }
