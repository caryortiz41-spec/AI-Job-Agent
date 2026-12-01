"""Idempotent weekly attorney attachments using the existing daily SMTP credentials."""
from datetime import datetime, timezone
from email.message import EmailMessage
from email.utils import format_datetime
from pathlib import Path
import hashlib, json, re, zipfile

from sqlalchemy import inspect, text

from app.database import engine
from app.backups import backup_database
from app.workload_lock import exclusive_lock
from app import daily_email_delivery as smtp_delivery
from app import daily_email_reports as daily_reports
from app import weekly_reports as weekly
from app import report_recipient_config
from app import cumulative_attorney_report as cumulative

DELIVERIES='attorney_report_deliveries'
ATTEMPTS='attorney_report_delivery_attempts'
RECIPIENT=report_recipient_config.recipient('attorney')


class ReportDeliveryError(ValueError):
    pass


def stamp():return datetime.now(timezone.utc).isoformat()
def sha(data):return hashlib.sha256(data).hexdigest()


def migrate(db_engine=None, backup=None):
    target=db_engine or engine; backup=backup or backup_database
    names=inspect(target).get_table_names()
    if DELIVERIES in names and ATTEMPTS in names:return False
    backup()
    with target.begin() as db:
        db.exec_driver_sql('BEGIN IMMEDIATE')
        db.exec_driver_sql(f'''CREATE TABLE IF NOT EXISTS {DELIVERIES}(
          id INTEGER PRIMARY KEY AUTOINCREMENT,period_key TEXT NOT NULL UNIQUE,
          reporting_start TEXT NOT NULL,reporting_end TEXT NOT NULL,report_id INTEGER NOT NULL,
          state TEXT NOT NULL,recipient TEXT NOT NULL,attachments_json TEXT NOT NULL,
          message_id TEXT NOT NULL,config_fingerprint TEXT,created_at TEXT NOT NULL,
          updated_at TEXT NOT NULL,sent_at TEXT,error_code TEXT)''')
        db.exec_driver_sql(f'''CREATE TABLE IF NOT EXISTS {ATTEMPTS}(
          id INTEGER PRIMARY KEY AUTOINCREMENT,delivery_id INTEGER NOT NULL,occurred_at TEXT NOT NULL,
          state TEXT NOT NULL,error_code TEXT,config_fingerprint TEXT,attachments_json TEXT NOT NULL,
          FOREIGN KEY(delivery_id) REFERENCES {DELIVERIES}(id))''')
        db.exec_driver_sql(f'CREATE INDEX IF NOT EXISTS ix_{ATTEMPTS}_delivery ON {ATTEMPTS}(delivery_id,id)')
        for op in ('UPDATE','DELETE'):
            db.exec_driver_sql(f"CREATE TRIGGER IF NOT EXISTS immutable_{ATTEMPTS}_{op.lower()} BEFORE {op} ON {ATTEMPTS} BEGIN SELECT RAISE(ABORT,'Append-only weekly report delivery audit'); END")
    return True


def _summary(db, start, end):
    rows=[dict(r) for r in db.execute(text(f'SELECT * FROM {cumulative.LEDGER} ORDER BY id')).mappings()] if inspect(db).has_table(cumulative.LEDGER) else []
    def payload(row):
        try:return json.loads(row.get('payload_json') or '{}')
        except (TypeError,ValueError):return {}
    def day(row,p):return cumulative._date(p.get('event_date') or row.get('occurred_at'))
    period=[(r,payload(r)) for r in rows if (day(r,payload(r)) and start<=day(r,payload(r)).isoformat()<=end)]
    allfacts=[(r,payload(r)) for r in rows]
    def count(events, keyfunc):
        keys=set()
        for row,p in events:
            key=keyfunc(row,p)
            if key is not None:keys.add(str(key))
        return len(keys)
    def jobs(events):return count([(r,p) for r,p in events if r['event_type']=='job_discovered'],lambda r,p:r.get('job_id') or p.get('id') or r['event_id'])
    def resumes(events):return count([(r,p) for r,p in events if r['event_type']=='resume_prepared'],lambda r,p:r['source_table']+':'+r['source_record_id'])
    def covers(events):return count([(r,p) for r,p in events if r['event_type']=='cover_letter_generated'],lambda r,p:r['source_table']+':'+r['source_record_id'])
    def local_apps(events):return count([(r,p) for r,p in events if r['event_type']=='application_locally_prepared'],lambda r,p:'job:'+str(r.get('job_id')) if r.get('job_id') else r.get('evidence_key'))
    def submitted(events):return count([(r,p) for r,p in events if r['event_type'] in cumulative.SUBMISSION_TYPES],lambda r,p:r.get('evidence_key'))
    def activity(kind,events):return count([(r,p) for r,p in events if r['event_type']=='employer_activity' and p.get('activity_type')==kind and not p.get('voided') and not p.get('is_planned')],lambda r,p:p.get('activity_id') or r['event_id'])
    metrics=lambda events:{'jobs_discovered':jobs(events),'resumes_prepared':resumes(events),'cover_letters_generated':covers(events),'applications_locally_prepared':local_apps(events),'applications_submitted':submitted(events),'employer_responses':activity('employer_response',events),'interviews':activity('interview',events)}
    return metrics(period),metrics(allfacts)


