"""Resolve model-selected evidence IDs to exact, locally sourced profile spans."""
import re


def build_evidence_catalog(profile):
    """Keep complete bullet/paragraph spans, including negations and wrapped lines.

    Offsets refer to the original Python string. Only outer whitespace is removed;
    no model text or job description can become evidence.
    """
    catalog = {}
    start = None
    end = None
    excluded = False
    independent_project_scope = ''

    def flush():
        nonlocal start, end
        if start is not None:
            text = profile[start:end]
            left = len(text) - len(text.lstrip())
            right = len(text.rstrip())
            first, last = start + left, start + right
            if len(" ".join(profile[first:last].split())) >= 20 and not excluded:
                key = f"E{len(catalog) + 1:03d}"
                catalog[key] = {"start": first, "end": last, "text": profile[first:last]}
                if independent_project_scope:catalog[key]["source_scope"]=independent_project_scope
        start = end = None

    offset = 0
    for line in profile.splitlines(keepends=True):
        stripped = line.strip()
        if stripped.startswith('#'):
            flush()
            if stripped.startswith('### AI Job Agent — AI-Assisted Automation and Application Development'):
                independent_project_scope=stripped.lstrip('# ').strip()
            elif stripped.startswith('## '):independent_project_scope=''
            if re.match(r'^##\s+[^#]', stripped):
                excluded = stripped in ('## Career Search Preferences', '## AI Matching Instructions', '## Verified Contact Information')
        elif not stripped:
            flush()
        else:
            if re.match(r'^\s*[-\x7f]\s+', line) or stripped.isupper():
                flush()
            if start is None:
                start = offset
            end = offset + len(line)
        offset += len(line)
    flush()
    return catalog


def resolve_strength_references(result, catalog, profile):
    """Reject every bad reference; do not repair model quotes or discard failures."""
    if not isinstance(result, dict) or not isinstance(result.get('strengths'), list):
        raise ValueError('Strength references must be a list')
    errors = []
    strengths = []
    relevance = []
    for index, item in enumerate(result['strengths'], 1):
        if not isinstance(item, dict) or set(item) != {'evidence_id', 'classification', 'relevance'}:
            errors.append(f'strength {index}: Expected evidence_id, classification and relevance only')
            continue
        key = item['evidence_id']
        entry = catalog.get(key) if isinstance(key, str) else None
        if entry is None:
            errors.append(f'strength {index}: Unknown career-profile evidence ID')
            continue
        if item['classification'] not in ('DIRECT', 'TRANSFERABLE'):
            errors.append(f'strength {index}: Invalid evidence classification')
            continue
        if not isinstance(item['relevance'], str) or not item['relevance'].strip():
            errors.append(f'strength {index}: Missing unverified relevance explanation')
            continue
        if profile[entry['start']:entry['end']] != entry['text']:
            errors.append(f'strength {index}: Evidence source span mismatch')
            continue
        # The qualification is always the actual source excerpt, never a model claim.
        strengths.append(f"[{item['classification']}] Profile excerpt {key} (relationship unverified) | EVIDENCE: {entry['text']}")
        relevance.append(f"{key}: {item['relevance']}")
    if errors:
        raise ValueError('Strength reference validation failed: ' + '; '.join(errors))
    return dict(result, strengths=strengths, strength_relevance=relevance)
