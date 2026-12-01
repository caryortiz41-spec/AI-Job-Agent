"""Offline-only fixture probe for exact-question approved answers.

This is deliberately not imported by the application preparation pipeline.
No URL, employer navigation, submission or external resources are accepted.
"""
from html import escape
import os
from pathlib import Path
os.environ.setdefault('PLAYWRIGHT_BROWSERS_PATH',str(Path(__file__).resolve().parents[3]/'AI-Job-Agent/data/browser_runtime'))
from playwright.sync_api import sync_playwright
from app.question_answer_review import local_preparation_preview, latest, valid_prompt


def probe(engine,application_id,prompt,*,fixture_label=None,control_type="textarea",options=None,dynamic=False):
    """Fill a disposable synthetic text area, return status only, never answer text."""
    if not valid_prompt(prompt):raise ValueError('Unsafe question')
    readiness=local_preparation_preview(engine,application_id,prompt)
    if not readiness['eligible']:
        return {'filled':False,'reason':readiness['reason'],'network_requests':0,'submitted':False}
    if fixture_label is None:fixture_label=prompt
    if fixture_label != prompt:
        return {'filled':False,'reason':'Fixture question differs','network_requests':0,'submitted':False}
    record=latest(engine,application_id,prompt)
    if not record or not record['approved']:
        return {'filled':False,'reason':'Approval changed','network_requests':0,'submitted':False}
    if control_type not in ('textarea','text','select'):
        return {'filled':False,'reason':'Control type requires manual review','network_requests':0,'submitted':False}
    if dynamic and control_type=='select':
        return {'filled':False,'reason':'Dynamic selection requires manual review','network_requests':0,'submitted':False}
    if control_type=='select' and (not isinstance(options,(list,tuple)) or len(options)>20 or
        any(not isinstance(option,str) or len(option)>180 for option in options)):
        return {'filled':False,'reason':'Selection options unavailable','network_requests':0,'submitted':False}
    requests=[]
    with sync_playwright() as pw:
        browser=pw.chromium.launch(headless=True)
        try:
            context=browser.new_context(service_workers='block',accept_downloads=False)
            context.route('**/*',lambda route:(requests.append(route.request.url),route.abort()))
            page=context.new_page()
            # Synthetic form only. No page.goto, external scripts, or submit button.
            if control_type=='textarea':
                control='<textarea id="fixture-answer" required></textarea>'
            elif control_type=='text':
                control='<input id="fixture-answer" type="text" required>'
            else:
                control='<select id="fixture-answer" required><option value="">Choose</option>'+''.join(
                    '<option value="'+escape(option,quote=True)+'">'+escape(option)+'</option>'
                    for option in options)+'</select>'
            page.set_content('<html><body><label for="fixture-answer">'+escape(fixture_label)+'</label>'+control+'</body></html>')
            field=page.locator('#fixture-answer')
            if field.count()!=1 or page.locator('label[for="fixture-answer"]').inner_text()!=prompt:
                return {'filled':False,'reason':'Fixture label mismatch','network_requests':len(requests),'submitted':False}
            if dynamic:
                # Model a conditionally revealed required control in the disposable DOM.
                field.evaluate('(element)=>element.hidden=true')
                field.evaluate('(element)=>element.hidden=false')
                if not field.is_visible():
                    return {'filled':False,'reason':'Dynamic control not visible','network_requests':len(requests),'submitted':False}
            if control_type=='select':
                if options.count(record['answer'])!=1:
                    return {'filled':False,'reason':'Exact option not unique or absent','network_requests':len(requests),'submitted':False}
                field.select_option(value=record['answer'])
            else:
                field.fill(record['answer'])
            filled=field.input_value()==record['answer']
            return {'filled':filled,'reason':'Synthetic offline fixture only',
                    'network_requests':len(requests),'submitted':False}
        finally:browser.close()


