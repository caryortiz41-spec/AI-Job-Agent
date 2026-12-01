"""Extractive resume planning: only source facts can reach the final document.

Model explanations are review material. They are never candidate qualifications.
"""
import re

ROLE = re.compile(r'^(.*?)\s*\|\s*(.*?)\s*\|\s*((?:Jan\s+)?(?:19|20)\d{2}.*)$')
BULLET = re.compile(r'^\s*[-\x7f•]\s+')


def clean_text(text):
    return ' '.join(text.replace('\x7f', '').split()).strip()


def parse_profile(profile):
    facts, roles, credentials = {}, [], []
    section = ''; scope = ''; pending = []; start = None; end = None
    identity = []; headline = []; location = []
    expect_identity = False

    def flush():
        nonlocal pending, start, end
        if pending:
            key = f'F{len(facts)+1:03d}'
            raw = profile[start:end]
            facts[key] = {'text': clean_text(BULLET.sub('', raw, count=1)),
                          'start': start, 'end': end, 'source': raw,
                          'kind': section, 'scope': scope}
            if section == 'credential':
                credentials.append(key)
        pending = []; start = end = None

    offset = 0
    for line in profile.splitlines(keepends=True):
        value = line.strip()
        role = ROLE.match(value)
        if role:
            flush()
            key = f'R{len(roles)+1:02d}'
            roles.append({'id': key, 'employer': role[1], 'title': role[2], 'dates': role[3]})
            section, scope = 'experience', key
        elif value.startswith('#'):
            flush()
            title = value.lstrip('# ').strip()
            if title == 'Original General Resume':
                expect_identity = True
            if title.startswith(('Career Search Preferences', 'AI Matching Instructions', 'Verified Contact Information')):
                section, scope = 'excluded', ''
            elif title.startswith(('Personal Technical Project:', 'AI Job Agent — AI-Assisted Automation and Application Development')):
                section, scope = 'project', title
            elif title.startswith('Additional Verified Experience — Godrej'):
                section, scope = 'experience', next((r['id'] for r in roles if 'STRENGTH OF NATURE' in r['employer'].upper()), '')
            elif title.startswith('Additional Verified') or title in ('IT Financial Management', 'End-to-End IT Device Lifecycle Management', 'Technology Managed', 'PowerShell Scripting and IT Automation'):
                section, scope = 'qualification', ''
            # Subheadings retain explicitly scoped experience/project context.
            elif value.startswith('## ') and title != 'Original General Resume':
                section, scope = 'qualification', ''
        elif value in ('PROFESSIONAL SUMMARY', 'CORE EXPERTISE', 'PROFESSIONAL EXPERIENCE', 'TECHNICAL SKILLS', 'CERTIFICATIONS & PROFESSIONAL TRAINING', 'ADDITIONAL QUALIFICATIONS'):
            flush()
            section = {'TECHNICAL SKILLS':'qualification', 'CERTIFICATIONS & PROFESSIONAL TRAINING':'credential'}.get(value, 'excluded')
            scope = ''
        elif BULLET.match(line):
            flush()
            # Instructions embedded in the profile never establish qualifications.
            if section not in ('excluded', '') and not re.match(r'(?:Distinguish|Do not|Never)\b', BULLET.sub('', value)):
                pending = [line]; start = offset; end = offset + len(line)
        elif section == 'qualification' and re.match(r'^[A-Z][A-Za-z &/]+:', value):
            flush()
            pending = [line]; start = offset; end = offset + len(line)
        elif pending and value:
            # A new labeled skill group is not a continuation of a previous bullet.
            if re.match(r'^[A-Z][A-Za-z &]+:', value):
                flush()
            else:
                pending.append(line); end = offset + len(line)
        elif not value:
            flush()
        if expect_identity and value and not value.startswith('#'):
            # Identity is the first complete uppercase name on the original
            # resume, never a hardcoded candidate name or inferred credential.
            if re.fullmatch(r'[A-Z][A-Z-]+(?: [A-Z][A-Z-]+){1,3}', value):
                identity.append(value)
            expect_identity = False
        if value.startswith('IT INFRASTRUCTURE & OPERATIONS LEADERSHIP'): headline.append(value)
        if value.startswith('North Charleston, SC |'): location.append(value)
        offset += len(line)
    flush()
    if not identity or not roles or not facts:
        raise ValueError('Career profile structure requires review: missing identity, employment or facts')
    return {'facts': facts, 'roles': roles, 'credentials': credentials,
            'name': identity[0], 'headline': headline[0] if headline else '',
            'location': location[0] if location else ''}


