"""Authenticated TLS SMTP with durable at-most-once claims and sanitized errors.

A DATA-stage disconnect is ambiguous and is NEVER automatically retried.
A crash after a persisted 'sending' claim is also held for operator review.
"""
from datetime import datetime,timezone,time as local_time
from email.message import EmailMessage
from email.policy import SMTP as SMTP_POLICY
from email.utils import parseaddr
from pathlib import Path
import sys,shutil
import argparse,getpass,hashlib,json,os,re,smtplib,socket,ssl,stat,subprocess,time,uuid
from sqlalchemy import inspect,text
from app import daily_email_reports as reports
from app.workload_lock import exclusive_lock

CONFIG=reports.ROOT/'config/daily_email.json'
PASSWORD=reports.ROOT/'config/smtp_password'

class ConfigurationError(ValueError):pass
class DeliveryError(Exception):
    def __init__(self,code,retryable=False,uncertain=False):
        self.code=code;self.retryable=retryable;self.uncertain=uncertain
        super().__init__(code)  # Never include a provider response, password or raw exception.


def private_file(path):
    path=Path(path)
    if path.is_symlink():raise ConfigurationError('Credential/config files must not be symlinks')
    try:info=path.stat()
    except OSError:raise ConfigurationError('Email configuration or password file is missing') from None
    if not stat.S_ISREG(info.st_mode) or info.st_uid!=os.getuid() or stat.S_IMODE(info.st_mode)&0o077:raise ConfigurationError('Email configuration and password must be owned by this user with mode 0600')
    return path


def normalize_password(host,password):
    """Remove Gmail's visual app-password separators; preserve other providers' secrets."""
    if host.casefold()=='smtp.gmail.com':
        compact=password.replace(' ','')
        if re.fullmatch(r'[A-Za-z]{16}',compact):return compact
        if any(character.isspace() for character in password):
            raise ConfigurationError('Gmail App Password format is invalid; reconfigure using the hidden local prompt')
    return password


def authenticate(client,config,password):
    """One Gmail AUTH mechanism, without smtplib.login's fallback attempts."""
    password=normalize_password(config['host'],password)
    if config['host'].casefold()!='smtp.gmail.com':return client.login(config['username'],password)
    if 'PLAIN' not in client.esmtp_features.get('auth','').split():
        raise smtplib.SMTPNotSupportedError('Gmail AUTH PLAIN was not advertised over TLS')
    client.user=config['username'];client.password=password
    return client.auth('PLAIN',client.auth_plain,initial_response_ok=True)


def load_config(config_path=None,password_path=None):
    path=private_file(config_path if config_path is not None else CONFIG)
    try:config=json.loads(path.read_text())
    except (ValueError,OSError):raise ConfigurationError('Invalid email configuration JSON') from None
    if not isinstance(config,dict) or set(config)-{'host','port','tls','username','sender','delivery_enabled'}:raise ConfigurationError('Unsupported email configuration fields')
    for field in ('host','username','sender'):
        if not isinstance(config.get(field),str) or not config[field] or any(ord(c)<32 for c in config[field]):raise ConfigurationError('Missing or invalid SMTP configuration')
    sender=config['sender']
    if parseaddr(sender)[1]!=sender or not re.fullmatch(r'[^\s<>@]+@[^\s<>@]+\.[^\s<>@]+',sender):raise ConfigurationError('Sender must be a plain email address')
    if config.get('tls') not in ('ssl','starttls') or config.get('port') not in (465,587):raise ConfigurationError('Use authenticated TLS SMTP on port 465 or 587')
    if (config['tls'],config['port']) not in (('ssl',465),('starttls',587)):raise ConfigurationError('TLS mode and SMTP port disagree')
    if type(config.get('delivery_enabled',False)) is not bool:raise ConfigurationError('delivery_enabled must be true or false')
    password_path=private_file(password_path if password_path is not None else PASSWORD)
    try:password=password_path.read_text().strip()
    except OSError:raise ConfigurationError('Password file cannot be read') from None
    if not password or '\n' in password or '\r' in password:raise ConfigurationError('Password file must contain one nonempty secret')
    info=password_path.stat()
    # Bind authorization to the private credential file revision, without storing a secret/hash of it.
    fingerprint=hashlib.sha256((json.dumps({k:v for k,v in config.items() if k!='delivery_enabled'},sort_keys=True)+f'|{info.st_ino}|{info.st_mtime_ns}|{info.st_size}').encode()).hexdigest()
    return config,normalize_password(config['host'],password),fingerprint


