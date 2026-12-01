"""Official Roper St. Francis Healthcare Digital & IT job discovery.

Reads public Phenom SSR requisitions and verifies each individual detail page.
No ATS writes, no invented salary or match, no applications.
"""
import json
import re
from types import SimpleNamespace
from urllib.parse import urlsplit
import requests
from bs4 import BeautifulSoup
from sqlalchemy import select
from app.database import SessionLocal
from app.models import Job
from app.job_dismissal import matching_imported_job
from app.greenhouse_search import relevant_title

HOST='careers.rsfh.com'
INDEX='https://careers.rsfh.com/us/en/c/digital-it-jobs'
HEADERS={'User-Agent':'PersonalJobSearchAgent/1.0'}
MAX_CARDS=30


def embedded(html,key):
    start=html.find('phApp.ddo = ')
    if start<0:raise ValueError('No official Phenom embedded search data')
    d=json.JSONDecoder().raw_decode(html[start+len('phApp.ddo = '):])[0]
    if not isinstance(d,dict) or key not in d or d[key].get('status')!=200:
        raise ValueError('Missing successful official careers listing data')
    return d[key]


def eligible_title(title):
    return bool(relevant_title(title) or re.search(r'\b(?:it project manager|technology program manager|clinical systems|healthcare information technology)\b',title,re.I))


def get_cards(html):
    data=embedded(html,'eagerLoadRefineSearch')
    if not isinstance(data.get('data'),dict) or not isinstance(data['data'].get('jobs'),list):
        raise ValueError('Official job listing schema changed')
    if len(data['data']['jobs'])>MAX_CARDS:raise ValueError('Category exceeds bounded embedded listing; pagination required')
    cards=[];seen=set()
    for job in data['data']['jobs']:
        if not isinstance(job,dict):continue
        req=job.get('jobId','');title=job.get('title','');location=job.get('location','')
        if not (isinstance(req,str) and re.fullmatch(r'R\d+',req) and isinstance(title,str)
                and isinstance(location,str) and title.strip() and location.strip()):continue
        if job.get('country') not in ('United States of America','United States'):continue
        if job.get('category')!='Digital & IT' or not eligible_title(title):continue
        if req in seen:continue
        seen.add(req)
        slug=re.sub(r'[^a-z0-9]+','-',title.casefold()).strip('-')
        cards.append({'req':req,'title':title,'location':location,
             'company':'Roper St. Francis Healthcare',
             'url':f'https://{HOST}/us/en/job/{req}/{slug}'})
    return cards


def fetch_cards(get=requests.get):
    r=get(INDEX,timeout=20,headers=HEADERS);r.raise_for_status()
    u=urlsplit(r.url)
    if u.scheme!='https' or u.hostname!=HOST or u.path.rstrip('/')!=urlsplit(INDEX).path:
        raise ValueError('RSFH index redirected away from verified category')
    return get_cards(r.text)


def fetch_detail(card,get=requests.get):
    u=urlsplit(card['url'])
    if u.scheme!='https' or u.hostname!=HOST or not re.fullmatch(r'/us/en/job/R\d+/[a-z0-9-]+',u.path):
        raise ValueError('Invalid official RSFH detail URL')
    if u.path.split('/')[4]!=card['req']:raise ValueError('Requisition mismatch in URL')
    r=get(card['url'],timeout=20,headers=HEADERS);r.raise_for_status()
    end=urlsplit(r.url)
    if end.scheme!='https' or end.hostname!=HOST or end.path.rstrip('/')!=u.path:
        raise ValueError('RSFH detail redirected or changed')
    data=embedded(r.text,'jobDetail').get('data')
    job=data.get('job') if isinstance(data,dict) else None
    if not isinstance(job,dict) or job.get('jobId')!=card['req'] or job.get('title')!=card['title']:
        raise ValueError('RSFH detail does not match index requisition')
    if job.get('category')!='Digital & IT' or job.get('country') not in ('United States of America','United States'):
        raise ValueError('RSFH detail category or country mismatch')
    description=BeautifulSoup(job.get('description',''),'html.parser').get_text(' ',strip=True)
    if len(description)<250:raise ValueError('RSFH requisition description is insufficient')
    return description[:18000]


def import_jobs(*,get=requests.get,session_factory=SessionLocal):
    cards=fetch_cards(get);added=skipped=0
    with session_factory() as db:
        for card in cards:
            if db.scalar(select(Job.id).where(Job.url==card['url'])) is not None or matching_imported_job(db,SimpleNamespace(**card)):
                skipped+=1;continue
            try:description=fetch_detail(card,get)
            except (requests.RequestException,ValueError) as exc:
                print('RSFH detail not verified:',type(exc).__name__,flush=True);skipped+=1;continue
            db.add(Job(title=card['title'],company=card['company'],location=card['location'],url=card['url'],
                       description=description,source='RSFH official careers',salary_min=None,salary_max=None,status='New'))
            added+=1
        db.commit()
    print(f'RSFH Digital & IT: {len(cards)} official candidates; {added} new; {skipped} skipped. No applications.',flush=True)
    return len(cards),added

if __name__=='__main__':
    try:import_jobs()
    except (requests.RequestException,ValueError) as exc:
        print('RSFH discovery requires review:',type(exc).__name__,str(exc)[:130],flush=True)
        raise SystemExit(75 if isinstance(exc,requests.RequestException) else 1)