def profile_review_notes(profile, source):
    """Surface uncertainty without changing source dates or deriving invented tenure."""
    notes = []
    strength = next((role for role in source['roles'] if 'STRENGTH OF NATURE' in role['employer'].upper()), None)
    # User confirmed Strength of Nature 2020–2024; only flag a future conflict.
    if strength and strength['dates'] != '2020–2024':
        notes.append('Employment-date review: profile date '+strength['dates']+
                     ' conflicts with user-confirmed Strength of Nature 2020–2024.')
    claim = re.search(r'\b(\d+) years of experience', profile)
    if claim:
        notes.append('Profile preserves the documented '+claim[1]+' years of experience statement. '
                     'Generated resumes do not calculate a replacement tenure total.')
    if 'Codex' not in profile:
        notes.append('OpenAI Codex CLI is requested but not named in the authoritative profile. No new tool claim added pending source confirmation.')
    return notes


def build_requirement_catalog(description):
    """Deterministic job-text spans: the model selects, rather than rewrites, requirements."""
    catalog = {}
    start = 0
    for boundary in list(re.finditer(r'(?<=[.!?])\s+(?=[A-Z])|\n+', description)) + [None]:
        end = boundary.start() if boundary else len(description)
        raw = description[start:end]
        left = len(raw)-len(raw.lstrip()); right = len(raw.rstrip())
        if right-left >= 10:
            catalog[f'J{len(catalog)+1:03d}'] = {'text':description[start+left:start+right], 'start':start+left,'end':start+right}
        if boundary: start = boundary.end()
    return catalog


def validate_plan(plan, source, profile, description):
    if not isinstance(plan, dict) or set(plan) != {'requirements', 'selected_ids'}:
        raise ValueError('Expected requirement analysis and source selections only')
    selected = plan['selected_ids']; requirements = plan['requirements']; facts = source['facts']
    if not isinstance(selected, list) or not 8 <= len(selected) <= 22 or any(not isinstance(k,str) or k not in facts for k in selected):
        raise ValueError('Invalid resume source selections')
    if len(set(selected)) != len(selected):
        raise ValueError('Duplicate resume source selections')
    if not isinstance(requirements, list) or not 3 <= len(requirements) <= 12:
        raise ValueError('Job-specific requirement analysis is required')
    job_catalog = build_requirement_catalog(description)
    supported = set()
    for item in requirements:
        if not isinstance(item,dict) or set(item) != {'requirement_id', 'evidence_ids'}:
            raise ValueError('Malformed requirement analysis')
        key = item['requirement_id']; refs = item['evidence_ids']
        if not isinstance(key,str) or key not in job_catalog:
            raise ValueError('Unknown job requirement ID')
        if not isinstance(refs,list) or len(refs)>4 or any(not isinstance(k,str) or k not in facts for k in refs):
            raise ValueError('Unknown requirement evidence ID')
        if len(set(refs)) != len(refs):
            raise ValueError('Duplicate requirement evidence IDs')
        supported.update(refs)
    if not set(selected) <= supported:
        raise ValueError('Selected facts must be linked to actual job requirements')
    for entry in facts.values():
        if profile[entry['start']:entry['end']] != entry['source']:
            raise ValueError('Career profile evidence span mismatch')
    if not any(facts[k]['kind'] == 'experience' for k in selected):
        raise ValueError('Resume must prioritize documented professional accomplishments')
    if sum(len(facts[k]['text'].split()) for k in selected) > 660:
        raise ValueError('Selected resume facts exceed the concise content budget')
    return plan


