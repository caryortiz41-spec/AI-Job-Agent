"""Scheduled read-only geographic leads from saved job postings and MakeMyMove.

This does not discover new incentive programs or certify that a job or person
qualifies. An overlap is merely a review lead; no employer or program POST.
"""
import json,os
from datetime import datetime,timezone
from pathlib import Path
from app.makemymove_watch import ROOT,snapshot
from app.relocation_job_overlaps import find

OUTPUT=ROOT/'data/relocation_matches/latest.json'
HISTORY=ROOT/'data/relocation_matches/changes.jsonl'

def build(program_report=None,overlap_results=None):
    report=program_report if program_report is not None else snapshot()
    overlaps=overlap_results if overlap_results is not None else find(report['programs'])
    programs=[]
    for entry in report['programs']:
        rows=overlaps.get(entry['id'],[])
        programs.append({'program_id':entry['id'],'program_name':entry['name'],
            'program_url':entry['url'],'program_type':entry['type'],
            'location':entry['location'],'overlap_count':len(rows),
            'job_leads':[{'job_id':int(row['id']),'title':row['title'],
                'company':row['company'],'location':row['location'],
                'match_score':row.get('match_score')} for row in rows]})
    return {'mode':'read_only_saved_jobs_geographic_crossreference',
            'catalog_reviewed_on':report['catalog_reviewed_on'],
            'source_url':report['source_url'],'programs':programs,
            'total_job_leads':sum(len(p['job_leads']) for p in programs),
            'eligibility_confirmed':False,'job_offers_confirmed':False,
            'submissions_attempted':0}

def signatures(result):
    return {p['program_id']:sorted(int(r['job_id']) for r in p['job_leads'])
            for p in result['programs']}

def run(output=OUTPUT,history=HISTORY,program_report=None,overlap_results=None):
    result=build(program_report,overlap_results)
    path=Path(output);history=Path(history)
    previous=None
    if path.exists():
        try:
            prior=json.loads(path.read_text(encoding='utf-8'))
            if prior.get('mode')==result['mode']:previous=prior
        except (ValueError,OSError):previous=None
    old=signatures(previous) if previous else {}
    current=signatures(result)
    additions={key:sorted(set(ids)-set(old.get(key,[])))
               for key,ids in current.items() if set(ids)-set(old.get(key,[]))}
    removals={key:sorted(set(ids)-set(current.get(key,[])))
              for key,ids in old.items() if set(ids)-set(current.get(key,[]))}
    result['generated_at']=datetime.now(timezone.utc).isoformat()
    result['new_job_lead_ids_by_program']=additions
    result['removed_job_lead_ids_by_program']=removals
    path.parent.mkdir(parents=True,exist_ok=True)
    temp=path.with_suffix(path.suffix+'.tmp')
    try:
        temp.write_text(json.dumps(result,indent=2,ensure_ascii=False)+'\n',encoding='utf-8')
        os.replace(temp,path)
    finally:
        if temp.exists():temp.unlink()
    if previous is not None and (additions or removals):
        history.parent.mkdir(parents=True,exist_ok=True)
        with history.open('a',encoding='utf-8') as f:
            f.write(json.dumps({'generated_at':result['generated_at'],'added':additions,
                'removed':removals,'no_applications':True},sort_keys=True)+'\n')
    print('MakeMyMove read-only relocation overlap:',result['total_job_leads'],
          'saved job leads;',sum(map(len,additions.values())),'new;',
          'no incentive eligibility or applications claimed')
    return result

if __name__=='__main__':run()
