"""Verified official Sysco technology listings; imports only, never applies."""
import json
import re
from urllib.parse import urljoin, urlsplit
import requests
from bs4 import BeautifulSoup
from sqlalchemy import select
from app.database import SessionLocal
from app.models import Job
from app.greenhouse_search import relevant_title
from app.job_dismissal import matching_imported_job
from types import SimpleNamespace

HOST = 'careers.sysco.com'
INDEX = 'https://careers.sysco.com/en/category/technology-jobs/1105/8750096/1/1'
HEADERS = {'User-Agent':'PersonalJobSearchAgent/1.0'}
DETAIL_PATH = re.compile(r'/en/job/[^/]+/[^/]+/1105/\d+/?$')
MAX_CARDS = 30
MAX_PAGES = 8
CATEGORY_PATH = re.compile(r'/en/category/technology-jobs/1105/8750096/1/\d+/?$')

def get_page(url, get=requests.get):
    r = get(url, timeout=20, headers=HEADERS)
    r.raise_for_status()
    u = urlsplit(r.url)
    if u.scheme != 'https' or u.hostname != HOST:
        raise ValueError('Sysco page not on official careers host')
    return BeautifulSoup(r.text, 'html.parser')

def eligible_title(title):
    return bool(relevant_title(title) or re.search(
        r'\b(?:directory services|identity governance|cyber|security operations|'
        r'technology support|business technology|infrastructure|service desk|'
        r'technical delivery|tech delivery|cloud engineer|enterprise architect|'
        r'systems engineer|network engineer|IT operations|IT manager)\b', title, re.I))

def cards(index_html):
    soup=BeautifulSoup(index_html,'html.parser')
    found={}
    for a in soup.select('a[href*="/en/job/"]'):
        url=urljoin(INDEX,a.get('href',''))
        parts=urlsplit(url)
        if parts.hostname!=HOST or not DETAIL_PATH.fullmatch(parts.path):continue
        if not eligible_title(a.get_text(' ',strip=True)):continue
        found[url]={'url':url,'link_text':a.get_text(' ',strip=True)}
    if len(found)>MAX_CARDS:raise ValueError('More than expected cards; pagination review needed')
    return list(found.values())

def all_cards(get=requests.get):
    """Traverse official next links with a bounded limit and cycle detection."""
    url=INDEX
    visited=set()
    results={}
    for _ in range(MAX_PAGES):
        if url in visited:
            raise ValueError('Sysco pagination cycle detected')
        visited.add(url)
        soup=get_page(url,get=get)
        for card in cards(str(soup)):
            results.setdefault(card['url'],card)
        next_link=soup.select_one('a.next[href]')
        if next_link is None or 'disabled' in next_link.get('class',[]):
            return list(results.values()),len(visited)
        next_url=urljoin(url,next_link['href'])
        parsed=urlsplit(next_url)
        if parsed.scheme!='https' or parsed.hostname!=HOST or not CATEGORY_PATH.fullmatch(parsed.path):
            raise ValueError('Unsafe Sysco next-page URL')
        if next_url in visited:
            raise ValueError('Sysco pagination points to a visited page')
        url=next_url
    raise ValueError('Sysco pagination exceeded page safety limit')


def detail(card, get=requests.get):
    if urlsplit(card['url']).hostname!=HOST or not DETAIL_PATH.fullmatch(urlsplit(card['url']).path):
        raise ValueError('Invalid Sysco detail URL')
    soup=get_page(card['url'],get=get)
    script=soup.select_one('script[type="application/ld+json"]')
    if not script:raise ValueError('Missing official structured job detail')
    raw=json.loads(script.get_text())
    if isinstance(raw,list):raw=next((x for x in raw if x.get('@type')=='JobPosting'),None)
    if not isinstance(raw,dict) or raw.get('@type')!='JobPosting' or raw.get('url')!=card['url']:
        raise ValueError('Official job identity mismatch')
    title=raw.get('title')
    if not isinstance(title,str) or not eligible_title(title):raise ValueError('Job title not relevant')
    desc=BeautifulSoup(raw.get('description',''),'html.parser').get_text(' ',strip=True)
    if len(desc)<250:raise ValueError('Missing full posting description')
    locations=raw.get('jobLocation',[])
    if isinstance(locations,dict):locations=[locations]
    places=[]
    for x in locations:
        if not isinstance(x,dict):continue
        a=x.get('address') or {}
        if isinstance(a,dict) and a.get('addressCountry') in ('United States','US'):
            places.append(', '.join(filter(None,[a.get('addressLocality'),a.get('addressRegion')])))
    if not places:raise ValueError('No verified U.S. posting location')
    return {'title':title,'company':'Sysco','location':'; '.join(places),'url':card['url'],
            'description':desc[:18000]}

def import_jobs(get=requests.get,session_factory=SessionLocal):
    candidates,page_count=all_cards(get=get)
    added=skipped=0
    with session_factory() as db:
        for card in candidates:
            if db.scalar(select(Job.id).where(Job.url==card['url'])) is not None:
                skipped+=1;continue
            try: job=detail(card,get=get)
            except (ValueError,requests.RequestException,json.JSONDecodeError) as exc:
                print('Sysco detail not verified:',type(exc).__name__,flush=True)
                skipped+=1;continue
            if matching_imported_job(db,SimpleNamespace(**job)):
                skipped+=1;continue
            db.add(Job(**job,source='Sysco official careers',salary_min=None,salary_max=None,status='New'))
            added+=1
        db.commit()
    print(f'Sysco technology: {page_count} pages; {len(candidates)} official candidates, {added} new, {skipped} skipped; no applications.',flush=True)
    return len(candidates),added

if __name__=='__main__':
    try:import_jobs()
    except (ValueError,requests.RequestException) as exc:
        print('Sysco search requires review:',type(exc).__name__,str(exc)[:150],flush=True)
        raise SystemExit(75 if isinstance(exc,requests.RequestException) else 1)