def refine_selection(source, plan, description):
    """Keep sourced accomplishments prominent and remove redundant fact-list padding.

    Every added ID still names a verbatim source fact. Theme rules use this job's
    words only to choose emphasis; they never create qualifications or outcomes.
    """
    facts = source['facts']; candidates = []; reasons = {}
    def add(key, reason):
        if key and key not in candidates:
            candidates.append(key); reasons[key] = reason
    def find(fragment):
        return next((key for key,value in facts.items() if fragment in value['text']), None)
    # Retain substantive context for recent employment instead of empty headings.
    for role in source['roles'][:3]:
        add(next((key for key,value in facts.items() if value['scope']==role['id']), None), 'Recent employment context')
    rules = (
        (r'budget|expenditures|financial', 'Oversaw an approximately $2 million'),
        (r'infrastructure|backup|recovery|continuity', 'Administered Windows and Microsoft environments'),
        (r'manufactur|warehouse|shipping|inventory', 'Supported warehouse and manufacturing technology'),
        (r'manufactur|warehouse|shipping|inventory', 'Dymo, Intermec, Datamax, and Zebra'),
        (r'project|migration|upgrade|rollout', 'Extensive experience coordinating and managing enterprise IT infrastructure projects'),
        (r'automat|script|powershell', 'Extensive hands-on experience writing and maintaining'),
        (r'wi-fi|wireless|network', 'approximately 100 UniFi'),
        (r'fortinet|fortigate', 'Fortinet FortiGate firewalls:'),
        (r'firewall', 'Firewall administration:'),
        (r'cloud migration|cloud migrations', 'Physical-to-virtual and cloud server migrations:'),
        (r'active directory|dns|identity', 'Active Directory and DNS deployment and administration:'),
        (r'provision|device|equipment', 'Responsible for enterprise technology equipment throughout'),
        (r'intune|mdm', 'Hands-on experience with Microsoft Intune.'),
        (r'compliance|regulat', 'Managed FDA-related IT compliance responsibilities'),
    )
    for pattern,fragment in rules:
        if re.search(pattern, description, re.I):
            add(find(fragment), 'Job theme: '+pattern)
    for key in plan['selected_ids']: add(key, 'Model requirement-linked selection')
    groups = (
        ('budget',r'\$2 million|\bIT budget'),
        ('compliance',r'FDA|compliance|regulatory audits'),
        ('powershell',r'PowerShell'),
        ('wifi',r'wireless routers|Wi-Fi|wireless networking'),
        ('server_hardware',r'Enterprise servers|Dell EMC'),
        ('vendor',r'vendor relationships|Managed technology purchasing'),
        ('switches',r'^Routers and network switches$'),
    )
    chosen = []; seen = set(); dropped = {}; words = 0
    for key in candidates:
        fact = facts[key]; text = fact['text']
        topics = {name for name,pattern in groups if re.search(pattern,text,re.I)}
        # A bare inventory item adds no accomplishment when the same technology
        # already appears in a selected deployment/administration fact.
        if text in ('Enterprise servers','Routers and network switches','Wireless routers and network equipment'):
            dropped[key] = 'Bare skill-list item; prefer documented activity'; continue
        if topics and topics <= seen:
            dropped[key] = 'Repeated topic already supported by a selected source fact'; continue
        if len(chosen)>=22 or words+len(text.split())>660:
            dropped[key] = 'Concise source-fact budget'; continue
        chosen.append(key); seen.update(topics); words+=len(text.split())
    return dict(plan,selected_ids=chosen), {'selection_reasons':reasons,'omitted_ids':dropped}


def render_resume(source, plan):
    """No model-authored career facts, dates, credentials or employer attribution."""
    facts = source['facts']; selected = plan['selected_ids']
    lines = ['# ' + source['name'], source['headline'], source['location'], '', '## Professional Experience']
    primary = source['roles'][:3]
    for role in primary:
        lines.extend(['', '### ' + role['employer'], role['title'] + ' | ' + role['dates']])
        lines.extend('- ' + facts[k]['text'] for k in selected if facts[k]['kind'] == 'experience' and facts[k]['scope'] == role['id'])
    lines.extend(['', '## Earlier Experience'])
    for role in source['roles'][3:]:
        lines.extend(['', '### ' + role['employer'], role['title'] + ' | ' + role['dates']])
        lines.extend('- ' + facts[k]['text'] for k in selected if facts[k]['kind'] == 'experience' and facts[k]['scope'] == role['id'])
    qualifications = [k for k in selected if facts[k]['kind'] == 'qualification']
    if qualifications:
        lines.extend(['', '## Selected Technical & Leadership Experience'])
        lines.extend('- ' + facts[k]['text'] for k in qualifications)
    projects = [k for k in selected if facts[k]['kind'] == 'project']
    if projects:
        lines.extend(['', '## Personal Project — In Progress'])
        # Always retain the developing/AI-assisted qualifier, regardless of selection order.
        modern=any(facts[k]['scope'].startswith('AI Job Agent — AI-Assisted Automation') for k in projects)
        if modern:lines.extend(['', '### AI Job Agent — AI-Assisted Automation and Application Development | 2026–Present'])
        intro = next((k for k,v in facts.items() if v['kind']=='project' and v['text'].startswith('AI-assisted development and maintenance of' if modern else 'Developing ')), None)
        if intro and intro not in projects: projects.insert(0, intro)
        lines.extend('- ' + facts[k]['text'] for k in projects)
    lines.extend(['', '## Certifications & Professional Training'])
    lines.extend('- ' + facts[k]['text'] for k in source['credentials'])
    return '\n'.join(line for line in lines if line is not None).strip()
