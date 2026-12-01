"""Source-grounded, local-only readiness assessments. Never submits or contacts employers."""
from datetime import datetime, timezone
from pathlib import Path
import hashlib, json, re, zipfile
from xml.etree import ElementTree

from sqlalchemy import inspect, text

from app.database import engine
from app.backups import backup_database
from app import application_automation as automation
from app.application_browser.profile import CONTACT_KEYS, ASSERTION_KEYS, SENSITIVE, confirmed_contact, resolve
from app.application_duplicates import normalize_text, normalize_url

ROOT = Path(__file__).resolve().parents[1]
SCHEMA_VERSION = 2
ASSESSMENT_POLICY_VERSION = 3  # Increment when readiness logic changes; independent of database schema.
ASSESSMENTS = 'application_readiness_assessments'
VOIDS = 'application_readiness_assessment_voids'
SUPPORTED_PLATFORMS = {'Greenhouse', 'Lever', 'Standard HTML local fixture'}
SENSITIVE_KEYS = ASSERTION_KEYS | {'education'}
TECH_TERMS = ('Python', 'Java', 'C++', 'C#', 'Go', 'Rust', 'Kubernetes', 'Terraform', 'AWS', 'Azure',
              'Cisco', 'CCNA', 'CISSP', 'Salesforce', 'Workday', 'SAP', 'Oracle', 'Linux')
REQUIRED_CONTEXT = re.compile(r'\b(required|must have|minimum|proficiency in|experience with|years of experience|ability to use)\b', re.I)


def stamp():
    return datetime.now(timezone.utc).isoformat()


def migrate(db_engine=None, backup=None):
    target = db_engine or engine
    backup = backup or (backup_database if target is engine else (lambda: None))
    names = inspect(target).get_table_names()
    if 'application_readiness_schema' in names:
        with target.connect() as db:
            version = db.execute(text('SELECT MAX(version) FROM application_readiness_schema')).scalar()
        if version == SCHEMA_VERSION:
            return False
        if version == 1:
            backup()
            with target.begin() as db:
                db.exec_driver_sql('BEGIN IMMEDIATE')
                db.exec_driver_sql(f'''CREATE TABLE IF NOT EXISTS {VOIDS}(
                    id INTEGER PRIMARY KEY AUTOINCREMENT, assessment_id INTEGER NOT NULL UNIQUE,
                    voided_at TEXT NOT NULL, reason TEXT NOT NULL, actor TEXT NOT NULL)''')
                for op in ('UPDATE', 'DELETE'):
                    db.exec_driver_sql(f"CREATE TRIGGER IF NOT EXISTS immutable_{VOIDS}_{op.lower()} BEFORE {op} ON {VOIDS} BEGIN SELECT RAISE(ABORT,'Append-only readiness correction audit'); END")
                db.execute(text('INSERT INTO application_readiness_schema(version,applied_at) VALUES(:v,:at)'), {'v': SCHEMA_VERSION, 'at': stamp()})
            return True
        if version != SCHEMA_VERSION:
            raise ValueError('Application readiness schema requires review')
    backup()
    with target.begin() as db:
        db.exec_driver_sql('BEGIN IMMEDIATE')
        db.exec_driver_sql('CREATE TABLE application_readiness_schema(version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)')
        db.exec_driver_sql(f'''CREATE TABLE {ASSESSMENTS}(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            job_id INTEGER NOT NULL,
            assessed_at TEXT NOT NULL,
            assessment_day TEXT NOT NULL,
            source_sha256 TEXT NOT NULL,
            status TEXT NOT NULL CHECK(status IN ('READY','NEEDS_INFORMATION','NEEDS_DOCUMENTS','TECHNICALLY_UNSUPPORTED','ALREADY_SUBMITTED','MANUAL_REVIEW_REQUIRED')),
            compatibility_score INTEGER,
            compatibility_status TEXT NOT NULL,
            result_json TEXT NOT NULL,
            UNIQUE(job_id, source_sha256, assessment_day))''')
        db.exec_driver_sql(f'CREATE INDEX ix_{ASSESSMENTS}_job ON {ASSESSMENTS}(job_id, assessed_at)')
        for op in ('UPDATE', 'DELETE'):
            db.exec_driver_sql(f"CREATE TRIGGER immutable_{ASSESSMENTS}_{op.lower()} BEFORE {op} ON {ASSESSMENTS} BEGIN SELECT RAISE(ABORT,'Append-only readiness audit'); END")
        db.exec_driver_sql('''CREATE TABLE application_readiness_manual_reviews(
            id INTEGER PRIMARY KEY AUTOINCREMENT,job_id INTEGER NOT NULL,posting_sha256 TEXT NOT NULL,
            decision TEXT NOT NULL CHECK(decision IN ('confirmed_not_submitted','confirmed_submitted')),
            reviewed_at TEXT NOT NULL,reviewed_by TEXT NOT NULL,source TEXT NOT NULL)''')
        db.exec_driver_sql('CREATE INDEX ix_readiness_manual_review_job ON application_readiness_manual_reviews(job_id,id)')
        for op in ('UPDATE', 'DELETE'):
            db.exec_driver_sql(f"CREATE TRIGGER immutable_readiness_manual_reviews_{op.lower()} BEFORE {op} ON application_readiness_manual_reviews BEGIN SELECT RAISE(ABORT,'Append-only manual application review'); END")
        db.exec_driver_sql(f'''CREATE TABLE {VOIDS}(
            id INTEGER PRIMARY KEY AUTOINCREMENT, assessment_id INTEGER NOT NULL UNIQUE,
            voided_at TEXT NOT NULL, reason TEXT NOT NULL, actor TEXT NOT NULL)''')
        for op in ('UPDATE', 'DELETE'):
            db.exec_driver_sql(f"CREATE TRIGGER immutable_{VOIDS}_{op.lower()} BEFORE {op} ON {VOIDS} BEGIN SELECT RAISE(ABORT,'Append-only readiness correction audit'); END")
        db.execute(text('INSERT INTO application_readiness_schema(version,applied_at) VALUES(:v,:at)'), {'v': SCHEMA_VERSION, 'at': stamp()})
    return True


