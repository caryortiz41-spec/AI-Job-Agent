"""Bounded PlayStation / SIE official careers discovery, first public results page.

Only imports individually verified U.S. technology postings; no employer submissions.
Other nationwide searches stay active and independent.
"""
import re
from types import SimpleNamespace
from urllib.parse import urljoin,urlsplit
import requests
from bs4 import BeautifulSoup
from sqlalchemy import select
from app.database import SessionLocal
from app.models import Job
from app.greenhouse_search import relevant_title
from app.job_dismissal import matching_imported_job

INDEX='https://careers.playstation.com/jobs'
HOST='careers.playstation.com'
HEADERS={'User-Agent':'PersonalJobSearchAgent/1.0'}
MAX_CARDS=100


def is_eligible_us_location(location):
    return bool(re.search(r'\b(?:United States|USA|U\.S\.)\b',location,re.I))


def is_target_title(title):
    return bool(relevant_title(title) or re.search(r'\b(?:data center|enterprise technology|corporate IT|datacenter)\b',title,re.I))


def extract_cards(html):
    soup=BeautifulSoup(html,'html.parser')
    items=[];seen=set()
    for a in soup.select('li.results-list__item a.results-list__item-title--link[href]')[:MAX_CARDS]:
        row=a.find_parent('li',class_='results-list__item')
        location=row.select_one('.results-list__item-street--label') if row else None
        if location is None:continue
        title=a.get_text(' ',strip=True)
        loc=location.get_text(' ',strip=True)
        href=urlsplit(urljoin(INDEX,a.get('href','')))
        if (href.scheme!='https' or href.hostname!=HOST or href.query or href.fragment or
            not re.fullmatch(r'/[^/]+/job/(?:\d+|P1-\d+-\d+)',href.path)):
            continue
        if not is_eligible_us_location(loc) or not is_target_title(title):continue
        url=urljoin(INDEX,href.path)
        if url in seen:continue
        seen.add(url)
        items.append(dict(title=title,company='Sony Interactive Entertainment / PlayStation',
                          location=loc,url=url))
    return items


def fetch_cards(get=requests.get):
    response=get(INDEX,timeout=20,headers=HEADERS)
    response.raise_for_status()
    if urlsplit(response.url).hostname!=HOST:raise ValueError('PlayStation index redirected away from employer site')
    soup=BeautifulSoup(response.text,'html.parser')
    if not soup.select_one('li.results-list__item'):
        raise ValueError('PlayStation results changed or could not be verified')
    return extract_cards(response.text)


def fetch_detail(card,get=requests.get):
    url=urlsplit(card['url'])
    if (url.scheme!='https' or url.hostname!=HOST or
        not re.fullmatch(r'/[^/]+/job/(?:\d+|P1-\d+-\d+)',url.path)):
        raise ValueError('Invalid PlayStation posting URL')
    response=get(card['url'],timeout=20,headers=HEADERS)
    response.raise_for_status()
    final=urlsplit(response.url)
    if final.scheme!='https' or final.hostname!=HOST or final.path!=url.path:
        raise ValueError('PlayStation detail redirected to a different requisition')
    soup=BeautifulSoup(response.text,'html.parser')
    title=soup.select_one('h1')
    details=soup.select_one('[class*="description"]')
    if not title or not details:raise ValueError('Missing verified detail title or description')
    def norm(v):return re.sub(r'\s+',' ',v).casefold().strip()
    if norm(title.get_text(' ',strip=True))!=norm(card['title']):
        raise ValueError('Job titles differ between index and detail')
    description=details.get_text(' ',strip=True)
    if len(description)<250:raise ValueError('Description too short')
    return description[:18000]


def import_jobs(*,get=requests.get,session_factory=SessionLocal):
    cards=fetch_cards(get); added=0;skipped=0
    with session_factory() as db:
        for card in cards:
            if db.scalar(select(Job.id).where(Job.url==card['url'])) is not None:
                skipped+=1;continue
            if matching_imported_job(db,SimpleNamespace(**card)):
                skipped+=1;continue
            try:detail=fetch_detail(card,get)
            except (requests.RequestException,ValueError) as exc:
                print('PlayStation candidate skipped: unverified detail',type(exc).__name__,flush=True)
                skipped+=1;continue
            db.add(Job(title=card['title'],company=card['company'],location=card['location'],
                       url=card['url'],description=detail,source='PlayStation official careers',
                       salary_min=None,salary_max=None,status='New'))
            added+=1
        db.commit()
    print(f'PlayStation official careers (first page): {len(cards)} relevant US postings; {added} new; {skipped} skipped. Salaries unknown; no applications.',flush=True)
    return len(cards),added

if __name__=='__main__':
    try:import_jobs()
    except (requests.RequestException,ValueError) as e:
        print('PlayStation discovery needs review:',type(e).__name__,str(e)[:140],flush=True)
        raise SystemExit(75 if isinstance(e,requests.RequestException) else 1)
