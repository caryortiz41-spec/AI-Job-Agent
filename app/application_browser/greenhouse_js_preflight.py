"""Anonymous live Greenhouse JS form capability probe, strictly GET-only.

No applicant data is read or entered, no application state is changed.
"""
from urllib.parse import urlsplit
from app.application_browser.engine import safe_url,inspect_fields,blockers
from app.application_browser.profile import field_key,SENSITIVE,ASSERTION_KEYS
from app.application_browser.greenhouse_js_submission import REAL_HOSTS,PUBLIC_RESOURCES,REQUIRED_ID,ALLOWED,custom_required_safe
from app.application_browser.engine import BROWSER_PATH

def widget_internal_counts(fields):
    """Count only anonymous, observed select-shell inputs. Never authorize skipping."""
    return sum(bool(x.get('select_shell_internal')) and not x.get('id') and not x.get('name')
               and x.get('required') for x in fields)

def identified_question_structure(fields, allowed=ALLOWED):
    """Aggregate known required controls by observed DOM role, not their content.

    A combobox remains an unsupported custom selection question, and a
    textarea remains a manual written answer. Neither is filled or approved.
    """
    selected=[x for x in fields if x.get('required') and
              field_key(dict(x,mapping=''))[0] not in allowed and
              (x.get('id') or x.get('name'))]
    combobox=sum(str(x.get('dom_role') or '').casefold()=='combobox' for x in selected)
    multiline=sum(str(x.get('type') or '').casefold()=='textarea' for x in selected)
    other=len(selected)-combobox-multiline
    if other<0:other=0  # fail closed for malformed inputs
    return {'identified_custom_selection_count':combobox,
            'identified_multiline_answer_count':multiline,
            'identified_other_control_count':other}

def unmapped_required_summary(fields, allowed=ALLOWED):
    """Only emit field counts and coarse types, never labels or candidate data.

    These are manual follow-ups, not permission to fill or submit a form.
    """
    missing=[field for field in fields
             if field.get('required') and field_key(dict(field,mapping=''))[0] not in allowed]
    # One radio/checkbox choice can produce multiple required DOM inputs.
    # Count controls, not independent employer questions. Emit categories only,
    # never individual field identifiers, labels, options or entered values.
    buckets={'selection_controls':0,'text_controls':0,'file_controls':0,'other_controls':0}
    for field in missing:
        kind=str(field.get('type') or '').casefold()
        if kind in ('radio','checkbox','select-one','select-multiple'):
            bucket='selection_controls'
        elif kind in ('text','email','tel','url','number','textarea','date','month'):
            bucket='text_controls'
        elif kind=='file':bucket='file_controls'
        else:bucket='other_controls'
        buckets[bucket]+=1
    visible=sum(field.get('visible') is True for field in missing)
    # Anonymous inputs may belong to UI widgets or be independent controls.
    # Never interpret an anonymous duplicate as a duplicate question, and
    # never export raw identifiers, labels, form questions, or input values.
    identified=sum(bool(str(field.get('id') or '').strip() or
                        str(field.get('name') or '').strip()) for field in missing)
    anonymous=len(missing)-identified
    internals=widget_internal_counts(missing)
    structure=identified_question_structure(fields,allowed)
    return {'unmapped_required_count':len(missing),
            'unmapped_required_visible_count':visible,
            'unmapped_required_controls_by_type':buckets,
            'unmapped_required_identified_count':identified,
            'unmapped_required_anonymous_count':anonymous,
            'unmapped_required_select_widget_internal_count':internals,
            **structure}

def inspect_readonly_structure(form):
    """Inspect synthetic or read-only employer DOM without clicking or filling.

    Returns in-memory field metadata only; callers must not persist labels,
    employer question text, values or identifiers into compatibility reports.
    """
    fields=inspect_fields(form)
    inputs=form.locator('input:not([type="hidden"]),select,textarea')
    metadata=inputs.evaluate_all('''els=>els.map(e=>{
        const parent=e.parentElement;
        return {internal: !e.id && !e.name && e.type==='text' && e.tabIndex===-1 &&
          !!parent?.classList.contains('select-shell') && !!parent.querySelector('button'),
          role: e.getAttribute('role')||''};
    })''')
    for index, field in enumerate(fields):
        data=metadata[index] if index<len(metadata) else {}
        field['select_shell_internal']=bool(data.get('internal'))
        field['dom_role']=str(data.get('role',''))
    return fields