def _valid_pdf(path, root):
    try:
        path = Path(path).resolve()
        if not path.is_relative_to(Path(root).resolve()) or not path.is_file() or path.stat().st_size < 32 or path.stat().st_size > 30_000_000:
            return False
        with path.open('rb') as file:
            head = file.read(8)
            file.seek(max(0, path.stat().st_size - 2048));tail = file.read()
        if not head.startswith(b'%PDF-') or b'%%EOF' not in tail:return False
        from pypdf import PdfReader
        reader=PdfReader(str(path),strict=True)
        return bool(reader.pages) and not reader.is_encrypted
    except (OSError, ValueError):
        return False


def _valid_docx(path, root):
    try:
        path = Path(path).resolve()
        if not path.is_relative_to(Path(root).resolve()) or not path.is_file() or path.stat().st_size < 100 or path.stat().st_size > 30_000_000:
            return False
        with zipfile.ZipFile(path) as archive:
            if archive.testzip() is not None or 'word/document.xml' not in archive.namelist():return False
            ElementTree.fromstring(archive.read('word/document.xml'))
            return True
    except (OSError, ValueError, zipfile.BadZipFile):
        return False


def _contact(key, source, answers):
    if key == 'full_name':
        return source['fields'].get('full_name')
    return confirmed_contact(automation.PROFILE.read_text(encoding='utf-8'), answers, key)


