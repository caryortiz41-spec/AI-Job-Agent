"""Supplemental named-employer watch; nationwide ATS search remains primary.

Read-only inventory of official career links and existing ATS-imported postings.
No unverified vacancies, application submission, or employer contact.
"""
import json
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit
from sqlalchemy import select
from app.database import SessionLocal
from app.models import Job
from app.greenhouse_search import relevant_title

ROOT=Path(__file__).resolve().parents[1]
TARGETS=ROOT/'data/memphis_employer_targets.json'
OUTPUT=ROOT/'data/employer_target_watch/latest.json'


def load_targets(path=TARGETS):
    data=json.loads(Path(path).read_text(encoding='utf-8'))
    records=data.get('targets')
    if not isinstance(records,list) or not records:raise ValueError('Employer target list is empty or invalid')
    seen=set()
    for entry in records:
        name=entry.get('name')
        url=urlsplit(entry.get('careers_url',''))
        if not isinstance(name,str) or not name.strip() or name.casefold() in seen:
            raise ValueError('Target employer must have a unique name')
        if url.scheme!='https' or not url.hostname or url.username or url.password:
            raise ValueError('Target career links must use public HTTPS pages')
        seen.add(name.casefold())
    return records


def employer_aliases(name):
    aliases={'Battelle':['battelle'],
             'Oak Ridge National Laboratory (ORNL)':['oak ridge national laboratory','ornl'],
             'AutoZone Corporate':['autozone'], 'ALSAC / St. Jude':['alsac'],
             'Baptist Memorial Health Care':['baptist memorial'],
             'Roper St. Francis Healthcare':['roper st. francis','roper st francis','rsfh'],
             'Methodist Le Bonheur Healthcare':['methodist','le bonheur'],
             "St. Jude Children's Research Hospital":['st. jude children','st jude children'],
             'Gibson Brands':['gibson'],
             'Graceland / Elvis Presley Enterprises':['graceland','elvis presley enterprises'],
             'NASA Kennedy Space Center':['national aeronautics and space administration','nasa'],
             'Sony Interactive Entertainment / PlayStation':['sony interactive entertainment','playstation'],
             'Microsoft Gaming / Xbox':['microsoft gaming','xbox game studios','xbox'],
             'Microsoft':['microsoft corporation','microsoft'],
             'Valve / Steam':['valve corporation','valve software','steam platform'],
             'Epic Games / Epic Games Store':['epic games'],
             'Electronic Arts (EA)':['electronic arts'],
             'Take-Two Interactive':['take-two interactive'],
             'Rockstar Games':['rockstar games'],
             'Bethesda Softworks / ZeniMax':['bethesda','zenimax'],
             'Activision':['activision'],
             'Blizzard Entertainment':['blizzard entertainment'],
             '2K Games':['2k games','2k interactive'],
             'Amazon Games':['amazon games'],
             'Netflix Games':['netflix games'],
             'Hi-Rez Studios / Titan Forge':['hi-rez','titan forge']}
    return aliases.get(name,[name.casefold()])


def snapshot(entries=None, jobs=None):
    if entries is None:entries=load_targets()
    if jobs is None:
        with SessionLocal() as db:
            jobs=list(db.scalars(select(Job).where(Job.dismissed_at.is_(None))).all())
    result=[]
    for entry in entries:
        if not entry.get('enabled',True):continue
        matched=[]
        names=employer_aliases(entry['name'])
        for job in jobs:
            company=(job.company or '').casefold()
            if any(alias in company for alias in names) and relevant_title(job.title or ''):
                matched.append({'job_id':job.id,'title':job.title,'company':job.company,
                    'url':job.url,'location':job.location,'match_score':job.match_score})
        result.append({'name':entry['name'],'location':entry['location'],
             'careers_url':entry['careers_url'],'priority':entry.get('priority',3),
             'saved_relevant_postings':matched[:15]})
    return {'checked_at':datetime.now(timezone.utc).isoformat(),
            'scope':'Supplemental nationwide employer watch; no geographic exclusion',
            'current_posting_verification':'Not verified: employer links are target pages, not evidence of vacancies',
            'targets':result}


def run():
    data=snapshot()
    OUTPUT.parent.mkdir(parents=True,exist_ok=True)
    temp=OUTPUT.with_suffix('.json.tmp')
    temp.write_text(json.dumps(data,indent=2,ensure_ascii=False)+'\n',encoding='utf-8')
    temp.replace(OUTPUT)
    print('Employer target watch:',len(data['targets']),'targets;',
          sum(len(e['saved_relevant_postings']) for e in data['targets']),'saved relevant postings; no employer contacts or submissions')
    return data

if __name__=='__main__':run()