def _attachments(db, report_row):
    # Verify the immutable period PDF and the current ledger-derived master workbook before SMTP.
    pdf=Path(report_row['pdf_path']).resolve()
    if not pdf.is_relative_to(weekly.REPORT_DIR.resolve()) or not pdf.is_file():raise ReportDeliveryError('WEEKLY_PDF_MISSING')
    pdf_bytes=pdf.read_bytes()
    if not pdf_bytes.startswith(b'%PDF-') or b'%%EOF' not in pdf_bytes[-4096:] or sha(pdf_bytes)!=report_row['pdf_sha256']:
        raise ReportDeliveryError('WEEKLY_PDF_VALIDATION_FAILED')
    try:
        from pypdf import PdfReader
        reader=PdfReader(str(pdf),strict=True)
        if not reader.pages or reader.is_encrypted:raise ValueError()
    except Exception:raise ReportDeliveryError('WEEKLY_PDF_VALIDATION_FAILED') from None
    master=(cumulative.MASTER_DIR/cumulative.MASTER_NAME).resolve()
    if not master.is_relative_to(cumulative.MASTER_DIR.resolve()) or not master.is_file():raise ReportDeliveryError('MASTER_WORKBOOK_MISSING')
    latest=db.execute(text(f'SELECT workbook_sha256 FROM {cumulative.RUNS} ORDER BY id DESC LIMIT 1')).scalar() if inspect(db).has_table(cumulative.RUNS) else None
    xlsx_bytes=master.read_bytes()
    if not latest or sha(xlsx_bytes)!=latest:raise ReportDeliveryError('MASTER_WORKBOOK_CHECKSUM_FAILED')
    try:
        with zipfile.ZipFile(master) as archive:
            if archive.testzip() is not None:raise ValueError()
            names=archive.read('xl/workbook.xml').decode('utf-8')
            required=('Job Search History','Applications Submitted','Resumes and Cover Letters','Interviews and Responses','Weekly Summary','Audit History')
            if any(f'name="{item}"' not in names for item in required):raise ValueError()
    except (OSError,KeyError,ValueError,zipfile.BadZipFile):raise ReportDeliveryError('MASTER_WORKBOOK_VALIDATION_FAILED') from None
    return [(master.name,'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',xlsx_bytes,sha(xlsx_bytes)),
            (pdf.name,'application/pdf',pdf_bytes,sha(pdf_bytes))]