def delivery_history(connection=None):
    def read(db):
        if not inspect(db).has_table('daily_email_deliveries'):return []
        return [dict(row) for row in db.execute(text('SELECT * FROM daily_email_deliveries ORDER BY id DESC LIMIT 30')).mappings()]
    if connection is not None:return read(connection.connection() if hasattr(connection,'get_bind') else connection)
    with reports.engine.connect() as db:return read(db)


def tested(fingerprint):
    with reports.engine.connect() as db:return bool(db.execute(text("SELECT id FROM daily_email_deliveries WHERE kind='test' AND state='sent' AND config_fingerprint=:fp LIMIT 1"),{'fp':fingerprint}).scalar())


def authentication_error_code(exc):
    """Keep only numeric status and fixed known support identifiers, never raw replies."""
    numeric=exc.smtp_code if isinstance(exc.smtp_code,int) and 100<=exc.smtp_code<=599 else 'UNKNOWN'
    code='SMTP_AUTHENTICATION_FAILED_'+str(numeric)
    raw=exc.smtp_error
    if not isinstance(raw,bytes):return code
    raw=raw[:4096]
    enhanced=re.search(rb'(?<![A-Za-z0-9.])([245]\.[0-7]\.\d{1,3})(?![A-Za-z0-9.])',raw)
    if enhanced:code+='_'+enhanced[1].decode('ascii')
    for marker,label in ((b'https://support.google.com/mail/?p=BadCredentials','GOOGLE_BAD_CREDENTIALS'),
                         (b'https://support.google.com/mail/?p=InvalidSecondFactor','GOOGLE_INVALID_SECOND_FACTOR'),
                         (b'https://support.google.com/mail/?p=WebLoginRequired','GOOGLE_WEB_LOGIN_REQUIRED'),
                         (b'https://support.google.com/accounts/answer/185833','GOOGLE_APP_PASSWORD_HELP')):
        if marker in raw:code+='_'+label;break
    return code


