"""Conservative capture of unknown, required form prompts during offline preparation.

Only human-visible prompt labels are eligible. No values, option lists, IDs, names,
account data, or authentication prompts are persisted. Ambiguity fails closed.
"""
import re
from app.application_browser.profile import SENSITIVE

BLOCKED = re.compile(r'password|passcode|otp|one.time|two.factor|multi.factor|captcha|security question|verification|sign.in|log.in|account|payment|credit|bank|passport|license|ssn|social security|date of birth|birthdate|address|phone|email|contact|medical|health|salary|compensation|work authorization|sponsor|visa|relocat|background|criminal|legal|disclos|consent|certif|attest|signature|agree|privacy|demograph|race|ethnic|gender|disabil|veteran|citizen|nationality|marital|age|religion|sexual',re.I)
PII = re.compile(r'@|https?://|www\.|\b\d{3}[-. ]?\d{2}[-. ]?\d{4}\b|\b\d{3}[-. ]?\d{3}[-. ]?\d{4}\b|\b(?:\d[ -]*?){8,}\b',re.I)


def safe_prompt(field):
    if not isinstance(field,dict) or not field.get('required'):
        return None
    if field.get('type') in ('password','hidden','checkbox','radio','file','submit','button','reset'):
        return None
    # Reject unsafe context even if the displayed label looks harmless.
    context=' '.join(str(field.get(k,'') or '') for k in ('label','question','name','id','autocomplete'))
    if SENSITIVE.search(context) or BLOCKED.search(context) or PII.search(context):
        return None
    label=str(field.get('question') or field.get('label') or '').strip()
    if any(ord(c)<32 for c in label):return None
    label=re.sub(r'\s+',' ',label)
    if not (12<=len(label)<=180) or len(label.split())<3 or any(ord(c)<32 for c in label):
        return None
    if not re.fullmatch(r"[\w\s,.:;?!()'’/\-]+",label,re.UNICODE):
        return None
    return label


def issue_for(field,key,reason):
    issue={'field':key or 'control_'+str(field['index']),'reason':reason or 'Manual review required'}
    if key is None:
        prompt=safe_prompt(field)
        if prompt:issue['review_prompt']=prompt
    return issue
