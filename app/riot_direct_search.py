"""Riot Games official U.S. IT openings: independent, verified career-page discovery.

Never applies, claims fit, estimates salaries, or imports non-U.S. positions.
The original nationwide feeds stay independent of this source.
"""
import re
from types import SimpleNamespace
from urllib.parse import urljoin, urlsplit
import requests
from bs4 import BeautifulSoup
from sqlalchemy import select
from app.database import SessionLocal
from app.models import Job
from app.greenhouse_search import relevant_title
from app.job_dismissal import matching_imported_job

INDEX='https://www.riotgames.com/en/work-with-us/jobs'
HOST='www.riotgames.com'
HEADERS={'User-Agent':'PersonalJobSearchAgent/1.0'}
MAX_CARDS=350


def location_eligible(value):
    """The Riot listings use country suffixes; do not infer global work rights."""
    return bool(re.search(r'\b(?:USA|United States)\b',value,re.I))


def extract_cards(html):
    soup=BeautifulSoup(html,'html.parser')
    results=[];seen=set()
    for a in soup.select('li.job-row--body a[href^="/en/j/"]')[:MAX_CARDS]:
        parts=[x.get_text(' ',strip=True) for x in a.select('div.job-row__col')]
        if len(parts)<4:continue
        title,group,division,location=parts[:4]
        path=urlsplit(urljoin(INDEX,a.get('href','')))
        if (path.scheme!='https' or path.hostname!=HOST or
            not re.fullmatch(r'/en/j/\d+',path.path) or path.query or path.fragment):continue
        corporate_it=(group.casefold()=='information technology' and
                      bool(re.search(r'\b(?:manager|engineer|architect|administrator|analyst|director)\b',title,re.I)))
        if not location_eligible(location) or not (relevant_title(title) or corporate_it):continue
        if not title or not location or path.path in seen:continue
        seen.add(path.path)
        results.append({'title':title,'company':'Riot Games','location':location,
                        'url':urljoin(INDEX,path.path),'group':group,'division':division})
    return results


def fetch_cards(get=requests.get):
    response=get(INDEX,timeout=20,headers=HEADERS)
    response.raise_for_status()
    if urlsplit(response.url).hostname!=HOST:raise ValueError('Career index redirected off Riot domain')
    # A valid but currently empty set is possible; keep the source from failing every morning.
    if not BeautifulSoup(response.text,'html.parser').select_one('li.job-row--body'):
        raise ValueError('Riot job index changed or cannot be verified')
    return extract_cards(response.text)


def fetch_detail(card,get=requests.get):
    parts=urlsplit(card['url'])
    if parts.scheme!='https' or parts.hostname!=HOST or not re.fullmatch(r'/en/j/\d+',parts.path):
        raise ValueError('Refusing non-Riot or malformed job URL')
    job_id=parts.path.rsplit('/',1)[-1]
    response=get(card['url'],timeout=20,headers=HEADERS)
    response.raise_for_status()
    final=urlsplit(response.url)
    if (final.hostname!=HOST or not final.path.startswith('/en/work-with-us/job/'+job_id+'/')):
        raise ValueError('Riot detail URL did not resolve to matching requisition')
    soup=BeautifulSoup(response.text,'html.parser')
    description=soup.select_one('div.job-description')
    heading=soup.select_one('h1')
    if not description or not heading or len(description.get_text(' ',strip=True))<250:
        raise ValueError('Missing job description or title')
    def norm(value):return re.sub(r'\s+',' ',value.replace('\u200b','')).strip().casefold()
    if norm(card['title'])!=norm(heading.get_text(' ',strip=True)):
        raise ValueError('Career listing and detail titles differ')
    body=description.get_text(' ',strip=True)
    return body[:18000]


def import_jobs(*,get=requests.get,session_factory=SessionLocal):
    cards=fetch_cards(get)
    count=0;skipped=0
    with session_factory() as db:
        for card in cards:
            if db.scalar(select(Job.id).where(Job.url==card['url'])) is not None:
                skipped+=1;continue
            if matching_imported_job(db,SimpleNamespace(**card)):
                skipped+=1;continue
            try:detail=fetch_detail(card,get)
            except (requests.RequestException,ValueError) as error:
                print('Riot candidate skipped: cannot verify job detail',type(error).__name__,flush=True)
                skipped+=1;continue
            db.add(Job(title=card['title'],company=card['company'],location=card['location'],
                       url=card['url'],description=detail,source='Riot Games official careers',
                       salary_min=None,salary_max=None,status='New'))
            count+=1
        db.commit()
    print(f'Riot U.S. official careers: {len(cards)} relevant cards; {count} new; {skipped} skipped. Salary unknown, match unscored, no applications.',flush=True)
    return len(cards),count

if __name__=='__main__':
    try:import_jobs()
    except (requests.RequestException,ValueError) as error:
        print('Riot direct discovery needs review:',type(error).__name__,str(error)[:120],flush=True)
        raise SystemExit(75 if isinstance(error,requests.RequestException) else 1)