def transport(message,config,password):
    client=None;stage='connection'
    try:
        if config['tls']=='ssl':client=smtplib.SMTP_SSL(config['host'],config['port'],timeout=20,context=ssl.create_default_context())
        else:
            client=smtplib.SMTP(config['host'],config['port'],timeout=20)
            stage='greeting';client.ehlo()
            stage='tls';client.starttls(context=ssl.create_default_context());client.ehlo()
        stage='greeting';client.ehlo()
        stage='authentication';authenticate(client,config,password)
        stage='envelope'
        for code,_ in [client.mail(config['sender'])]:
            if code!=250:raise DeliveryError('SMTP_ENVELOPE_REJECTED_'+str(code),400<=code<500)
        recipient_address = message.get('To', '')
        if not isinstance(recipient_address, str) or parseaddr(recipient_address)[1] != recipient_address or not reports.report_recipient_config.EMAIL.fullmatch(recipient_address):
            raise DeliveryError('SMTP_RECIPIENT_MISSING_OR_INVALID')
        code,_=client.rcpt(recipient_address)
        if code not in (250,251):raise DeliveryError('SMTP_RECIPIENT_REJECTED_'+str(code),400<=code<500)
        stage='data'
        code,_=client.data(message.as_bytes(policy=SMTP_POLICY))
        if code!=250:raise DeliveryError('SMTP_DATA_REJECTED_'+str(code),400<=code<500)
        # Once DATA is acknowledged, QUIT failure cannot negate server acceptance.
    except DeliveryError:raise
    except smtplib.SMTPDataError as exc:raise DeliveryError('SMTP_DATA_REJECTED_'+str(exc.smtp_code),400<=exc.smtp_code<500) from None
    except smtplib.SMTPAuthenticationError as exc:raise DeliveryError(authentication_error_code(exc)) from None
    except ssl.SSLCertVerificationError:raise DeliveryError('TLS_CERTIFICATE_REJECTED') from None
    except socket.gaierror:raise DeliveryError('SMTP_DNS_RESOLUTION_FAILED',retryable=True) from None
    except ssl.SSLError:
        raise DeliveryError('SMTP_ACCEPTANCE_UNCERTAIN' if stage=='data' else 'SMTP_TLS_NEGOTIATION_FAILED',uncertain=stage=='data') from None
    except (socket.timeout,TimeoutError):
        code='SMTP_ACCEPTANCE_UNCERTAIN' if stage=='data' else 'SMTP_'+stage.upper()+'_TIMEOUT'
        raise DeliveryError(code,retryable=stage not in ('data','authentication'),uncertain=stage=='data') from None
    except (smtplib.SMTPServerDisconnected,ConnectionError,OSError) as exc:
        if stage=='data':raise DeliveryError('SMTP_ACCEPTANCE_UNCERTAIN',uncertain=True) from None
        if stage=='authentication':raise DeliveryError('SMTP_AUTHENTICATION_DISCONNECTED') from None
        if isinstance(exc,ConnectionRefusedError):code='SMTP_TCP_CONNECTION_REFUSED'
        elif isinstance(exc,smtplib.SMTPServerDisconnected):code='SMTP_'+stage.upper()+'_DISCONNECTED'
        else:code='SMTP_'+stage.upper()+'_NETWORK_ERROR'
        raise DeliveryError(code,retryable=True) from None
    except smtplib.SMTPResponseException as exc:raise DeliveryError('SMTP_REJECTED_'+str(exc.smtp_code),400<=exc.smtp_code<500) from None
    except smtplib.SMTPException:raise DeliveryError('SMTP_PROTOCOL_ERROR',uncertain=stage=='data') from None
    finally:
        if client:
            try:client.quit()
            except Exception:
                try:client.close()
                except Exception:pass


def record_state(id,state,error_code=None):
    stamp=reports.now().isoformat()
    with reports.engine.begin() as db:
        db.execute(text('UPDATE daily_email_deliveries SET state=:state,error_code=:error,updated_at=:stamp,sent_at=CASE WHEN :state=\'sent\' THEN :stamp ELSE sent_at END WHERE id=:id'),dict(id=id,state=state,error=error_code,stamp=stamp))
        db.execute(text('INSERT INTO daily_email_attempts(delivery_id,occurred_at,state,error_code) VALUES(:id,:stamp,:state,:error)'),dict(id=id,state=state,error=error_code,stamp=stamp))


