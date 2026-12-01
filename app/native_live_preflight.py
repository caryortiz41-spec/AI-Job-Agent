"""Fresh, anonymous transport proof before a one-time native employer attempt.

This preflight reads public HTML only. It never loads candidate values,
cookies, attachments, or issues POST requests.
"""
from urllib.parse import urlsplit
from app.application_browser.inspection_security import SafeReader,URLPolicy,InspectionStopped
from app.native_form_capability import analyze

ALLOWED_HOSTS=frozenset(('boards.greenhouse.io','job-boards.greenhouse.io',
    'boards.eu.greenhouse.io','jobs.lever.co','jobs.eu.lever.co'))

def verify(url,reader_factory=SafeReader):
    from app.application_browser.engine import safe_url
    safe_url(url)
    if urlsplit(url).hostname not in ALLOWED_HOSTS:
        raise ValueError('Live submission host is not supported')
    try:
        status,headers,body=reader_factory(URLPolicy(),deadline_seconds=20,min_interval=1).get(url)
        result=analyze(url,status,headers,body)
    except InspectionStopped:
        raise ValueError('Public native-form preflight could not be verified') from None
    if not result.get('native_post_supported'):
        raise ValueError('Employer posting does not expose a supported native POST form; use manual application')
    return {'native_post_supported':True,'classification':result['classification']}
