import re

US_STATES = {
    "alabama", "alaska", "arizona", "arkansas", "california",
    "colorado", "connecticut", "delaware", "florida", "georgia",
    "hawaii", "idaho", "illinois", "indiana", "iowa", "kansas",
    "kentucky", "louisiana", "maine", "maryland", "massachusetts",
    "michigan", "minnesota", "mississippi", "missouri", "montana",
    "nebraska", "nevada", "new hampshire", "new jersey",
    "new mexico", "new york", "north carolina", "north dakota",
    "ohio", "oklahoma", "oregon", "pennsylvania",
    "rhode island", "south carolina", "south dakota",
    "tennessee", "texas", "utah", "vermont", "virginia",
    "washington", "west virginia", "wisconsin", "wyoming",
    "district of columbia"
}

US_ABBREVIATIONS = {
    "AL", "AK", "AZ", "AR", "CA", "CO", "CT", "DE",
    "FL", "GA", "HI", "ID", "IL", "IN", "IA", "KS",
    "KY", "LA", "ME", "MD", "MA", "MI", "MN", "MS",
    "MO", "MT", "NE", "NV", "NH", "NJ", "NM", "NY",
    "NC", "ND", "OH", "OK", "OR", "PA", "RI", "SC",
    "SD", "TN", "TX", "UT", "VT", "VA", "WA", "WV",
    "WI", "WY", "DC"
}

US_REMOTE_PATTERNS = (
    r"\bremote\s*,?\s*(?:us|usa|united states)\b",
    r"\b(?:us|usa|united states)\s*,?\s*remote\b",
    r"\bremote in the us\b",
)

def evaluate_location(location):
    if not location or not location.strip():
        return "needs_approval", "Location not listed"

    value = location.strip()
    lower = value.lower()

    if "worldwide" in lower or "global remote" in lower:
        return "needs_approval", "Worldwide eligibility requires review"

    for pattern in US_REMOTE_PATTERNS:
        if re.search(pattern, lower):
            return "eligible", "US remote location"

    if "united states" in lower:
        return "eligible", "United States location"

    for state in US_STATES:
        if re.search(r"\b" + re.escape(state) + r"\b", lower):
            return "eligible", "Recognized US state"

    for abbreviation in US_ABBREVIATIONS:
        if re.search(r",\s*" + abbreviation + r"\b", value):
            return "eligible", "Recognized US state abbreviation"

    if re.search(r"\bremote\b", lower):
        return "needs_approval", "Remote eligibility not confirmed"

    return "needs_approval", "Location requires verification"