def send_report(report_id,kind='daily',confirmed_test=False):
    if not reports.RECIPIENT:raise ConfigurationError('Report recipient is not configured')
    if kind not in ('daily','test'):raise ValueError('Invalid send kind')
    if kind=='test' and not confirmed_test:raise ConfigurationError('An explicit test confirmation is required')
    reports.migrate();config,password,fingerprint=load_config()
    if kind=='daily' and (not config.get('delivery_enabled') or not tested(fingerprint)):raise ConfigurationError('Daily delivery is disabled until this configuration passes an explicitly authorized test and is enabled')
    # One lock covers dashboard, timer and retries. No test can race a daily send.
    with exclusive_lock('daily_email_send.lock') as acquired:
        if not acquired:raise ConfigurationError('Another email send is in progress')
        snapshot=json.loads(reports.artifact(report_id,'snapshot').read_text())
        if kind=='daily' and snapshot['day']!=reports.now().astimezone(reports.TZ).date().isoformat():raise ConfigurationError('Scheduled delivery cannot send a stale report as today')
        key=('daily:'+snapshot['day']) if kind=='daily' else 'test:'+str(report_id)+':'+fingerprint
        with reports.engine.begin() as db:
            db.exec_driver_sql('BEGIN IMMEDIATE')
            existing=db.execute(text('SELECT * FROM daily_email_deliveries WHERE period_key=:key'),{'key':key}).mappings().first()
            if existing:
                id=existing['id'];state=existing['state'];report_id=existing['report_id']
            else:
                stamp=reports.now().isoformat();message_id='<'+uuid.uuid4().hex+'@'+config['sender'].rsplit('@',1)[1]+'>'
                id=db.execute(text('''INSERT INTO daily_email_deliveries(period_key,kind,report_id,state,message_id,config_fingerprint,created_at,updated_at)
                    VALUES(:key,:kind,:report,'pending',:message,:fp,:stamp,:stamp)'''),dict(key=key,kind=kind,report=report_id,message=message_id,fp=fingerprint,stamp=stamp)).lastrowid
                state='pending'
        if existing and existing['config_fingerprint']!=fingerprint:raise ConfigurationError('An existing delivery belongs to a different credential configuration; review before sending')
        if state=='sending':record_state(id,'uncertain','INTERRUPTED_SEND_REQUIRES_REVIEW');return id,'uncertain'
        if state in ('sent','uncertain','failed'):return id,state
        # A retry always uses the ORIGINAL immutable report and Message-ID.
        with reports.engine.connect() as db:delivery=dict(db.execute(text('SELECT * FROM daily_email_deliveries WHERE id=:id'),{'id':id}).mappings().one())
        snapshot=json.loads(reports.artifact(report_id,'snapshot').read_text())
        message=EmailMessage();message['From']=config['sender'];message['To']=reports.RECIPIENT
        message['Subject']=('[TEST] ' if kind=='test' else '')+snapshot['subject'];message['Message-ID']=delivery['message_id']
        from email.utils import format_datetime
        message['Date']=format_datetime(datetime.now(timezone.utc))
        message.set_content(reports.artifact(report_id,'text').read_text());message.add_alternative(reports.artifact(report_id,'html').read_text(),subtype='html')
        for attempt in range(3):
            record_state(id,'sending')
            try:transport(message,config,password)
            except DeliveryError as exc:
                state='uncertain' if exc.uncertain else 'retryable' if exc.retryable else 'failed'
                record_state(id,state,exc.code)
                if state=='retryable' and attempt<2:time.sleep(1+attempt);continue
                return id,state
            except Exception:
                # Unexpected exceptions can occur after DATA. Fail closed without logging details.
                record_state(id,'uncertain','UNEXPECTED_SEND_ERROR_REQUIRES_REVIEW');return id,'uncertain'
            record_state(id,'sent');return id,'sent'