def _message(start,end,reporting,cumulative_totals,attachments,message_id,sender):
    subject=f'MUSC Job Search Evidence — Weekly Report — {end}'
    labels=(('jobs_discovered','Jobs discovered'),('resumes_prepared','Resumes prepared'),
            ('cover_letters_generated','Cover letters generated'),
            ('applications_locally_prepared','Applications locally prepared — not submitted'),
            ('applications_submitted','Verified submitted applications'),
            ('employer_responses','Employer responses recorded'),('interviews','Interviews recorded'))
    def rows(values):
        return ''.join(f'<tr><th style="text-align:left;padding:5px 10px">{label}</th><td style="padding:5px 10px">{values[key]}</td></tr>' for key,label in labels)
    html=(f'<html><body style="font:15px Arial,sans-serif;color:#253041"><h1>MUSC Job Search Evidence</h1>'
          f'<p>Reporting period: <strong>{start} – {end}</strong> (Monday–Sunday, Eastern).</p>'
          f'<h2>This reporting period</h2><table>{rows(reporting)}</table>'
          f'<h2>Cumulative local records</h2><table>{rows(cumulative_totals)}</table>'
          '<p>Locally prepared applications are distinct from verified submitted applications. Only explicit local submission evidence is counted; preparation and readiness do not establish submission or employer receipt.</p>'
          '<p>Generated from locally recorded job-search activity. These records are not independently verified employer records and make no legal conclusion.</p>'
          '<p>Attachments: the current cumulative master workbook and the PDF for this reporting period.</p></body></html>')
    period_lines='\n'.join(f'{label}: {reporting[key]}' for key,label in labels)
    total_lines='\n'.join(f'{label}: {cumulative_totals[key]}' for key,label in labels)
    plain=(f'MUSC Job Search Evidence\nReporting period: {start} – {end} (Monday–Sunday, Eastern)\n\n'
           f'THIS REPORTING PERIOD\n{period_lines}\n\nCUMULATIVE LOCAL RECORDS\n{total_lines}\n\n'
           'Locally prepared applications are not submitted applications. Only explicit local submission evidence is counted; preparation and readiness do not establish submission or employer receipt.\n\n'
           'Generated from locally recorded activity; not independently verified employer records. No legal conclusion is made.\n')
    message=EmailMessage();message['From']=sender;message['To']=RECIPIENT;message['Subject']=subject;message['Message-ID']=message_id;message['Date']=format_datetime(datetime.now(timezone.utc))
    message.set_content(plain);message.add_alternative(html,subtype='html')
    for filename,mime,data,_ in attachments:
        maintype,subtype=mime.split('/',1);message.add_attachment(data,maintype=maintype,subtype=subtype,filename=filename)
    return message


def history(db_engine=None,limit=50):
    target=db_engine or engine
    if not inspect(target).has_table(DELIVERIES):return []
    with target.connect() as db:
        rows=db.execute(text(f'''SELECT d.*,r.start_date,r.end_date,r.pdf_path FROM {DELIVERIES} d
          LEFT JOIN weekly_report_exports r ON r.id=d.report_id ORDER BY d.id DESC LIMIT :limit'''),{'limit':max(1,min(int(limit),200))}).mappings()
        result=[]
        for row in rows:
            item=dict(row)
            try:item['attachments']=json.loads(item.get('attachments_json') or '[]')
            except (TypeError,ValueError):item['attachments']=[]
            item['attachment_status']='Validated: '+', '.join(x.get('filename','attachment') for x in item['attachments']) if len(item['attachments'])==2 and all(x.get('validated') for x in item['attachments']) else 'Not yet validated'
            result.append(item)
        return result


