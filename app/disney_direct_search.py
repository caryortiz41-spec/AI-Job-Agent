"""Official Disney Careers U.S. technology and infrastructure listings.

Read-only GET of Disney-owned category/detail pages. Does not apply, submit,
claim qualification, infer unspecified salary periods, or guess missing pages.
"""
import re
from types import SimpleNamespace
from urllib.parse import urljoin,urlsplit
import requests
from bs4 import BeautifulSoup
from sqlalchemy import select
from app.database import SessionLocal
from app.models import Job
from app.job_dismissal import matching_imported_job
from app.greenhouse_search import relevant_title
from app.location_eligibility import US_STATES, US_ABBREVIATIONS
from app.salary_extraction import extract_annual_usd_range

HOST='www.disneycareers.com'
INDEX='https://www.disneycareers.com/en/category/technology-jobs/391/26715/1/1'
PREFIX='/en/category/technology-jobs/391/26715/1/'
HEADERS={'User-Agent':'PersonalJobSearchAgent/1.0'}
MAX_PAGES=25
MAX_CANDIDATES=50
EXTRA=re.compile(r'\b(?:disaster recovery|business continuity|media systems engineer|systems reliability|technical operations|security operations)\b',re.I)
JOB_PATH=re.compile(r'/en/job/[a-z0-9-]+/[a-z0-9-]+/391/\d+')


def us_location(value):
    if not isinstance(value,str) or not value.strip():return False
    lower=value.lower()
    if re.search(r'\b(?:united states|u\\.s\\.a\\.|usa)\b',value,re.I):return True
    if any(re.search(r'\b'+re.escape(state)+r'\b',lower) for state in US_STATES):return True
    if any(re.search(r',\s*'+state+r'\b',value) for state in US_ABBREVIATIONS):return True
    return False


def parse_index(html):
    soup=BeautifulSoup(html,'html.parser')
    container=soup.select_one('ul#search-results-jobs[data-results-count]')
    if container is None:raise ValueError('Disney official technology search structure changed')
    try:total=int(container['data-results-count'])
    except (ValueError,TypeError):raise ValueError('Disney listing count is invalid') from None
    if not 0<=total<=10000:raise ValueError('Disney listing count is unreasonable')
    cards=[]
    for anchor in container.select('li > a[data-job-id][href]'):
        title=anchor.select_one('h2')
        loc=anchor.select_one('.job-location')
        brand=anchor.select_one('.job-brand')
        if title is None or loc is None:continue
        title=title.get_text(' ',strip=True)
        location=loc.get_text(' ',strip=True)
        path=urlsplit(anchor['href'])
        ident=anchor.get('data-job-id','')
        if (path.scheme or path.netloc or path.query or path.fragment or
            not JOB_PATH.fullmatch(path.path) or
            path.path.rsplit('/',1)[-1]!=ident):continue
        if not us_location(location) or not (relevant_title(title) or EXTRA.search(title)):
            continue
        cards.append({'title':title,'location':location,
                      'company':'The Walt Disney Company',
                      'division':brand.get_text(' ',strip=True) if brand else '',
                      'url':'https://'+HOST+path.path,'req':ident})
    return total,cards


def get_verified(url,get=requests.get):
    p=urlsplit(url)
    if p.scheme!='https' or p.hostname!=HOST or p.port not in (None,443) or p.username or p.password:
        raise ValueError('Not an official Disney Careers HTTPS URL')
    response=get(url,timeout=20,headers=HEADERS)
    response.raise_for_status()
    final=urlsplit(response.url)
    if final.scheme!='https' or final.hostname!=HOST or final.path!=p.path or final.query!=p.query:
        raise ValueError('Disney Careers page redirected away from requested path')
    return response.text


def fetch_cards(get=requests.get):
    seen=set();cards=[];total=None
    for page in range(1,MAX_PAGES+1):
        url='https://'+HOST+PREFIX+str(page)
        text=get_verified(url,get)
        count,items=parse_index(text)
        if total is None:total=count
        # The index changes during normal hiring; don't assert constant count.
        if not items and count and not BeautifulSoup(text,'html.parser').select('#search-results-jobs li a[data-job-id]'):
            raise ValueError('Disney category has no parseable job links')
        for item in items:
            if item['req'] not in seen:
                seen.add(item['req']);cards.append(item)
        soup=BeautifulSoup(text,'html.parser')
        next_page=False
        for anchor in soup.select('a[href]'):
            if anchor.get_text(' ',strip=True).lower()=='next':
                link=urlsplit(anchor['href'])
                if not link.scheme and not link.netloc and link.path==PREFIX+str(page+1):next_page=True
        if not next_page:return cards[:MAX_CANDIDATES]
    raise ValueError('Disney technology category exceeds safe pagination limit')


def fetch_detail(card,get=requests.get):
    p=urlsplit(card['url'])
    if not JOB_PATH.fullmatch(p.path) or p.path.rsplit('/',1)[-1]!=card['req']:
        raise ValueError('Disney requisition URL mismatch')
    text=get_verified(card['url'],get)
    soup=BeautifulSoup(text,'html.parser')
    heading=soup.select_one('h1')
    desc=soup.select_one('section.job-description div.ats-description')
    if not heading or not desc:raise ValueError('Disney detail lacks verified role title or description')
    def normalize(v):return re.sub(r'\s+',' ',v).strip().casefold()
    if normalize(heading.get_text(' ',strip=True))!=normalize(card['title']):
        raise ValueError('Disney detail title disagrees with official listing')
    body=desc.get_text(' ',strip=True)
    if len(body)<250:raise ValueError('Disney official job description too short')
    return body[:18000]


def import_jobs(*,get=requests.get,session_factory=SessionLocal):
    cards=fetch_cards(get)
    added=skipped=0
    with session_factory() as db:
        for card in cards:
            if db.scalar(select(Job.id).where(Job.url==card['url'])) is not None or matching_imported_job(db,SimpleNamespace(**card)):
                skipped+=1;continue
            try:body=fetch_detail(card,get)
            except (requests.RequestException,ValueError) as e:
                print('Disney job detail could not be verified:',type(e).__name__,flush=True)
                skipped+=1;continue
            low,high=extract_annual_usd_range(body)
            db.add(Job(title=card['title'],company=card['company'],location=card['location'],
                       url=card['url'],description=body,source='Disney official careers',
                       salary_min=low,salary_max=high,status='New'))
            added+=1
        db.commit()
    print(f'Disney official technology jobs: {len(cards)} relevant US listings; {added} new; {skipped} skipped. No applications.',flush=True)
    return len(cards),added

if __name__=='__main__':
    try:import_jobs()
    except (requests.RequestException,ValueError) as e:
        print('Disney direct search needs review:',type(e).__name__,str(e)[:150],flush=True)
        raise SystemExit(75 if isinstance(e,requests.RequestException) else 1)
