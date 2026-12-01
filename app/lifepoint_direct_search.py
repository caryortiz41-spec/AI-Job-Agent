"""Small, official-source Nashville healthcare IT discovery.

Only imports individually verified job detail pages from Lifepoint's official
Brentwood IT career category. It never submits applications or claims match scores.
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

INDEX='https://jobs.lifepointhealth.net/jobs/category/Information-Technology/location/TN/Brentwood/'
HOST='jobs.lifepointhealth.net'
HEADERS={'User-Agent':'PersonalJobSearchAgent/1.0'}
MAX_CARDS=30


def eligible_title(title):
    """Use known IT-role screening plus a narrow AI integration extension."""
    # Official employer Information Technology category also contains healthcare
    # systems and technology-finance roles not matched by generic IT titles.
    return bool(relevant_title(title) or re.search(
        r'\b(?:backend integration|ai transformation|technology finance reporting|'
        r'clinical adoption|business systems|cerner|epic|ehr|healthcare applications)\b',
        title, re.I))


def extract_cards(html):
    soup=BeautifulSoup(html,'html.parser')
    cards=[]
    seen=set()
    for anchor in soup.select('li.Results__list__item a[href*="/job/"]')[:MAX_CARDS]:
        title=anchor.select_one('h3.title')
        loc=anchor.select_one('p.location')
        area=anchor.select_one('p.career-area')
        href=anchor.get('href','')
        url=urljoin(INDEX,href)
        path=urlsplit(url)
        if (path.scheme!='https' or path.hostname!=HOST or
            not re.fullmatch(r'/job/[A-Za-z0-9-]+/[A-Za-z0-9-]+/\d+/',path.path.rstrip('/')+'/') or
            url in seen or not title or not loc or not area):continue
        title=title.get_text(' ',strip=True)
        location=loc.get_text(' ',strip=True)
        department=area.get_text(' ',strip=True)
        if 'Information Technology' not in department or not eligible_title(title):continue
        if 'Brentwood' not in location:continue
        seen.add(url)
        cards.append(dict(title=title,location=location,url=url,company='Lifepoint Health',department=department))
    return cards


def fetch_cards(get=requests.get):
    response=get(INDEX,timeout=20,headers=HEADERS)
    response.raise_for_status()
    # The official category can legitimately have no matching IT job titles.
    # That is verified-empty, not a malformed feed; an unrecognizable page is
    # still treated as a failure rather than falsely claiming full coverage.
    soup=BeautifulSoup(response.text,'html.parser')
    if not soup.select_one('li.Results__list__item a[href*="/job/"]'):
        raise ValueError('Lifepoint category index has no verifiable job cards; inspect source')
    return extract_cards(response.text)


def fetch_description(url,get=requests.get):
    parts=urlsplit(url)
    if parts.scheme!='https' or parts.hostname!=HOST or not parts.path.startswith('/job/'):
        raise ValueError('Refusing non-Lifepoint or non-job URL')
    response=get(url,timeout=20,headers=HEADERS)
    response.raise_for_status()
    if urlsplit(response.url).hostname!=HOST:raise ValueError('Detail redirect leaves verified employer domain')
    soup=BeautifulSoup(response.text,'html.parser')
    section=soup.select_one('main section.Desc')
    if not section:raise ValueError('Missing official detail section')
    detail=section.get_text(' ',strip=True)
    if len(detail)<250:raise ValueError('Official job detail is too short to evaluate')
    return detail[:18000]


def import_jobs(*,get=requests.get,session_factory=SessionLocal):
    cards=fetch_cards(get)
    imported=0
    ignored=0
    with session_factory() as db:
        for card in cards:
            if db.scalar(select(Job.id).where(Job.url==card['url'])) is not None:
                ignored+=1;continue
            if matching_imported_job(db,SimpleNamespace(**card)):
                ignored+=1;continue
            try:
                description=fetch_description(card['url'],get)
            except (requests.RequestException,ValueError) as exc:
                print('Lifepoint candidate skipped: unverified detail',type(exc).__name__,flush=True)
                ignored+=1;continue
            db.add(Job(title=card['title'],company=card['company'],location=card['location'],
                       url=card['url'],description=description,source='Lifepoint official careers',
                       salary_min=None,salary_max=None,status='New'))
            imported+=1
        db.commit()
    print(f'Lifepoint official careers: {len(cards)} verified candidates; {imported} new; {ignored} skipped. Unknown salary requires approval. No submissions.',flush=True)
    return len(cards),imported

if __name__=='__main__':
    try:import_jobs()
    except (requests.RequestException,ValueError) as exc:
        print('Lifepoint direct discovery requires review:',type(exc).__name__,str(exc)[:140],flush=True)
        raise SystemExit(75 if isinstance(exc,requests.RequestException) else 1)