def deliver_report(report_id, db_engine=None, *, automatic=False, retry=False, backup=None):
    if not RECIPIENT:raise ReportDeliveryError('ATTORNEY_RECIPIENT_NOT_CONFIGURED')
    target=db_engine or engine
    if target is not daily_reports.engine:
        # Isolated-test databases must never reach real credentials or network transport.
        raise ReportDeliveryError('NONCANONICAL_DATABASE_EMAIL_DISABLED')
    migrate(target,backup)
    with exclusive_lock('attorney_report_email.lock') as acquired:
        if not acquired:raise ReportDeliveryError('ANOTHER_REPORT_EMAIL_IS_ACTIVE')
        with target.begin() as db:
            db.exec_driver_sql('BEGIN IMMEDIATE')
            report=db.execute(text('SELECT * FROM weekly_report_exports WHERE id=:id'),{'id':report_id}).mappings().first()
            if not report:raise ReportDeliveryError('WEEKLY_REPORT_NOT_FOUND')
            report=dict(report);period=f'attorney:{report["start_date"]}:{report["end_date"]}'
            existing=db.execute(text(f'SELECT * FROM {DELIVERIES} WHERE period_key=:key'),{'key':period}).mappings().first()
            if existing:
                existing=dict(existing)
                if existing['state']=='sent':return existing['id'],'sent'
                if existing['state'] in ('sending','uncertain'):
                    if existing['state']=='sending':_set_state(db,existing['id'],'uncertain','INTERRUPTED_SEND_REQUIRES_REVIEW')
                    return existing['id'],'uncertain'
                if existing['state']=='failed' and not retry:return existing['id'],'failed'
                if existing['state']=='retryable' and not (retry or automatic):return existing['id'],'retryable'
                delivery_id=existing['id'];message_id=existing['message_id'];report_id=existing['report_id']
                if retry and existing['state'] in ('failed','retryable'):
                    db.execute(text(f"UPDATE {DELIVERIES} SET state='pending',updated_at=:at,error_code=NULL WHERE id=:id"),{'id':delivery_id,'at':stamp()})
                    _attempt(db,delivery_id,'manual_retry_requested',None,None,'[]')
                report=dict(db.execute(text('SELECT * FROM weekly_report_exports WHERE id=:id'),{'id':report_id}).mappings().one())
            else:
                generated=stamp(); message_id=f'<{hashlib.sha256(period.encode()).hexdigest()[:32]}@{RECIPIENT.rsplit("@",1)[1]}>'
                delivery_id=db.execute(text(f'''INSERT INTO {DELIVERIES}(period_key,reporting_start,reporting_end,report_id,state,recipient,attachments_json,message_id,created_at,updated_at)
                    VALUES(:key,:start,:end,:report,'pending',:recipient,'[]',:message,:at,:at)'''),{'key':period,'start':report['start_date'],'end':report['end_date'],'report':report_id,'recipient':RECIPIENT,'message':message_id,'at':generated}).lastrowid
        try:
            config,password,fingerprint=smtp_delivery.load_config()
            if not config.get('delivery_enabled') or not smtp_delivery.tested(fingerprint):
                raise ReportDeliveryError('EXISTING_DAILY_SMTP_GATE_DISABLED_OR_UNTESTED')
            with target.connect() as db:attachments=_attachments(db,report)
            attachment_meta=[{'filename':name,'mime_type':mime,'sha256':digest,'validated':True} for name,mime,_,digest in attachments]
            message=_message(report['start_date'],report['end_date'],*_summary_for_report(target,report),attachments,message_id,config['sender'])
            with target.begin() as db:
                db.exec_driver_sql('BEGIN IMMEDIATE')
                row=db.execute(text(f'SELECT state FROM {DELIVERIES} WHERE id=:id'),{'id':delivery_id}).scalar_one()
                if row!='pending':return delivery_id,row
                db.execute(text(f"UPDATE {DELIVERIES} SET state='sending',config_fingerprint=:fp,attachments_json=:attachments,updated_at=:at WHERE id=:id"),{'id':delivery_id,'fp':fingerprint,'attachments':json.dumps(attachment_meta),'at':stamp()})
                _attempt(db,delivery_id,'sending',None,fingerprint,json.dumps(attachment_meta))
            try:
                smtp_delivery.transport(message,config,password)
            except smtp_delivery.DeliveryError as exc:
                state='uncertain' if exc.uncertain else 'retryable' if exc.retryable else 'failed'
                with target.begin() as db:
                    _set_state(db,delivery_id,state,exc.code)
                    _attempt(db,delivery_id,state,exc.code,fingerprint,json.dumps(attachment_meta))
                return delivery_id,state
            except Exception:
                with target.begin() as db:
                    _set_state(db,delivery_id,'uncertain','UNEXPECTED_SEND_ERROR_REQUIRES_REVIEW')
                    _attempt(db,delivery_id,'uncertain','UNEXPECTED_SEND_ERROR_REQUIRES_REVIEW',fingerprint,json.dumps(attachment_meta))
                return delivery_id,'uncertain'
            with target.begin() as db:
                _set_state(db,delivery_id,'sent',None)
                _attempt(db,delivery_id,'sent',None,fingerprint,json.dumps(attachment_meta))
            return delivery_id,'sent'
        except ReportDeliveryError as exc:
            code=str(exc)
        except smtp_delivery.ConfigurationError:
            code='EXISTING_DAILY_SMTP_CONFIGURATION_UNAVAILABLE'
        except Exception:
            code='WEEKLY_ATTACHMENT_OR_DELIVERY_PREPARATION_FAILED'
        with target.begin() as db:
            _set_state(db,delivery_id,'failed',code)
            _attempt(db,delivery_id,'failed',code,None,'[]')
        return delivery_id,'failed'


def _summary_for_report(target,report):
    with target.connect() as db:
        reporting,total=_summary(db,report['start_date'],report['end_date'])
    return reporting,total


def _set_state(db,delivery_id,state,code):
    db.execute(text(f'''UPDATE {DELIVERIES} SET state=:state,error_code=:code,updated_at=:at,
      sent_at=CASE WHEN :state='sent' THEN :at ELSE sent_at END WHERE id=:id'''),{'state':state,'code':code,'at':stamp(),'id':delivery_id})


def _attempt(db,delivery_id,state,code,fingerprint,attachments):
    db.execute(text(f'INSERT INTO {ATTEMPTS}(delivery_id,occurred_at,state,error_code,config_fingerprint,attachments_json) VALUES(:id,:at,:state,:code,:fp,:attachments)'),
       {'id':delivery_id,'at':stamp(),'state':state,'code':code,'fp':fingerprint,'attachments':attachments})
