"""Read-only readiness report for synthetic application fields, not employer forms.

No answer values, browser actions, network calls, or application state changes.
"""
from app.question_answer_review import local_preparation_preview,latest,valid_prompt


def report(engine,application_id,fields):
    if not isinstance(application_id,int) or application_id<=0:
        raise ValueError('Invalid application')
    if not isinstance(fields,(list,tuple)) or not 1<=len(fields)<=10:
        raise ValueError('Provide 1–10 synthetic fields')
    seen=set()
    entries=[]
    for i,field in enumerate(fields,1):
        reason=None
        prompt=field.get('prompt') if isinstance(field,dict) else None
        if not valid_prompt(prompt):
            reason='Unsafe or missing question'
        elif prompt in seen:
            reason='Duplicate question'
        else:
            seen.add(prompt)
            kind=field.get('type')
            if field.get('label',prompt)!=prompt:
                reason='Rendered label differs from approved question'
            elif kind not in ('text','textarea','select') or (field.get('dynamic') and kind=='select'):
                reason='Control requires manual review'
            else:
                preflight=local_preparation_preview(engine,application_id,prompt)
                if not preflight['eligible']:
                    reason=preflight['reason']
                else:
                    saved=latest(engine,application_id,prompt)
                    if not saved or not saved['approved']:
                        reason='Latest answer is not approved'
                    elif kind=='select':
                        options=field.get('options')
                        if not isinstance(options,(list,tuple)) or not 1<=len(options)<=20 or any(
                            not isinstance(x,str) or len(x)>180 for x in options) or options.count(saved['answer'])!=1:
                            reason='Selection has no unique exact approved option'
        category=('ready' if not reason else
                  'unsupported_control' if reason in ('Control requires manual review','Selection has no unique exact approved option') else
                  'missing_approval' if reason in ('No approved answer','Latest answer is not approved') else
                  'manual_attention')
        entries.append({'field_number':i,'status':'ready' if not reason else 'manual_review',
                        'category':category,'reason':reason or 'Exact local approval and synthetic field match'})
    ready=sum(e['status']=='ready' for e in entries)
    counts={key:sum(e['category']==key for e in entries) for key in
            ('missing_approval','unsupported_control','manual_attention')}
    return {'application_id':application_id,'total':len(entries),'ready':ready,**counts,
            'manual_review':len(entries)-ready,'fully_prepared':ready==len(entries),
            'simulation_only':True,'employer_submitted':False,'fields':entries}
