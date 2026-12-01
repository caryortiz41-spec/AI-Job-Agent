"""Conservative source-exact qualification clues for human review only.

Never used as a verified score, credential attestation, submission gate, or
employer-facing claim. Sections in scraped postings may be flattened.
"""
import re

# Prefer distinctive labels. The bare 'requirements' word occurs in ordinary
# duties and is not a safe heading in flattened job descriptions.
HEADINGS = re.compile(
    r'\b(?:SUMMARY OF REQUIREMENTS|Basic Qualifications|Required Qualifications|Minimum Qualifications|'
    r'Minimum Requirements|Required Experience and Education|What you have|'
    r'What you bring|Qualifications\s+Education|'
    r'(?<!Desired )(?<!Preferred )Qualifications\s*:|Requirements\s*:)'
    r'\s*:?[ \t]*', re.I)
STOP = re.compile(
    r'\b(?:Desired Qualifications|Preferred Qualifications|Preferred Requirements|'
    r'Bonus points|Nice to have|Our Perks|Benefits|Equal Opportunity|'
    r'About Us|Compensation|Pay Range|Knowledge, Skills, and Abilities)\b\s*:?',
    re.I)
YEARS = re.compile(
    r'\b(?:\d+\s*[-–]\s*\d+\s+years?|(?<![-–])\d+\s*\+?\s*years?|minimum of\s+(?:\d+|ten|five)\s*\(?\d*\)?\s*years?)'
    r'\b[^.!?\n]{0,130}', re.I)
DEGREE = re.compile(
    r"\b(?:Associate(?:'s)?|Bachelor(?:'s)?|Master(?:'s)?|Doctoral)\s+"
    r"(?:of Science\s+)?degree\b[^.!?\n]{0,130}", re.I)
CREDENTIAL = re.compile(
    r'\b(?:PMP|CISSP|CISM|CCNP|CCIE|CCNA|Security\+|certification)\b'
    r'[^.!?\n]{0,100}', re.I)


def review_clues(description, limit=20):
    if not isinstance(description, str) or not description.strip() or limit < 1:
        return []
    result, seen = [], set()
    for heading in HEADINGS.finditer(description):
        section = description[heading.end():heading.end()+3500]
        boundaries = [m.start() for pattern in (HEADINGS, STOP)
                      if (m := pattern.search(section))]
        if boundaries:
            section = section[:min(boundaries)]
        for category, pattern in (
            ('Experience clue', YEARS), ('Education clue', DEGREE),
            ('Certification clue', CREDENTIAL)
        ):
            for hit in pattern.finditer(section):
                quote = hit.group().strip(' \t\n:;,')
                if category == 'Certification clue':
                    preceding = section[max(0, hit.start()-160):hit.start()]
                    # A preferred-certification lead-in may list examples after
                    # 'preferred'; do not turn those examples into minimums.
                    if re.search(r'\b(?:certifications?\s+preferred|preferred,?\s+such\s+as)\b', preceding, re.I):
                        continue
                if re.search(r'\b(?:preferred|desired|optional|nice to have|is a plus)\b',
                             quote, re.I):
                    continue
                key = category, quote.casefold()
                if key in seen:
                    continue
                seen.add(key)
                result.append({
                    'category': category, 'posting_quote': quote,
                    'heading': heading.group(0).strip(),
                    'status': 'Possible qualification; full posting and evidence review required'
                })
                if len(result) >= limit:
                    return result
    return result