def probe_multiple(engine,application_id,fields):
    """Atomic, synthetic multi-question preparation check, never employer I/O.

    Reject the entire batch if any prompt, approval, control, or option is unsafe.
    Only status/counts leave the function; no answer values are returned.
    """
    if not isinstance(fields,(list,tuple)) or not 1<=len(fields)<=10:
        return {'filled':False,'count':0,'reason':'Invalid field count','network_requests':0,'submitted':False}
    approved=[]
    seen=set()
    for field in fields:
        if not isinstance(field,dict):
            return {'filled':False,'count':0,'reason':'Invalid field','network_requests':0,'submitted':False}
        prompt=field.get('prompt')
        kind=field.get('type')
        label=field.get('label',prompt)
        options=field.get('options')
        if not valid_prompt(prompt) or prompt in seen or label!=prompt:
            return {'filled':False,'count':0,'reason':'Question mismatch or duplicate','network_requests':0,'submitted':False}
        seen.add(prompt)
        if kind not in ('text','textarea','select') or field.get('dynamic') and kind=='select':
            return {'filled':False,'count':0,'reason':'Unsupported control','network_requests':0,'submitted':False}
        readiness=local_preparation_preview(engine,application_id,prompt)
        if not readiness['eligible']:
            return {'filled':False,'count':0,'reason':'Approval or pending question missing','network_requests':0,'submitted':False}
        record=latest(engine,application_id,prompt)
        if not record or not record['approved']:
            return {'filled':False,'count':0,'reason':'Approval changed','network_requests':0,'submitted':False}
        if kind=='select' and (not isinstance(options,(list,tuple)) or len(options)>20 or
            any(not isinstance(option,str) or len(option)>180 for option in options) or
            options.count(record['answer'])!=1):
            return {'filled':False,'count':0,'reason':'No unique exact option','network_requests':0,'submitted':False}
        approved.append((prompt,kind,record['answer'],options,field.get('dynamic',False)))
    requests=[]
    with sync_playwright() as pw:
        browser=pw.chromium.launch(headless=True)
        try:
            context=browser.new_context(service_workers='block',accept_downloads=False)
            context.route('**/*',lambda route:(requests.append(route.request.url),route.abort()))
            page=context.new_page()
            html=['<html><body>']
            for i,(prompt,kind,answer,options,dynamic) in enumerate(approved):
                identifier=f'fixture-{i}'
                html.append(f'<label for="{identifier}">{escape(prompt)}</label>')
                if kind=='textarea':html.append(f'<textarea id="{identifier}" required></textarea>')
                elif kind=='text':html.append(f'<input type="text" id="{identifier}" required>')
                else:html.append(f'<select id="{identifier}" required><option value="">Choose</option>'+''.join(
                    '<option value="'+escape(option,quote=True)+'">'+escape(option)+'</option>' for option in options)+'</select>')
            html.append('</body></html>')
            page.set_content(''.join(html))
            for i,(prompt,kind,answer,options,dynamic) in enumerate(approved):
                identifier=f'fixture-{i}'
                control=page.locator('#'+identifier)
                if control.count()!=1 or page.locator(f'label[for="{identifier}"]').inner_text()!=prompt:
                    return {'filled':False,'count':0,'reason':'Rendered label mismatch','network_requests':len(requests),'submitted':False}
                if dynamic:
                    control.evaluate('(element)=>element.hidden=true')
                    control.evaluate('(element)=>element.hidden=false')
                    if not control.is_visible():
                        return {'filled':False,'count':0,'reason':'Dynamic field unavailable','network_requests':len(requests),'submitted':False}
                if kind=='select':control.select_option(value=answer)
                else:control.fill(answer)
                if control.input_value()!=answer:
                    return {'filled':False,'count':0,'reason':'Value mismatch','network_requests':len(requests),'submitted':False}
            return {'filled':len(requests)==0,'count':len(approved) if not requests else 0,
                    'reason':'Synthetic batch only' if not requests else 'Network attempt blocked',
                    'network_requests':len(requests),'submitted':False}
        finally:browser.close()