def _answer_state(semantic, field, source, answers):
    key = str(semantic or '').strip()
    display = key or 'Unmapped required field'
    descriptor = ' '.join(str(field.get(k, '')) for k in ('semantic', 'type'))
    sensitive = key == 'Manual declaration/disclosure' or bool(SENSITIVE.search(descriptor)) or key in SENSITIVE_KEYS or key in ASSERTION_KEYS
    if sensitive:
        required = bool(field.get('required'))
        return {'field': display, 'category': 'Sensitive or legally significant declarations', 'required': required,
                'state': 'Manual review required; never auto-answer' if required else 'Optional; leave unanswered or use an explicit decline option if available', 'evidence_source': ''}
    if not field.get('required'):
        return {'field': display, 'category': 'Optional fields', 'required': False,
                'state': 'Optional; left unanswered by readiness assessment', 'evidence_source': ''}
    if key in ('resume', 'cover_letter'):
        return {'field': key.replace('_', ' ').title(), 'category': 'Resume-derived factual answers', 'required': True,
                'state': 'Document availability checked separately', 'evidence_source': ''}
    if key in CONTACT_KEYS or key in ('full_name', 'first_name', 'last_name'):
        record = _contact(key, source, answers)
        if record:
            return {'field': display, 'category': 'Verified profile information', 'required': True,
                    'state': 'Verified candidate record available; not transmitted', 'evidence_source': record.get('source', '')}
        return {'field': display, 'category': 'Missing factual information', 'required': True,
                'state': 'Missing explicitly verified candidate answer', 'evidence_source': ''}
    try:
        record, reason = resolve(key, source, answers)
    except (KeyError, ValueError):
        record, reason = None, 'No verified mapping'
    if record:
        category = 'Verified professional qualifications' if key in ('skills', 'experience', 'certifications', 'education') or key.startswith('employment.') else 'Resume-derived factual answers'
        return {'field': display, 'category': category, 'required': True,
                'state': 'Profile evidence available; review scope before use', 'evidence_source': record.get('source', '')}
    return {'field': display, 'category': 'Missing factual information', 'required': True,
            'state': reason or 'No verified answer; manual review required', 'evidence_source': ''}


def _required_technical(job, profile_text):
    found = []
    description = job.get('description') or ''
    for term in TECH_TERMS:
        for match in re.finditer(r'(?<![\w+#.])' + re.escape(term) + r'(?![\w+#.])', description, re.I):
            context = description[max(0, match.start()-120):min(len(description), match.end()+120)]
            if REQUIRED_CONTEXT.search(context) and not re.search(r'(?<![\w+#.])' + re.escape(term) + r'(?![\w+#.])', profile_text, re.I):
                found.append(term)
            break
    return sorted(set(found), key=str.casefold)


def _required_certifications(description, profile_text):
    """Match nearby explicit required/active claims, not distant preferred lists."""
    missing=[]
    # Candidates' demonstrated experience and completed courses are not equivalent
    # to holding an active professional credential.
    for credential in ('CISM', 'CISSP', 'CCNA', 'Security+'):
        if re.search(r'(?<![\w+])'+re.escape(credential)+r'(?![\w+])',profile_text,re.I):
            continue
        for match in re.finditer(r'(?<![\w+])'+re.escape(credential)+r'(?![\w+])',description,re.I):
            left=description[max(0,match.start()-46):match.start()]
            right=description[match.end():match.end()+85]
            is_mandatory=(
                re.search(r'\b(?:active|required|mandatory|must hold|must have)\s*$',left,re.I)
                or re.search(r'^.{0,70}\b(?:certification\s+required|(?:is\s+)?required|mandatory)\b',right,re.I)
            )
            if is_mandatory and not re.search(r'\b(?:PREFERRED|KNOWLEDGE|SKILLS|RESPONSIBILITIES)\b',right,re.I) and not re.search(r'^.{0,70}\b(?:preferred|optional|nice to have)\b',right,re.I):
                missing.append(credential)
                break
    return missing


