"""Atomic local standing-consent policy with conservative non-negotiable limits."""
import hashlib,json,os
from datetime import datetime,timezone
from pathlib import Path
from app.application_eligibility import RULES_PATH
from app.workload_lock import exclusive_lock

AUDIT=RULES_PATH.parent/'auto_apply_consent_audit.jsonl'
PHRASE='ENABLE VERIFIED AUTO APPLY'

def digest(data):
    return hashlib.sha256(data).hexdigest()

def snapshot(path=RULES_PATH):
    data=Path(path).read_bytes()
    rules=json.loads(data)
    return {'version':digest(data),'enabled':bool(rules.get('automatic_submission_enabled',False)),
            'minimum_score':rules['minimum_match_score'],
            'salary_floor':rules['minimum_annual_salary'],
            'maximum_daily':rules['maximum_daily_applications'],
            'unknown_salary_requires_approval':rules.get('unknown_salary_requires_approval',True)}

def change(enabled,expected_version,confirmation='',*,path=RULES_PATH,audit=AUDIT):
    if enabled and confirmation!=PHRASE:
        raise ValueError('Exact standing-consent phrase is required')
    with exclusive_lock('verified_auto_apply_policy.lock') as acquired:
        if not acquired:raise ValueError('Another policy update is active')
        path=Path(path);original=path.read_bytes()
        if digest(original)!=expected_version:
            raise ValueError('Policy changed; reload before saving')
        rules=json.loads(original)
        if enabled:
            if int(rules['minimum_match_score'])<75 or int(rules['minimum_annual_salary'])<65000:
                raise ValueError('Minimum eligibility policy is below the safe baseline')
            if not 1<=int(rules['maximum_daily_applications'])<=10:
                raise ValueError('Automatic daily limit must be 1 through 10')
            if not rules.get('unknown_salary_requires_approval',False):
                raise ValueError('Unknown-salary safeguard must remain enabled')
            allowed={'IT Management','Infrastructure & Systems','IT Support',
                     'Technical Program Management','Healthcare IT','IT Service Delivery',
                     'Enterprise Applications','Technology Procurement & Vendor Management',
                     'IT Training & Enablement'}
            if not rules.get('approved_categories') or not set(rules['approved_categories'])<=allowed:
                raise ValueError('Only reviewed core IT categories may be enabled for automatic applications')
        if rules.get('automatic_submission_enabled',False)==bool(enabled):
            return snapshot(path)
        rules['automatic_submission_enabled']=bool(enabled)
        current=json.dumps(rules,indent=4,ensure_ascii=False).encode()+b'\n'
        temporary=path.with_suffix(path.suffix+'.tmp')
        try:
            temporary.write_bytes(current);temporary.chmod(0o600)
            os.replace(temporary,path)
        finally:
            if temporary.exists():temporary.unlink()
        audit=Path(audit);audit.parent.mkdir(parents=True,exist_ok=True)
        with audit.open('a',encoding='utf-8') as log:
            log.write(json.dumps({'recorded_at':datetime.now(timezone.utc).isoformat(),
                'enabled':bool(enabled),'previous_version':digest(original),
                'current_version':digest(current),'method':'Explicit local standing authorization'})+'\n')
        audit.chmod(0o600)
        return snapshot(path)