def dashboard_status(connection=None,check_timer=True):
    config_status='Not configured; delivery disabled';enabled=False;successful_test=False
    try:
        config,_,fingerprint=load_config();successful_test=tested(fingerprint) if inspect(reports.engine).has_table('daily_email_schema') else False
        enabled=config.get('delivery_enabled',False) and successful_test
        config_status='Configured; test passed; daily delivery enabled' if enabled else 'Configured; daily delivery disabled (successful test and explicit enablement required)'
    except ConfigurationError as exc:config_status=str(exc)+'; delivery disabled'
    rows=delivery_history(connection)
    last_success=next((row['sent_at'] for row in rows if row['state']=='sent'),None)
    if connection is None and inspect(reports.engine).has_table('daily_email_deliveries'):
        with reports.engine.connect() as db:last_success=db.execute(text("SELECT MAX(sent_at) FROM daily_email_deliveries WHERE state='sent'")).scalar()
    elif connection is not None:
        bind=connection.connection() if hasattr(connection,'get_bind') else connection
        if inspect(bind).has_table('daily_email_deliveries'):last_success=bind.execute(text("SELECT MAX(sent_at) FROM daily_email_deliveries WHERE state='sent'")).scalar()
    next_send='Disabled — configured for 09:15 Eastern daily; no automatic email will be sent'
    if check_timer:
        try:
            values=subprocess.run(['systemctl','--user','show','ai-job-agent-daily-email.timer','-p','ActiveState','-p','NextElapseUSecRealtime'],capture_output=True,text=True,timeout=3).stdout
            if 'ActiveState=active' in values:next_send=next((line.split('=',1)[1] for line in values.splitlines() if line.startswith('NextElapseUSecRealtime=')),'Unknown')+(' (delivery gate disabled)' if not enabled else '')
        except (OSError,subprocess.SubprocessError):next_send='Timer status unavailable'
    errors=[]
    def recent_errors(db):
        if not inspect(db).has_table('daily_email_attempts'):return []
        return [dict(row) for row in db.execute(text("SELECT delivery_id,occurred_at,error_code FROM daily_email_attempts WHERE error_code IS NOT NULL ORDER BY id DESC LIMIT 20")).mappings()]
    if connection is None:
        with reports.engine.connect() as db:errors=recent_errors(db)
    else:errors=recent_errors(connection.connection() if hasattr(connection,'get_bind') else connection)
    return dict(configuration=config_status,enabled=enabled,tested=successful_test,history=rows,last_success=last_success,next_send=next_send,errors=errors)


def write_private(path,content):
    descriptor=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
    with os.fdopen(descriptor,'w') as handle:handle.write(content)