def _duplicate_evidence(db, job):
    url = normalize_url(job.get('url') or '')
    company, title = normalize_text(job.get('company')), normalize_text(job.get('title'))
    found, submitted, ambiguous = [], [], False
    current_status=(job.get('status') or '').casefold()
    if current_status in ('applied','interviewing','offer','offer received'):
        submitted.append({'source':'jobs:'+str(job['id']),'status':'Existing explicit Applied/application-progress status recorded locally; date may be absent'})
    def matches(job_id=None, raw_url='', other_company='', other_title=''):
        if job_id == job['id']:
            return True
        other_url = normalize_url(raw_url or '')
        if url and other_url and url == other_url:
            return True
        return bool(company and title and company == normalize_text(other_company) and title == normalize_text(other_title))
    if inspect(db).has_table('application_history'):
        for row in db.execute(text('SELECT id,job_id,company,application_url,status,submitted_at FROM application_history')).mappings():
            if matches(row['job_id'], row['application_url'], row['company'], ''):
                state = (row['status'] or '').casefold()
                if state == 'submitted':
                    submitted.append({'source': f'application_history:{row["id"]}', 'status': 'Submitted evidence recorded'})
                elif state in ('submitted', 'uncertain', 'pending', 'processing'):
                    found.append({'source': f'application_history:{row["id"]}', 'status': 'Submission status needs review'})
    if inspect(db).has_table('application_queue'):
        for row in db.execute(text('SELECT id,job_id,application_key,state,submitted_at FROM application_queue')).mappings():
            if matches(row['job_id'], row['application_key']):
                state = (row['state'] or '').casefold()
                if state == 'externally_submitted':
                    submitted.append({'source': f'application_queue:{row["id"]}', 'status': 'User-confirmed external submission'})
                elif state not in ('skipped', 'failed'):
                    found.append({'source': f'application_queue:{row["id"]}', 'status': 'Existing local application preparation/queue record'})
    if inspect(db).has_table('browser_applications'):
        for row in db.execute(text('SELECT id,job_id,company,title,posting_url,state FROM browser_applications')).mappings():
            if matches(row['job_id'], row['posting_url'], row['company'], row['title']):
                if row['state'] in ('Submitted', 'externally_submitted'):
                    submitted.append({'source': f'browser_applications:{row["id"]}', 'status': 'Submission state recorded; confirm supporting evidence'})
                else:
                    found.append({'source': f'browser_applications:{row["id"]}', 'status': 'Existing local preparation record: ' + str(row['state'])})
    # Same employer/title under distinct URLs indicates separate requisitions, not an automatic duplicate.
    if company and title and inspect(db).has_table('jobs'):
        similar = db.execute(text('SELECT id,url FROM jobs WHERE id<>:id AND lower(company)=lower(:company) AND lower(title)=lower(:title)'), {'id': job['id'], 'company': job.get('company') or '', 'title': job.get('title') or ''}).mappings().all()
        ambiguous = any(normalize_url(row['url'] or '') != url for row in similar)
    posting_hash=hashlib.sha256(url.encode()).hexdigest() if url else ''
    review=None
    if inspect(db).has_table('application_readiness_manual_reviews'):
        review=db.execute(text('SELECT * FROM application_readiness_manual_reviews WHERE job_id=:job ORDER BY id DESC LIMIT 1'),{'job':job['id']}).mappings().first()
        if review and review['posting_sha256']!=posting_hash:review=None
    external_status='Unknown; no local record cannot establish whether an application was submitted outside this agent'
    if review:
        if review['decision']=='confirmed_submitted':
            submitted.append({'source':f'application_readiness_manual_reviews:{review["id"]}','status':'Candidate explicitly confirmed a prior external submission; date not recorded'})
            external_status='Candidate confirmed a prior submission outside the agent; actual application date was not provided'
        else:
            external_status='Candidate confirmed no prior submission outside the agent as of '+review['reviewed_at']
    return {'local_records': found, 'submitted_records': submitted, 'ambiguous_requisitions': ambiguous,
            'external_manual_status':external_status,'external_history_checked':bool(review and review['decision']=='confirmed_not_submitted'),
            'external_review_id':review['id'] if review else None}


