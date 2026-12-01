"""Bounded official Goodwin Recruiting paginated IT discovery.

No job is imported without an official individual detail page and a technology
job description. A bounded page check is not a complete nationwide scan.
No applications are submitted.
"""
import re
from types import SimpleNamespace
from urllib.parse import urlsplit,urljoin
import requests
from bs4 import BeautifulSoup
from sqlalchemy import select
from app.database import SessionLocal
from app.models import Job
from app.greenhouse_search import relevant_title
from app.job_dismissal import matching_imported_job

INDEX='https://www.goodwinrecruiting.com/search-jobs'
HOST='www.goodwinrecruiting.com'
HEADERS={'User-Agent':'PersonalJobSearchAgent/1.0'}
MAX_CARDS=30
MAX_PAGES=40


def eligible(title,category):
    if re.search(r'\b(?:intern|internship|student)\b',title,re.I):return False
    if re.search(r'\b(?:recruiting|staffing|business development|sales representative|sales manager|chef|restaurant)\b',title,re.I):return False
    tech_category=category.strip().casefold() in ('it','information technology','technology','cybersecurity','information security')
    # Recruiters often classify a real IT job under the client industry (e.g., manufacturing).
    strong_infrastructure_title=bool(re.search(
        r'\b(?:systems? administrators?|systems? engineers?|it infrastructure|it manager|it director|network administrators?|network engineers?|service desk|technical support|cybersecurity|information security)\b',title,re.I))
    return (tech_category and relevant_title(title)) or strong_infrastructure_title


def extract_cards(html):
    soup=BeautifulSoup(html,'html.parser');results=[];seen=set()
    for row in soup.select('div.homepage_jobs_main')[:MAX_CARDS]:
        a=row.select_one('h3.pp-content-grid-post-title a[href]')
        loc=row.select_one('.homepage_jobs_location_information')
        cat=row.select_one('.homepage_jobs_industry_information')
        if not a or not loc or not cat:continue
        title=a.get_text(' ',strip=True);location=loc.get_text(' ',strip=True);category=cat.get_text(' ',strip=True)
        parts=urlsplit(urljoin(INDEX,a['href']))
        if (parts.scheme!='https' or parts.hostname!=HOST or
            not re.fullmatch(r'/job/[a-z0-9-]+',parts.path) or parts.query or parts.fragment):continue
        if not eligible(title,category):continue
        if not location:continue
        url=urljoin(INDEX,parts.path)
        if url in seen:continue
        seen.add(url)
        results.append({'title':title,'location':location,'category':category,'company':'Goodwin Recruiting (client undisclosed)','url':url})
    return results


def fetch_cards(get=requests.get,page=1):
    if not isinstance(page,int) or page<1 or page>MAX_PAGES:raise ValueError('Goodwin page is outside supported range')
    url=INDEX if page==1 else INDEX+'/?_paged='+str(page)
    response=get(url,timeout=20,headers=HEADERS)
    response.raise_for_status()
    if urlsplit(response.url).hostname!=HOST:raise ValueError('Goodwin jobs index redirected off official site')
    soup=BeautifulSoup(response.text,'html.parser')
    if not soup.select_one('div.homepage_jobs_main'):
        raise ValueError('Goodwin job listing structure unavailable or changed')
    grid=soup.select_one('.pp-content-post-grid[data-paged]')
    if page>1 and (not grid or grid.get('data-paged')!=str(page)):
        raise ValueError('Goodwin did not confirm requested results page')
    return extract_cards(response.text)


def fetch_detail(card,get=requests.get):
    parts=urlsplit(card['url'])
    if parts.scheme!='https' or parts.hostname!=HOST or not re.fullmatch(r'/job/[a-z0-9-]+',parts.path):
        raise ValueError('Invalid Goodwin job URL')
    response=get(card['url'],timeout=20,headers=HEADERS)
    response.raise_for_status()
    final=urlsplit(response.url)
    if final.scheme!='https' or final.hostname!=HOST or final.path.rstrip('/')!=parts.path:
        raise ValueError('Goodwin detail redirect changed requisition')
    soup=BeautifulSoup(response.text,'html.parser')
    h=soup.select_one('h1')
    article=soup.select_one('.job_detail_post_content')
    if not h or not article:raise ValueError('Missing detail title or body')
    normalize=lambda x:re.sub(r'\s+',' ',x).strip().casefold()
    if normalize(h.get_text(' ',strip=True))!=normalize(card['title']):raise ValueError('Title does not match index')
    detail=article.get_text(' ',strip=True)
    if len(detail)<220:raise ValueError('Job description too short')
    return detail[:18000]


def import_jobs(*,get=requests.get,session_factory=SessionLocal,max_pages=MAX_PAGES):
    if not isinstance(max_pages,int) or not 1<=max_pages<=MAX_PAGES:raise ValueError('Invalid page limit')
    cards=[];pages_checked=0;seen=set()
    for page in range(1,max_pages+1):
        try:page_cards=fetch_cards(get,page)
        except (requests.RequestException,ValueError):
            if page==1:raise
            print(f'Goodwin pagination stopped at page {page}; earlier checked pages retained.',flush=True)
            break
        pages_checked+=1
        for card in page_cards:
            if card['url'] not in seen:seen.add(card['url']);cards.append(card)
    added=0;skipped=0
    with session_factory() as db:
        for card in cards:
            if db.scalar(select(Job.id).where(Job.url==card['url'])) is not None:
                skipped+=1;continue
            if matching_imported_job(db,SimpleNamespace(**card)):
                skipped+=1;continue
            try:detail=fetch_detail(card,get)
            except (requests.RequestException,ValueError) as exc:
                print('Goodwin detail not verified:',type(exc).__name__,flush=True)
                skipped+=1;continue
            db.add(Job(title=card['title'],company=card['company'],location=card['location'],
                       url=card['url'],description=detail,source='Goodwin Recruiting official careers',
                       salary_min=None,salary_max=None,status='New'))
            added+=1
        db.commit()
    print(f'Goodwin IT job check: {pages_checked} verified pages; {len(cards)} relevant listings; {added} new; {skipped} skipped. No applications.',flush=True)
    return len(cards),added

if __name__=='__main__':
    try:import_jobs()
    except (requests.RequestException,ValueError) as exc:
        print('Goodwin direct check needs review:',type(exc).__name__,str(exc)[:140],flush=True)
        raise SystemExit(75 if isinstance(exc,requests.RequestException) else 1)