def verify(url):
    from playwright.sync_api import sync_playwright
    safe_url(url)
    p=urlsplit(url)
    if p.scheme!='https' or p.hostname not in REAL_HOSTS:
        raise ValueError('Official Greenhouse URL required')
    counts={'get':0,'blocked_writes':0,'blocked_tracking':0}
    with sync_playwright() as pw:
        browser=pw.chromium.launch(headless=True,args=['--disable-quic','--disable-background-networking'])
        context=browser.new_context(service_workers='block',accept_downloads=False)
        context.set_default_navigation_timeout(18000)
        def guard(route):
            req=route.request;target=urlsplit(req.url)
            if req.method=='GET' and target.scheme=='https' and target.hostname in REAL_HOSTS|PUBLIC_RESOURCES:
                counts['get']+=1;route.continue_()
            else:
                if req.method not in ('GET','HEAD'):
                    if target.hostname=='c.spl.greenhouse.io' and target.path=='/com.snowplowanalytics.snowplow/tp2':
                        counts['blocked_tracking']+=1
                    else:counts['blocked_writes']+=1
                route.abort()
        context.route('**/*',guard)
        context.route_web_socket('**/*',lambda ws:ws.close())
        page=context.new_page()
        try:
            r=page.goto(url,wait_until='domcontentloaded')
            if not r or r.status!=200:return {'supported':False,'reason':'POSTING_UNAVAILABLE','public_get_count':counts['get']}
            # Greenhouse may redirect a removed requisition to the company
            # board with ?error=true and HTTP 200. That is not a live job.
            if urlsplit(page.url).path.rstrip('/')!=p.path.rstrip('/') or 'error=true' in urlsplit(page.url).query.lower():
                return {'supported':False,'reason':'POSTING_REDIRECTED_OR_REMOVED','public_get_count':counts['get']}
            page.wait_for_timeout(600)
            if blockers(page) or page.locator('script[src*=recaptcha],script[src*=hcaptcha]').count():
                return {'supported':False,'reason':'CAPTCHA_OR_AUTHENTICATION','public_get_count':counts['get']}
            forms=page.locator('form#application-form.application--form')
            if forms.count()!=1:
                return {'supported':False,'reason':'REACT_FORM_CHANGED','public_get_count':counts['get']}
            form=forms.first
            fields=inspect_readonly_structure(form)
            required={field_key(dict(f,mapping=''))[0] for f in fields if f['required']}
            if not REQUIRED_ID<=required:
                return {'supported':False,'reason':'REQUIRED_ID_FIELDS_MISSING','public_get_count':counts['get']}
            if not required<=ALLOWED:
                return {'supported':False,'reason':'UNMAPPED_REQUIRED_FIELDS',
                        'public_get_count':counts['get'],
                        **unmapped_required_summary(fields)}
            for f in fields:
                key,_=field_key(dict(f,mapping=''))
                if f['required'] and (SENSITIVE.search(' '.join(str(f.get(k,'')) for k in ('id','name','label','question')))
                  or key in ASSERTION_KEYS or f['type'] in ('checkbox','radio','password','select-one','select-multiple')):
                    return {'supported':False,'reason':'MANUAL_DECLARATION_REQUIRED','public_get_count':counts['get']}
            ids={f['id'] for f in fields if field_key(dict(f,mapping=''))[0] in ALLOWED}
            if not custom_required_safe(form,ids,'resume' in ids):
                return {'supported':False,'reason':'REACT_CUSTOM_REQUIRED_CONTROL','public_get_count':counts['get']}
            if form.locator('button[type=submit],input[type=submit]').count()!=1:
                return {'supported':False,'reason':'AMBIGUOUS_SUBMIT','public_get_count':counts['get']}
            if counts['blocked_writes']:
                return {'supported':False,'reason':'BACKGROUND_WRITES_ON_READ','public_get_count':counts['get']}
            return {'supported':True,'reason':'SAFE_JS_FORM_CANDIDATE',
                    'required_field_names':sorted(required),
                    'public_get_count':counts['get'],'no_candidate_values_entered':True,
                    'no_employer_submission':True}
        finally:context.close();browser.close()