def record_external_history_review(job_id,decision,confirmed=False,db_engine=None):
    target=db_engine or engine
    if decision not in ('confirmed_not_submitted','confirmed_submitted') or not confirmed:
        raise ValueError('Explicitly confirm the externally recorded application history before saving')
    import getpass
    with target.begin() as db:
        db.exec_driver_sql('BEGIN IMMEDIATE')
        job=db.execute(text('SELECT id,url,dismissed_at FROM jobs WHERE id=:id'),{'id':job_id}).mappings().first()
        if not job:raise ValueError('Job not found')
        if job['dismissed_at']:raise ValueError('Restore this dismissed job before recording application readiness')
        url=normalize_url(job['url'] or '')
        if not url:raise ValueError('A canonical job URL is required to bind this review to the correct requisition')
        db.execute(text('INSERT INTO application_readiness_manual_reviews(job_id,posting_sha256,decision,reviewed_at,reviewed_by,source) VALUES(:job,:sha,:decision,:at,:by,:source)'),
           {'job':job_id,'sha':hashlib.sha256(url.encode()).hexdigest(),'decision':decision,'at':stamp(),'by':'Local OS account: '+getpass.getuser()+' (not authenticated browser identity)','source':'Explicit candidate confirmation in Application Readiness review'})


def assess_job(db, job_id, assessed_at=None):
    assessed_at = assessed_at or stamp()
    jobrow = db.execute(text('SELECT * FROM jobs WHERE id=:id'), {'id': job_id}).mappings().first()
    if not jobrow:
        raise ValueError('Job not found')
    job = dict(jobrow)
    if job.get('dismissed_at'):
        raise ValueError('Dismissed jobs are excluded from application readiness')
    source = automation.candidate_source()
    answers = automation.answers()
    profile_text = automation.PROFILE.read_text(encoding='utf-8')
    compatibility = db.execute(text('SELECT * FROM compatibility_inspections WHERE job_id=:id ORDER BY id DESC LIMIT 1'), {'id': job_id}).mappings().first() if inspect(db).has_table('compatibility_inspections') else None
    compatibility = dict(compatibility) if compatibility else None
    findings = {}
    if compatibility:
        try: findings = json.loads(compatibility.get('findings_json') or '{}')
        except (TypeError, ValueError): findings = {}
    compat_score = compatibility.get('compatibility_score') if compatibility else None
    platform = compatibility.get('platform') if compatibility else None
    compat_label = compatibility.get('category') if compatibility else 'Not inspected'
    technical = []
    if compatibility:
        if compatibility.get('error_code') or findings.get('access_restriction') or findings.get('captcha') or findings.get('authentication'):
            technical.append('Public application page is restricted, gated, or not reliably available; manual handling required.')
        if platform and platform not in SUPPORTED_PLATFORMS:
            technical.append('Observed platform/layout is not supported for local preparation: ' + str(platform))
        if findings.get('reliable_form') is False:
            technical.append('A reliable application form was not identified.')
    else:
        technical.append('No compatibility inspection is recorded; platform and required form fields remain unknown.')

    answers_result = []
    required_fields = findings.get('required_fields') or []
    required_keys={field.get('semantic') for field in required_fields if field.get('semantic')}
    for field in findings.get('fields') or []:
        field=dict(field)
        if field.get('semantic') in required_keys:field['required']=True
        semantic = field.get('semantic') or ''
        classified = _answer_state(semantic, field, source, answers)
        answers_result.append(classified)
    for field in required_fields:
        if not any(row['field'] == (field.get('semantic') or '') for row in answers_result):
            answers_result.append(_answer_state(field.get('semantic') or '', field, source, answers))

    required_documents = ['Tailored resume (PDF)']
    missing_documents = []
    format_requirements=[]
    resume = db.execute(text("SELECT id,pdf_path,markdown_path,status FROM resume_history WHERE job_id=:job AND status='completed' ORDER BY id DESC LIMIT 1"), {'job': job_id}).mappings().first() if inspect(db).has_table('resume_history') else None
    resume_valid = bool(resume and _valid_pdf(resume['pdf_path'], ROOT/'resumes'))
    resume_field=next((field for field in required_fields if field.get('semantic')=='resume'),None)
    resume_accepts=set((resume_field or {}).get('accepted_document_formats') or [])
    if resume_accepts:format_requirements.append('Resume accepted formats observed: '+', '.join(sorted(resume_accepts)))
    if not resume_valid:
        missing_documents.append('Current tailored resume PDF is missing, outside the resume directory, or invalid.')
    elif resume_accepts and 'PDF' not in resume_accepts:
        missing_documents.append('The inspected application requires a resume format not available as a valid tailored document: '+', '.join(sorted(resume_accepts))+'.')
    else:
        required_documents = [f'Tailored resume PDF — record #{resume["id"]}']
    cover_required = any(field.get('required') and field.get('semantic') == 'cover_letter' for field in required_fields)
    if cover_required:
        required_documents.append('Cover letter (employer-required)')
        cover = db.execute(text("SELECT id,pdf_path,docx_path,pdf_sha256,docx_sha256,status FROM cover_letter_records WHERE job_id=:job AND status='ready' ORDER BY id DESC LIMIT 1"), {'job': job_id}).mappings().first() if inspect(db).has_table('cover_letter_records') else None
        cover_field=next((field for field in required_fields if field.get('semantic')=='cover_letter'),None)
        cover_accepts=set((cover_field or {}).get('accepted_document_formats') or [])
        if cover_accepts:format_requirements.append('Cover letter accepted formats observed: '+', '.join(sorted(cover_accepts)))
        valid_cover = False;cover_formats=set()
        if cover:
            for path_key, hash_key, checker in (('pdf_path','pdf_sha256',_valid_pdf),('docx_path','docx_sha256',_valid_docx)):
                path = cover[path_key]
                if path and checker(path, ROOT/'resumes'):
                    try: valid_cover = not cover[hash_key] or hashlib.sha256(Path(path).read_bytes()).hexdigest() == cover[hash_key]
                    except OSError: valid_cover = False
                    if valid_cover:cover_formats.add('PDF' if path_key=='pdf_path' else 'DOCX')
        if not valid_cover:missing_documents.append('Required cover letter has no valid, intact PDF or DOCX version.')
        elif cover_accepts and not cover_formats.intersection(cover_accepts):missing_documents.append('The inspected application requires a cover-letter format not available in the current ready version: '+', '.join(sorted(cover_accepts))+'.')
    required_documents.append('Contact values: full name, email, and phone verified locally')
    contact_missing = []
    for key in ('full_name','email','phone'):
        if not _contact(key, source, answers):contact_missing.append(key.replace('_',' ').title())
    for row in answers_result:
        if row['required'] and row['category'] == 'Missing factual information':contact_missing.append(row['field'])

    requirements = {key: _contact(key, source, answers) for key in ('linkedin','city','state','country')}
    requested_location = any(row.get('field','').casefold() in ('city','state','country','location') for row in answers_result)
    requested_linkedin = any('linkedin' in row.get('field','').casefold() for row in answers_result)
    requested_technical = sorted(set(_required_technical(job, profile_text) + _required_certifications(job.get('description') or '', profile_text)),key=str.casefold)
    for term in requested_technical:
        answers_result.append({'field': term, 'category': 'Unsupported technical requirements', 'required': True,
                               'state': 'Requirement appears in posting context but is not documented in the verified profile; do not claim it without confirmation.', 'evidence_source': ''})
    duplicate = _duplicate_evidence(db, job)
    if duplicate['ambiguous_requisitions']:
        duplicate['local_records'].append({'source':'saved jobs','status':'Multiple same-employer/title requisitions with distinct URLs; confirm this is the intended job'})
    if duplicate['submitted_records']:
        status = 'ALREADY_SUBMITTED'
        blockers = ['A matching local record contains explicit submission evidence.']
    elif technical and any('not supported' in x or 'restricted' in x or 'reliably identified' in x for x in technical):
        status = 'TECHNICALLY_UNSUPPORTED'
        blockers = technical[:]
    elif duplicate['local_records'] or duplicate['ambiguous_requisitions'] or not compatibility or not duplicate['external_history_checked']:
        status = 'MANUAL_REVIEW_REQUIRED'
        blockers = [duplicate['external_manual_status']]
        if duplicate['local_records']:blockers.extend(x['status'] for x in duplicate['local_records'])
        if duplicate['ambiguous_requisitions']:blockers.append('Confirm the exact requisition; similar title/employer has distinct posting URLs.')
        blockers.extend(technical)
    elif any(row['required'] and row['category']=='Sensitive or legally significant declarations' for row in answers_result):
        status = 'MANUAL_REVIEW_REQUIRED';blockers=['Required sensitive/legal fields must be reviewed and answered manually.']
    elif requested_technical:
        status = 'MANUAL_REVIEW_REQUIRED';blockers=['Required technical qualifications are not established by the current verified profile.']
    elif contact_missing:
        status = 'NEEDS_INFORMATION';blockers=['Missing candidate facts: '+', '.join(sorted(set(contact_missing))) ]
    elif missing_documents:
        status = 'NEEDS_DOCUMENTS';blockers=missing_documents[:]
    elif requested_linkedin and not requirements['linkedin']:
        status = 'NEEDS_INFORMATION';blockers=['Employer requests LinkedIn, but no current verified profile answer is available.']
    elif requested_location and not (requirements['city'] or requirements['state']):
        status = 'NEEDS_INFORMATION';blockers=['Employer requests location; no verified location answer is available.']
    else:
        status = 'READY';blockers=[]

    if not any(item['field']=='Full name' for item in answers_result):
        answers_result.append({'field':'Full name','category':'Verified profile information','required':True,'state':'Verified locally' if _contact('full_name',source,answers) else 'Missing','evidence_source':'Master career profile identity'})
    for key in ('email','phone'):
        if not any(item['field'].casefold()==key for item in answers_result):
            record=_contact(key,source,answers)
            answers_result.append({'field':key,'category':'Verified profile information' if record else 'Missing factual information','required':True,'state':'Verified locally; not transmitted' if record else 'Missing explicitly verified candidate answer','evidence_source':record.get('source','') if record else ''})

    assessment = {
        'job_id':job_id,'company':job.get('company'),'title':job.get('title'),'posting_url':job.get('url'),
        'career_match_score':job.get('match_score'),'technical_compatibility_score':compat_score,
        'compatibility_status':compat_label or 'Unknown','platform':platform or 'Unknown',
        'status':status,'assessed_at':assessed_at,'missing_information':sorted(set(contact_missing)),
        'required_documents':required_documents,'missing_documents':missing_documents,'required_document_formats':format_requirements,
        'question_classifications':answers_result,'duplicate_warnings':duplicate,
        'technical_findings':technical,'unsupported_documented_technical_requirements':requested_technical,
        'requested_linkedin':requested_linkedin,'requested_location':requested_location,
        'blockers':blockers,'warnings':[] if duplicate['external_history_checked'] else [duplicate['external_manual_status']],
        'submission_status':'Not submitted by readiness assessment',
        'submission_enabled':False,
    }
    source_payload={'assessment_policy_version':ASSESSMENT_POLICY_VERSION,
                    'job':{k:job.get(k) for k in ('id','company','title','url','description','status','dismissed_at')},
                    'profile_sha256':source['sha256'],'answers':{k:v.get('id') for k,v in answers.items()},
                    'compatibility_id':compatibility.get('id') if compatibility else None,
                    'resume_id':resume['id'] if resume else None,'cover_required':cover_required,
                    'duplicate':duplicate}
    fingerprint=hashlib.sha256(json.dumps(source_payload,sort_keys=True,default=str).encode()).hexdigest()
    assessment['source_sha256']=fingerprint
    return assessment