def configure(replace=False):
    existing=CONFIG.exists() or PASSWORD.exists() or CONFIG.is_symlink() or PASSWORD.is_symlink()
    if existing and not replace:
        raise ConfigurationError('Saved SMTP configuration already exists. To replace it securely, run --configure --replace. Existing credentials were preserved.')
    if not sys.stdin.isatty() or not sys.stderr.isatty():
        raise ConfigurationError('Run the configuration helper in your local interactive terminal; hidden password entry is required.')
    # Validate current files before accepting replacement. No secret values are printed.
    for path in (CONFIG,PASSWORD):
        if path.exists() or path.is_symlink():private_file(path)
    host=input('SMTP host [smtp.gmail.com]: ').strip() or 'smtp.gmail.com'
    sender=input('Sender email address: ').strip();username=input('SMTP username [sender]: ').strip() or sender
    mode=input('TLS mode [ssl] (ssl=465, starttls=587): ').strip() or 'ssl'
    if mode not in ('ssl','starttls'):raise ConfigurationError('Choose ssl or starttls; existing credentials were preserved')
    # Treat getpass echo fallback as an error rather than accepting visible input.
    import warnings
    with warnings.catch_warnings():
        warnings.simplefilter('error',getpass.GetPassWarning)
        try:secret=getpass.getpass('SMTP app password (hidden; never use a Gmail account password): ').strip()
        except getpass.GetPassWarning:raise ConfigurationError('Hidden password input unavailable; use a local Linux Mint terminal') from None
    secret=normalize_password(host,secret)
    config=dict(host=host,port=465 if mode=='ssl' else 587,tls=mode,username=username,sender=sender,delivery_enabled=False)
    CONFIG.parent.mkdir(mode=0o700,parents=True,exist_ok=True);CONFIG.parent.chmod(0o700)
    stage=CONFIG.parent/('.smtp_setup_'+uuid.uuid4().hex);stage.mkdir(mode=0o700)
    staged_config=stage/CONFIG.name;staged_password=stage/PASSWORD.name
    backup=None;changed=[]
    try:
        write_private(staged_config,json.dumps(config,indent=2));write_private(staged_password,secret)
        load_config(staged_config,staged_password)  # Local validation only; never connects to SMTP.
        with exclusive_lock('daily_email_send.lock') as acquired:
            if not acquired:raise ConfigurationError('An email task is active; try configuration again after it finishes')
            # Recheck existence under the same lock used by sends.
            if not replace and (CONFIG.exists() or PASSWORD.exists()):raise ConfigurationError('Configuration appeared during setup; use --configure --replace')
            old_paths=[path for path in (CONFIG,PASSWORD) if path.exists() or path.is_symlink()]
            for path in old_paths:private_file(path)
            if old_paths:
                backup=CONFIG.parent/'credential_backups'/('smtp_'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S_%fZ')+'_'+uuid.uuid4().hex[:8])
                backup.parent.mkdir(mode=0o700,exist_ok=True);backup.parent.chmod(0o700);backup.mkdir(mode=0o700)
                for path in old_paths:
                    shutil.copy2(path,backup/path.name);(backup/path.name).chmod(0o600)
            try:
                staged_password.replace(PASSWORD);changed.append(PASSWORD)
                staged_config.replace(CONFIG);changed.append(CONFIG)
            except OSError:
                for path in reversed(changed):
                    if path in old_paths:
                        restored=stage/('restore_'+path.name);shutil.copy2(backup/path.name,restored);restored.replace(path)
                    else:path.unlink(missing_ok=True)
                raise ConfigurationError('Configuration write failed; original credentials were restored') from None
    finally:
        shutil.rmtree(stage,ignore_errors=True)
    print('Private configuration saved. Delivery remains disabled. No authentication or email was attempted.')
    if backup:print('Previous configuration retained in an owner-only backup under config/credential_backups/.')
    print('Use the dashboard’s deliberate Send Test Email action only when you are ready to authorize a test.')


def main():
    parser=argparse.ArgumentParser(description='Private daily report email; no employer applications')
    modes=parser.add_mutually_exclusive_group()
    for flag in ('--configure','--enable-delivery','--disable-delivery','--scheduled','--preview'):modes.add_argument(flag,action='store_true')
    parser.add_argument('--replace',action='store_true',help='Securely replace existing credentials; requires --configure')
    args=parser.parse_args()
    if args.replace and not args.configure:parser.error('--replace requires --configure')
    try:
        if args.configure:
            try:configure(replace=args.replace)
            except ConfigurationError as exc:
                print('SMTP setup: '+str(exc));raise SystemExit(2)
            return
        if args.scheduled and reports.now().astimezone(reports.TZ).time()<local_time(9,15):
            print('Missed trigger deferred: today’s 09:15 Eastern report is not due yet. No email sent.')
            return
        reports.migrate()
        if args.enable_delivery or args.disable_delivery:
            config,_,fingerprint=load_config()
            if args.enable_delivery and not tested(fingerprint):raise ConfigurationError('A successful explicitly initiated test using these credentials is required')
            config['delivery_enabled']=bool(args.enable_delivery)
            # Secure atomic replacement; do not weaken existing permissions.
            temporary=CONFIG.with_name('.daily_email_'+uuid.uuid4().hex+'.tmp')
            descriptor=os.open(temporary,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
            with os.fdopen(descriptor,'w') as handle:json.dump(config,handle,indent=2)
            temporary.replace(CONFIG);print('Daily delivery gate '+('enabled' if config['delivery_enabled'] else 'disabled'));return
        report_id=reports.generate();print(f'Daily email report #{report_id} generated locally.')
        if args.scheduled:
            id,state=send_report(report_id);print(f'Delivery #{id}: {state}')
            if state!='sent':raise SystemExit(1)
        else:print('Preview only; no email sent.')
    except ConfigurationError:
        # No credential or provider diagnostic content reaches journald.
        print('Delivery disabled or configuration invalid. Review local configuration and dashboard; no automatic email sent.')
        raise SystemExit(2)

if __name__=='__main__':main()
