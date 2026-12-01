
"""Conservative extraction of explicit annual USD salary ranges."""

import re

AMOUNT = r"\$?\s*(\d{2,3}(?:,\d{3})+|\d{2,3}(?:\.\d+)?)\s*([kK]?)"
RANGE = re.compile(
    rf"{AMOUNT}\s*(?:-|–|—|\bto\b)\s*{AMOUNT}",
    re.I,
)
ANNUAL = re.compile(
    r"\b(?:annual|annually|yearly|per year|per annum|a year)\b"
    r"|/(?:year|yr)\b",
    re.I,
)
NON_ANNUAL = re.compile(
    r"\b(?:hourly|monthly|weekly|per hour|per month|per week)\b"
    r"|/(?:hr|hour|mo|month|week)\b",
    re.I,
)
COMPENSATION = re.compile(
    r"\b(?:salary|compensation|base pay|pay range|"
    r"base salary|salary range)\b",
    re.I,
)


def amount(value, suffix):
    number = float(value.replace(",", ""))
    if suffix:
        number *= 1000
    return int(number)


def extract_annual_usd_range(text):
    """Return (minimum, maximum) only for explicit annual USD ranges."""
    if not isinstance(text, str) or not text:
        return None, None

    for match in RANGE.finditer(text):
        start, end = match.span()
        before = text[max(0, start - 100):start]
        after = text[end:min(len(text), end + 55)]
        context = before + text[start:end] + after

        if not COMPENSATION.search(context):
            continue
        if not ANNUAL.search(context):
            continue
        if NON_ANNUAL.search(context):
            continue
        if "$" not in match.group(0):
            continue

        low = amount(match.group(1), match.group(2))
        high = amount(match.group(3), match.group(4))

        if not (10000 <= low <= high <= 1000000):
            continue

        return low, high

    return None, None


def published_salary_clue(text):
    """A verbatim public pay-range clue, not verified annual compensation.

    Returns no usable annual salary. The existing strict annual parser and
    explicit salary exception gate remain entirely separate.
    """
    if not isinstance(text,str) or not text:return None
    for match in RANGE.finditer(text):
        before=text[max(0,match.start()-145):match.start()]
        after=text[match.end():match.end()+45]
        context=before+match.group(0)+after
        if not COMPENSATION.search(before):continue
        if NON_ANNUAL.search(context):continue
        if '$' not in match.group(0):continue
        low=amount(match.group(1),match.group(2))
        high=amount(match.group(3),match.group(4))
        if not 10000<=low<=high<=1000000:continue
        # Annual terminology must qualify this same pay-range clause.
        # An unrelated 'yearly pay equity audit' in the previous sentence
        # cannot turn an unspecified salary range into confirmed annual pay.
        clause=before.rsplit('.',1)[-1]+match.group(0)+after.split('.',1)[0]
        annual=bool(ANNUAL.search(clause))
        return {'low':low,'high':high,'exact_posting_quote':match.group(0).strip(),
                'period_confirmed':annual,
                'note':('Posting explicitly indicates annual pay; verify geographic eligibility and terms'
                        if annual else
                        'Posting lists a pay range but does not explicitly confirm annual frequency; human confirmation needed')}
    return None