def assess_and_store(job_id, db_engine=None, assessed_at=None, backup=None):
    target=db_engine or engine
    migrate(target,backup)
    assessed_at=assessed_at or stamp()
    with target.begin() as db:
        db.exec_driver_sql('BEGIN IMMEDIATE')
        result=assess_job(db,job_id,assessed_at)
        day=assessed_at[:10]
        previous=db.execute(text(f'''SELECT a.id,a.result_json FROM {ASSESSMENTS} a
             WHERE a.job_id=:job AND a.source_sha256=:sha AND a.assessment_day=:day
             AND NOT EXISTS (SELECT 1 FROM {VOIDS} v WHERE v.assessment_id=a.id)'''),{'job':job_id,'sha':result['source_sha256'],'day':day}).mappings().first()
        if previous:return dict(id=previous['id'],**json.loads(previous['result_json']))
        db.execute(text(f'''INSERT INTO {ASSESSMENTS}(job_id,assessed_at,assessment_day,source_sha256,status,compatibility_score,compatibility_status,result_json)
             VALUES(:job,:at,:day,:sha,:status,:score,:compat,:result)'''),
             {'job':job_id,'at':assessed_at,'day':day,'sha':result['source_sha256'],'status':result['status'],'score':result['technical_compatibility_score'],'compat':result['compatibility_status'],'result':json.dumps(result,ensure_ascii=False,sort_keys=True)})
        id=db.execute(text('SELECT last_insert_rowid()')).scalar()
        return dict(id=id,**result)


def latest_for_jobs(job_ids=None, db_engine=None):
    target=db_engine or engine
    if not inspect(target).has_table(ASSESSMENTS):return {}
    params={};where=''
    if job_ids is not None:
        ids=list(dict.fromkeys(int(x) for x in job_ids))
        if not ids:return {}
        where='WHERE job_id IN ('+','.join(f':j{i}' for i in range(len(ids)))+')'
        params.update({f'j{i}':value for i,value in enumerate(ids)})
    with target.connect() as db:
        where = (where + ' AND ' if where else 'WHERE ') + f'NOT EXISTS (SELECT 1 FROM {VOIDS} v WHERE v.assessment_id={ASSESSMENTS}.id)'
        rows=db.execute(text(f'''SELECT a.* FROM {ASSESSMENTS} a JOIN (SELECT job_id,MAX(id) id FROM {ASSESSMENTS} {where} GROUP BY job_id) latest ON latest.id=a.id ORDER BY a.assessed_at DESC'''),params).mappings()
        return {row['job_id']:dict(row,**json.loads(row['result_json'])) for row in rows}


def recent(limit=100, db_engine=None):
    target=db_engine or engine
    if not inspect(target).has_table(ASSESSMENTS):return []
    with target.connect() as db:
        rows=db.execute(text(f'''SELECT a.*,j.company,j.title,j.url FROM {ASSESSMENTS} a LEFT JOIN jobs j ON j.id=a.job_id
             WHERE NOT EXISTS (SELECT 1 FROM {VOIDS} v WHERE v.assessment_id=a.id)
             ORDER BY a.id DESC LIMIT :limit'''),{'limit':max(1,min(int(limit),500))}).mappings()
        return [dict(row,**json.loads(row['result_json'])) for row in rows]


def void_assessment(assessment_id, reason, actor='local maintenance'):
    """Append an audit correction; never deletes or edits an assessment."""
    migrate()
    with engine.begin() as db:
        db.exec_driver_sql('BEGIN IMMEDIATE')
        exists=db.execute(text(f'SELECT id FROM {ASSESSMENTS} WHERE id=:id'),{'id':assessment_id}).scalar()
        if not exists:raise ValueError('Assessment not found')
        db.execute(text(f'INSERT OR IGNORE INTO {VOIDS}(assessment_id,voided_at,reason,actor) VALUES(:id,:at,:reason,:actor)'),
                   {'id':assessment_id,'at':stamp(),'reason':reason,'actor':actor})
